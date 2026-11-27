import math

from .contracts import EXTRACTION, LEARNING, MANUSCRIPT, REVIEW, validate
from .io import WorkflowError, digest, write_json
from .analysis import check_extraction


def validate_learning(result, kb):
    try:
        validate({key: value for key, value in result.items() if key != "source_snapshot"}, LEARNING, "learning")
    except WorkflowError as error:
        raise WorkflowError("Reviewer learning is invalid; rerun learn and renew human approvals. " + str(error)) from error
    if not result["rules"]:
        raise WorkflowError("Reviewer learned no source-linked rules.")
    ids = [rule["id"] for rule in result["rules"]]
    if any(not value.strip() for value in ids) or len(set(ids)) != len(ids):
        raise WorkflowError("Learned rule IDs must be unique and nonempty.")
    for rule in result["rules"]:
        guidance = rule["writing_guidance"]
        if (not guidance["target_sections"] or
            any(not section.strip() for section in guidance["target_sections"]) or
            not guidance["recommended_action"].strip() or
            any(not pitfall.strip() for pitfall in guidance["pitfalls"]) or
            any(not rule[key].strip() for key in ("criterion", "rationale", "scope"))):
            raise WorkflowError("Each learned rule needs actionable writing guidance and an explicit scope.")
        kb.verify_evidence(rule["evidence"], "reviewer")


class ReviewerAgent:
    def __init__(self, project, kb, llm):
        self.project, self.kb, self.llm = project, kb, llm

    def learn(self):
        corpus = [paper for paper in self.kb.corpus("reviewer") if paper["has_fulltext"]]
        if not corpus:
            raise WorkflowError("Attach lawful full text for at least one reviewer exemplar before learning.")
        result = self.llm.complete("reviewer",
                                   "Read the exemplars and teach source-linked review criteria as actionable "
                                   "writing guidance, with scope, target sections, and pitfalls.",
                                   LEARNING, {"protocol": self.project.protocol, "reviewer_corpus": corpus})
        validate_learning(result, self.kb)
        result["source_snapshot"] = digest(self.kb.corpus("reviewer"))
        write_json(self.project.path / "reviewer_learning.json", result)
        self.kb.event("reviewer_learned", {"rules": len(result["rules"]),
                                          "source_snapshot": result["source_snapshot"]})
        return result

    def review(self, context):
        result = self.llm.complete("reviewer", "Independently review the complete draft and tracked revisions.",
                                   REVIEW, context)
        issues = result["issues"]
        ids = [issue["id"] for issue in issues]
        resolved = result["resolved_issue_ids"]
        if any(not value.strip() for value in ids) or len(set(ids)) != len(ids) or len(set(resolved)) != len(resolved):
            raise WorkflowError("Review issue IDs must be unique and nonempty.")
        previous = {item["id"] for item in (context.get("previous_review") or {}).get("issues", [])}
        if not set(resolved) <= previous or set(resolved) & set(ids):
            raise WorkflowError("Reviewer attempted to resolve unknown or still-open issues.")
        if previous - (set(ids) | set(resolved)):
            raise WorkflowError("Reviewer silently dropped prior issues; human adjudication required.")
        return result


class WriterAgent:
    def __init__(self, project, kb, llm):
        self.project, self.kb, self.llm = project, kb, llm

    def extract(self):
        corpus = self.kb.corpus("writer")
        if not corpus:
            raise WorkflowError("Writer collection is empty. Search and attach lawful full texts first.")
        result = self.llm.complete("writer", "Screen all supplied reports and propose auditable extraction.",
                                   EXTRACTION, {"protocol": self.project.protocol, "writer_corpus": corpus})
        check_extraction(result, self.project.protocol, self.kb)
        write_json(self.project.path / "extraction.proposed.json", result)
        self.kb.event("extraction_proposed", {"snapshot": digest(result), "rows": len(result["rows"])})
        return result

    def write(self, context):
        result = self.llm.complete("writer",
                                   "Combine reviewer_teaching with the primary-study materials and locked analysis "
                                   "to write or revise the manuscript. Account for every teaching rule and review issue.",
                                   MANUSCRIPT, context)
        validate(result, MANUSCRIPT, "manuscript")
        rules = {rule["id"] for rule in context["reviewer_teaching"]["rules"]}
        applications = result["guidance_applications"]
        application_ids = [item["rule_id"] for item in applications]
        if len(application_ids) != len(set(application_ids)) or set(application_ids) != rules:
            raise WorkflowError("Writer must account exactly once for every reviewer teaching rule.")
        for item in applications:
            if not item["explanation"].strip():
                raise WorkflowError("Every teaching application needs an explanation.")
            if item["decision"] == "applied" and not item["location"].strip():
                raise WorkflowError("Applied teaching needs a manuscript location.")
            if item["decision"] == "blocked" and not any(value.strip() for value in result["unresolved"]):
                raise WorkflowError("Blocked teaching must remain an unresolved manuscript item.")
        for claim in result["claims"]:
            self.kb.verify_evidence(claim["evidence"], "writer")
        analysis = context["analysis"]
        expected = {**analysis["pooled"], "k": analysis["k"],
                    "measure": analysis["method"]["measure"],
                    "tau_squared_analysis_scale": analysis["tau_squared_analysis_scale"],
                    "I_squared_percent": analysis["I_squared_percent"]}
        for key, value in expected.items():
            reported = result["reported_statistics"][key]
            if isinstance(value, str):
                matches = reported == value
            else:
                matches = (not isinstance(reported, bool) and math.isfinite(reported)
                           and math.isclose(reported, value, rel_tol=1e-7, abs_tol=1e-8))
            if not matches:
                raise WorkflowError("Writer reported statistics differ from locked analysis output: " + key)
        previous = {issue["id"] for issue in (context.get("review") or {}).get("issues", [])}
        response_ids = [item["issue_id"] for item in result["responses"]]
        if len(response_ids) != len(set(response_ids)) or set(response_ids) != previous:
            raise WorkflowError("Writer must respond exactly once to every prior review issue ID.")
        if not result["markdown"].strip() or not result["claims"]:
            raise WorkflowError("A complete manuscript and primary-source claim map are required.")
        return result
