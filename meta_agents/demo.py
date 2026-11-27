from datetime import datetime, timedelta, timezone

from .contracts import validate
from .io import write_json, write_text
from .knowledge import KnowledgeBase
from .project import Project
from .workflow import Workflow


class DemoLLM:
    """Deterministic, explicitly synthetic test double, never a research model."""

    def __init__(self, kb, mode="converge"):
        self.kb, self.mode = kb, mode
        self.calls = 0

    def complete(self, role, task, schema, payload):
        self.calls += 1
        self.kb.event("demo_model", {"role": role, "task": task, "synthetic": True})
        if role == "reviewer" and "reviewer_corpus" in payload and "manuscript" not in payload:
            corpus = payload["reviewer_corpus"]
            result = {
                "rules": [{"id": "EXEMPLAR-1", "criterion": "Disclose limitations of generalizability.",
                           "rationale": "Readers need a bounded interpretation.", "scope": "Discussion only.",
                           "writing_guidance": {
                               "target_sections": ["Discussion", "Limitations"],
                               "recommended_action": "State the limits of interpretation using the supplied materials.",
                               "pitfalls": ["Do not infer clinical meaning from fabricated studies."],
                           },
                           "evidence": [self.evidence(corpus[0])]}],
                "limitations": ["Synthetic exemplars cannot establish real publication standards."],
            }
        elif role == "writer" and "writer_corpus" in payload and "analysis" not in payload:
            records = payload["writer_corpus"]
            plan = payload["protocol"]["analysis"]
            rows, screening = [], []
            for i, record in enumerate(records):
                metadata = record["metadata"]
                effect = [1.3, 0.95, 1.65, 1.1][i]
                rows.append({
                    **{key: plan[key] for key in ("synthesis_id", "outcome", "comparison",
                                                  "timepoint", "design", "adjustment", "measure")},
                    "paper_id": metadata["paper_id"], "study_id": "DEMO-study-" + str(i + 1),
                    "cohort_id": "DEMO-cohort-" + str(i + 1),
                    "effect": effect, "ci_lower": effect / 1.25, "ci_upper": effect * 1.25,
                    "ci_level": 0.95, "ci_method": "wald", "evidence": [self.evidence(record)],
                })
                screening.append({"paper_id": metadata["paper_id"], "decision": "include",
                                  "reason": "Synthetic compatible primary-study fixture.",
                                  "evidence": [self.evidence(record)]})
            result = {"screening": screening, "rows": rows, "questions": []}
        elif role == "writer":
            revision = payload["review"] is not None
            analysis = payload["analysis"]
            pooled = analysis["pooled"]
            limitations = ("This fabricated example has no clinical interpretation, no actual journal target, "
                           "and cannot support publication or patient care.") if revision else "Synthetic data only."
            markdown = (
                "# Synthetic Meta-analysis Workflow Demonstration\n\n"
                "## Abstract\nFour fabricated independent studies illustrate the software pipeline only.\n\n"
                "## Introduction\nThis document is a software test, not a scientific finding.\n\n"
                "## Methods\nA generic inverse-variance random-effects model used Paule-Mandel tau-squared "
                "and an unmodified HKSJ 95% interval. All records and human attestations are simulated.\n\n"
                "## Results\nSynthetic pooled RR: {effect:.4f} (95% CI {ci_lower:.4f} to {ci_upper:.4f}). "
                "Synthetic k={k}; I-squared={i2:.2f}%; tau-squared={tau:.6f}.\n\n"
                "## Discussion\nThe pipeline saves source-linked revisions and independent role outputs.\n\n"
                "## Limitations\n{limitations}\n\n"
                "## Declarations\nNo real registration, authorship, funding, or submission is asserted.\n\n"
                "## References\n" + "\n".join("- [" + row["paper_id"] + "] Fabricated test record."
                                             for row in analysis["studies"])
            ).format(**pooled, k=analysis["k"], i2=analysis["I_squared_percent"],
                     tau=analysis["tau_squared_analysis_scale"], limitations=limitations)
            result = {
                "markdown": markdown,
                "reported_statistics": {**pooled, "k": analysis["k"], "measure": analysis["method"]["measure"],
                                        "tau_squared_analysis_scale": analysis["tau_squared_analysis_scale"],
                                        "I_squared_percent": analysis["I_squared_percent"]},
                "claims": [{"claim": "Synthetic first-study effect only.",
                            "evidence": [self.evidence(payload["writer_corpus"][0])]}],
                "guidance_applications": [
                    {"rule_id": rule["id"], "decision": "applied",
                     "explanation": "The limitations disclose the synthetic evidence boundary.",
                     "location": "Limitations"}
                    for rule in payload["reviewer_teaching"]["rules"]
                ],
                "responses": [{"issue_id": issue["id"], "response": "Expanded synthetic limitations.",
                               "location": "Discussion / Limitations"}
                              for issue in (payload["review"] or {}).get("issues", [])],
                "unresolved": [],
            }
        else:
            prior = payload["previous_review"]
            revised = prior is not None and self.mode != "stall"
            issue = {"id": "R001", "severity": "major", "category": "limitations",
                     "location": "Limitations", "problem": "State the limits of the fabricated demonstration.",
                     "required_action": "Make nonclinical, nonpublication status explicit."}
            result = {
                "decision": "internal_ready" if revised else "revise",
                "score": 92 if revised else 65,
                "summary": "Synthetic review only; this does not assess real research.",
                "checks": {"reporting": True, "methods": True, "numerical_consistency": True,
                           "evidence_traceability": True, "claims_proportionate": revised},
                "issues": [] if revised else [issue],
                "resolved_issue_ids": ["R001"] if revised else [],
            }
        return validate(result, schema, "demo output")

    @staticmethod
    def evidence(record):
        chunk = record["chunks"][0]
        return {"paper_id": record["metadata"]["paper_id"],
                "chunk_id": chunk["chunk_id"], "quote": chunk["text"]}


def create_demo(path, mode="converge"):
    project = Project.init(path, "SYNTHETIC DEMO: an invented exposure and outcome")
    write_text(project.path / "SYNTHETIC_DEMO", "All papers, data and attestations are fabricated test fixtures.\n")
    protocol = project.protocol
    protocol["pico"] = {"population": "Synthetic adults", "exposure_or_intervention": "Demo exposure",
                        "comparator": "Demo control", "outcome": "Demo event"}
    protocol["eligibility"] = "Synthetic independent cohort fixtures only."
    protocol["target_journal"] = "None: software demonstration, not a submission."
    protocol["registration"] = "Not registered: synthetic demonstration."
    protocol["search"] = {"reviewer_query": "synthetic fixtures", "writer_query": "synthetic fixtures", "retmax": 100}
    protocol["analysis"].update(outcome="Demo event", comparison="Demo exposure versus control",
                                 timepoint="12 months", design="cohort", adjustment="unadjusted")
    write_json(project.protocol_path, protocol)
    write_text(project.path / "quality_assessment.md",
               "# SYNTHETIC ONLY\nAll domains and certainty assessments are fabricated software test fixtures.\n"
               "No real human assessed any paper. No actual search, registration or target journal exists.\n")
    with KnowledgeBase(project.path) as kb:
        for i in range(2):
            pid = "DEMO:review-" + str(i + 1)
            kb.add_paper("reviewer", {"paper_id": pid, "title": "Synthetic exemplar " + str(i + 1),
                                      "publication_types": ["Meta-Analysis"], "citation_status": "synthetic"})
            kb.attach_text("reviewer", pid,
                           "SYNTHETIC EXEMPLAR. The discussion explicitly limits generalizability.\n"
                           "The methods report a reproducible search and uncertainty.",
                           "Fabricated public-domain test fixture.")
        for i, effect in enumerate([1.3, 0.95, 1.65, 1.1], 1):
            pid = "DEMO:primary-" + str(i)
            kb.add_paper("writer", {"paper_id": pid, "title": "Synthetic primary study " + str(i),
                                    "publication_types": ["Journal Article"], "citation_status": "synthetic"})
            kb.attach_text("writer", pid,
                           "SYNTHETIC PRIMARY STUDY. Independent demo cohort {}.\n"
                           "At 12 months, unadjusted RR = {}; 95% Wald CI = {} to {}.\n"
                           "Demo exposure versus control; outcome: Demo event; design: cohort.".format(
                               i, effect, effect / 1.25, effect * 1.25),
                           "Fabricated public-domain test fixture.")
        kb.event("search_completed", {"database": "SYNTHETIC FIXTURES", "synthetic": True, "truncated": False})
        llm = DemoLLM(kb, mode)
        workflow = Workflow(project, kb, llm)
        workflow.learn()
        workflow.extract()
        approval_path = workflow.approval_template()
        from .io import read_json
        approvals = read_json(approval_path)
        today = (datetime.now(timezone.utc) + timedelta(hours=8)).date().isoformat()
        for gate in approvals["attestations"].values():
            gate.update(approved=True, reviewer="DEMO fictional reviewer A",
                        independent_reviewer="DEMO fictional reviewer B", date=today,
                        note="SIMULATED approval for synthetic tests only; no actual human review.")
        write_json(project.path / "approvals.json", approvals)
        return project, workflow.run()
