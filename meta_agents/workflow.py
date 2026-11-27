import uuid
from datetime import date, datetime, timedelta, timezone

from .agents import ReviewerAgent, WriterAgent, validate_learning
from .analysis import check_extraction, forest_plot, run_analysis
from .io import WorkflowError, digest, now, read_json, write_json, write_text
from .llm import ResponsesLLM


ATTESTATIONS = (
    "protocol_locked",
    "search_coverage_checked",
    "selection_independently_checked",
    "extraction_independently_checked",
    "bias_and_certainty_checked",
    "statistical_plan_checked",
    "journal_requirements_checked",
)
INDEPENDENT = {"selection_independently_checked", "extraction_independently_checked"}


class Workflow:
    def __init__(self, project, kb, llm=None):
        self.project, self.kb, self._llm = project, kb, llm
        self.synthetic = (project.path / "SYNTHETIC_DEMO").exists()

    @property
    def llm(self):
        if self._llm is None:
            self._llm = ResponsesLLM(self.project.protocol["limits"], self.kb.event)
        return self._llm

    def learn(self):
        self.project.require_protocol()
        return ReviewerAgent(self.project, self.kb, self.llm).learn()

    def extract(self):
        self.project.require_protocol()
        return WriterAgent(self.project, self.kb, self.llm).extract()

    def inputs(self):
        extraction_path = self.project.path / "extraction.proposed.json"
        learning_path = self.project.path / "reviewer_learning.json"
        return {
            "protocol": read_json(self.project.protocol_path),
            "knowledge": self.kb.snapshot(),
            "extraction": read_json(extraction_path) if extraction_path.exists() else None,
            "learning": read_json(learning_path) if learning_path.exists() else None,
            "quality_assessment": self.project.quality_text(),
            "search_ledger": [event for event in self.kb.events()
                              if event["kind"] in ("search_started", "search_completed", "search_failed")],
            "synthetic": self.synthetic,
        }

    def approval_template(self):
        data = {
            "fingerprint": digest(self.inputs()),
            "notice": "Local attestations, not authenticated signatures. Never let an agent approve on behalf of people.",
            "attestations": {
                gate: {"approved": False, "reviewer": "", "independent_reviewer": "", "date": "", "note": ""}
                for gate in ATTESTATIONS
            },
        }
        path = self.project.path / "approvals.pending.json"
        write_json(path, data)
        return path

    def preflight(self):
        self.project.require_protocol()
        inputs = self.inputs()
        if inputs["protocol"] != self.project.protocol:
            raise WorkflowError("Protocol changed after it was loaded; restart the command before continuing.")
        if not inputs["knowledge"]["writer"] or not inputs["knowledge"]["reviewer"]:
            raise WorkflowError("Both isolated knowledge collections need records.")
        statuses = [paper["metadata"]["citation_status"]
                    for corpus in inputs["knowledge"].values() for paper in corpus]
        if self.synthetic:
            if any(status != "synthetic" for status in statuses):
                raise WorkflowError("Demo and real evidence cannot be mixed.")
        elif any(status != "verified_pubmed" for status in statuses):
            raise WorkflowError("Real runs cannot use synthetic or unverified citations.")
        if inputs["learning"] is None or inputs["extraction"] is None:
            raise WorkflowError("Run learn and extract before creating human approvals.")
        learning = inputs["learning"]
        if learning.get("source_snapshot") != digest(self.kb.corpus("reviewer")):
            raise WorkflowError("Reviewer corpus changed; relearn before review.")
        validate_learning(learning, self.kb)
        check_extraction(inputs["extraction"], self.project.protocol, self.kb)
        if inputs["extraction"]["questions"] or any(
            item["decision"] == "unclear" for item in inputs["extraction"]["screening"]
        ):
            raise WorkflowError("Unresolved extraction/screening questions require human adjudication.")
        quality = inputs["quality_assessment"]
        if not quality.strip() or "REQUIRES_HUMAN_INPUT" in quality:
            raise WorkflowError("Complete quality_assessment.md with actual domain-level assessments.")
        if not self.synthetic:
            for collection in ("reviewer", "writer"):
                searches = [event for event in inputs["search_ledger"]
                            if event["payload"].get("collection") == collection]
                if not searches or searches[-1]["kind"] != "search_completed":
                    raise WorkflowError("No completed current search for collection: " + collection)
                if searches[-1]["payload"]["query"] != self.project.protocol["search"][collection + "_query"]:
                    raise WorkflowError("Search query changed; rerun retrieval before approval.")
        path = self.project.path / "approvals.json"
        if not path.exists():
            raise WorkflowError("Human approvals missing. Run approval-template, review inputs, and create approvals.json.")
        approvals = read_json(path)
        if approvals.get("fingerprint") != digest(inputs):
            raise WorkflowError("Inputs changed after human approval; regenerate and independently recheck approvals.")
        for gate in ATTESTATIONS:
            item = approvals.get("attestations", {}).get(gate, {})
            fields = ("reviewer", "date", "note")
            if item.get("approved") is not True or any(
                not isinstance(item.get(field), str) or not item[field].strip() for field in fields
            ):
                raise WorkflowError("Missing human attestation: " + gate)
            try:
                signed = date.fromisoformat(item["date"])
            except (ValueError, TypeError) as error:
                raise WorkflowError("Attestation date must be YYYY-MM-DD: " + gate) from error
            today = (datetime.now(timezone.utc) + timedelta(hours=8)).date()
            if signed > today:
                raise WorkflowError("Attestation date is in the future: " + gate)
            if gate in INDEPENDENT:
                second = item.get("independent_reviewer", "").strip()
                if not second or second.casefold() == item["reviewer"].strip().casefold():
                    raise WorkflowError("Two distinct named reviewers are required: " + gate)
        return inputs, digest(inputs)

    def run(self):
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:8]
        folder = self.project.path / "runs" / run_id
        folder.mkdir(parents=True, exist_ok=False)
        state = {"run_id": run_id, "started_at": now(), "status": "PREFLIGHT",
                 "synthetic": self.synthetic, "rounds": 0, "reason": ""}

        def save(status, reason=""):
            state.update(status=status, reason=reason, updated_at=now())
            write_json(folder / "state.json", state)
            write_json(self.project.path / "latest_run.json", state)
            self.kb.event("workflow_state", {"run_id": run_id, "status": status, "reason": reason})
            return {**state, "path": str(folder)}

        try:
            inputs, fingerprint = self.preflight()
            approval_fingerprint = digest(read_json(self.project.path / "approvals.json"))
            state["input_fingerprint"] = fingerprint
            write_json(folder / "input_snapshot.json", inputs)
            analysis = run_analysis(inputs["extraction"], self.project.protocol)
            analysis["synthetic"] = self.synthetic
            write_json(folder / "analysis.json", analysis)
            forest_plot(analysis, folder / "forest.png", self.synthetic)
            writer, reviewer = WriterAgent(self.project, self.kb, self.llm), ReviewerAgent(self.project, self.kb, self.llm)
            learning = inputs["learning"]
            teaching = {
                "source_snapshot": learning["source_snapshot"],
                "limitations": learning["limitations"],
                "rules": [{
                    **{key: rule[key] for key in ("id", "criterion", "rationale", "scope", "writing_guidance")},
                    "source_references": [
                        {key: evidence[key] for key in ("paper_id", "chunk_id")}
                        for evidence in rule["evidence"]
                    ],
                } for rule in learning["rules"]],
            }
            write_json(folder / "reviewer_teaching.json", teaching)
            previous_manuscript, previous_review = None, None
            last_signature, stagnant = None, 0
            for round_number in range(1, self.project.protocol["limits"]["max_rounds"] + 1):
                state["rounds"] = round_number
                current = folder / ("round_{:02d}".format(round_number))
                current.mkdir()
                save("WRITING")
                if (digest(self.inputs()) != fingerprint or
                    digest(read_json(self.project.path / "approvals.json")) != approval_fingerprint):
                    return save("NEEDS_HUMAN", "Project inputs changed while the run was in progress.")
                writer_context = {
                    "protocol": inputs["protocol"], "writer_corpus": inputs["knowledge"]["writer"],
                    "reviewer_teaching": teaching, "extraction": inputs["extraction"],
                    "quality_assessment": inputs["quality_assessment"], "analysis": analysis,
                    "search_ledger": inputs["search_ledger"],
                    "previous_manuscript": previous_manuscript, "review": previous_review,
                    "synthetic": self.synthetic,
                }
                manuscript = writer.write(writer_context)
                if self.synthetic:
                    manuscript["markdown"] = "SYNTHETIC DEMO - NOT RESEARCH EVIDENCE\n\n" + manuscript["markdown"]
                write_json(current / "manuscript.json", manuscript)
                write_text(current / "manuscript.md", manuscript["markdown"])
                write_json(current / "guidance_applications.json", manuscript["guidance_applications"])
                write_json(current / "response_to_reviewers.json", manuscript["responses"])
                save("REVIEWING")
                review = reviewer.review({
                    "protocol": inputs["protocol"], "reviewer_corpus": inputs["knowledge"]["reviewer"],
                    "primary_evidence_read_only": inputs["knowledge"]["writer"],
                    "learning": learning, "reviewer_teaching": teaching,
                    "analysis": analysis, "extraction": inputs["extraction"],
                    "quality_assessment": inputs["quality_assessment"], "search_ledger": inputs["search_ledger"],
                    "manuscript": manuscript, "previous_review": previous_review,
                })
                write_json(current / "review.json", review)
                if (digest(self.inputs()) != fingerprint or
                    digest(read_json(self.project.path / "approvals.json")) != approval_fingerprint):
                    return save("NEEDS_HUMAN", "Project inputs changed before review completion.")
                blocking = [issue for issue in review["issues"] if issue["severity"] in ("major", "critical")]
                ready = (review["decision"] == "internal_ready" and all(review["checks"].values())
                         and not blocking and not manuscript["unresolved"])
                if ready:
                    write_text(folder / "final_manuscript.md", manuscript["markdown"])
                    write_json(folder / "final_review.json", review)
                    return save("DEMO_INTERNAL_READY" if self.synthetic else "INTERNAL_READY",
                                "Internal review only; journal acceptance is not predicted or guaranteed.")
                if review["decision"] == "needs_human" or (
                    review["decision"] == "internal_ready" and manuscript["unresolved"]
                ):
                    return save("NEEDS_HUMAN", "Reviewer or writer identified unresolved human-dependent issues.")
                if review["decision"] == "internal_ready":
                    return save("NEEDS_HUMAN", "Ready decision contradicts failed checks or blocking issues.")
                signature = tuple(sorted((issue["id"], issue["severity"]) for issue in review["issues"]))
                stagnant = stagnant + 1 if signature == last_signature else 0
                if stagnant >= self.project.protocol["limits"]["stagnation_rounds"]:
                    return save("STALLED", "Unresolved issue set did not improve across consecutive revisions.")
                last_signature = signature
                previous_manuscript, previous_review = manuscript, review
            return save("MAX_ROUNDS", "Revision cap reached; human adjudication required.")
        except WorkflowError as error:
            return save("NEEDS_HUMAN", str(error))
        except Exception as error:
            save("ERROR", "Unexpected {}. Existing artifacts preserved.".format(type(error).__name__))
            raise


def status(project, kb):
    return {
        "project": str(project.path),
        "collections": {
            role: {"papers": len(kb.corpus(role)),
                   "with_fulltext": sum(paper["has_fulltext"] for paper in kb.corpus(role))}
            for role in ("reviewer", "writer")
        },
        "latest_run": read_json(project.path / "latest_run.json")
        if (project.path / "latest_run.json").exists() else None,
    }
