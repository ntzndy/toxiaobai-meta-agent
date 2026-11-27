from pathlib import Path

import pytest

from meta_agents.agents import ReviewerAgent
from meta_agents.demo import DemoLLM, create_demo
from meta_agents.io import WorkflowError, digest, read_json, write_json, write_text
from meta_agents.knowledge import KnowledgeBase
from meta_agents.project import Project
from meta_agents.workflow import Workflow


def approve_again(workflow):
    data = read_json(workflow.project.path / "approvals.json")
    data["fingerprint"] = digest(workflow.inputs())
    write_json(workflow.project.path / "approvals.json", data)


def test_demo_revises_and_preserves_artifacts(demo_project):
    state = read_json(demo_project.path / "latest_run.json")
    assert state["rounds"] == 2
    folder = demo_project.path / "runs" / state["run_id"]
    assert (folder / "round_01" / "review.json").exists()
    response = read_json(folder / "round_02" / "response_to_reviewers.json")
    assert response[0]["issue_id"] == "R001"
    assert "SYNTHETIC DEMO" in (folder / "final_manuscript.md").read_text(encoding="utf-8")
    assert read_json(folder / "analysis.json")["synthetic"] is True
    assert (folder / "forest.png").stat().st_size > 10000
    teaching = read_json(folder / "reviewer_teaching.json")
    learning = read_json(demo_project.path / "reviewer_learning.json")
    assert teaching["source_snapshot"] == learning["source_snapshot"]
    assert teaching["limitations"] == learning["limitations"]
    for number in (1, 2):
        applications = read_json(folder / ("round_0" + str(number)) / "guidance_applications.json")
        assert {item["rule_id"] for item in applications} == {rule["id"] for rule in teaching["rules"]}
        assert all(item["location"] for item in applications if item["decision"] == "applied")


def test_stalled_review_terminates(tmp_path):
    _, state = create_demo(tmp_path / "stalled", "stall")
    assert state["status"] == "STALLED"
    assert state["rounds"] == 3


def test_max_rounds_not_called_ready(prepared):
    project, _, workflow = prepared
    project.protocol["limits"]["max_rounds"] = 1
    write_json(project.protocol_path, project.protocol)
    approve_again(workflow)
    result = workflow.run()
    assert result["status"] == "MAX_ROUNDS"
    assert not (Path(result["path"]) / "final_manuscript.md").exists()


def test_missing_approval_stops_without_llm(prepared):
    project, _, workflow = prepared
    (project.path / "approvals.json").unlink()
    result = workflow.run()
    assert result["status"] == "NEEDS_HUMAN"
    assert workflow.llm.calls == 0
    assert "approval" in result["reason"].lower()


@pytest.mark.parametrize("change", ["protocol", "text", "quality", "extraction", "learning"])
def test_input_changes_invalidate_approvals(prepared, change):
    project, kb, workflow = prepared
    if change == "protocol":
        project.protocol["eligibility"] += " Changed."
        write_json(project.protocol_path, project.protocol)
    elif change == "text":
        record = kb.corpus("writer")[0]
        original = record["chunks"][0]["text"]
        kb.attach_text("writer", record["metadata"]["paper_id"], original + "\nChanged.", "Synthetic fixture")
    elif change == "quality":
        write_text(project.path / "quality_assessment.md", "Updated human assessment.")
    elif change == "learning":
        data = read_json(project.path / "reviewer_learning.json")
        data["rules"][0]["writing_guidance"]["recommended_action"] += " Updated guidance."
        write_json(project.path / "reviewer_learning.json", data)
    else:
        data = read_json(project.path / "extraction.proposed.json")
        data["screening"][0]["reason"] += " Updated."
        write_json(project.path / "extraction.proposed.json", data)
    result = workflow.run()
    assert result["status"] == "NEEDS_HUMAN"
    assert workflow.llm.calls == 0


def test_changed_reviewer_corpus_requires_relearning(prepared):
    project, kb, workflow = prepared
    kb.attach_text("reviewer", "DEMO:review-1", "Changed exemplar full text.", "Synthetic fixture")
    approve_again(workflow)
    with pytest.raises(WorkflowError, match="relearn"):
        workflow.preflight()


def test_two_human_reviewers_are_required(prepared):
    project, _, workflow = prepared
    approvals = read_json(project.path / "approvals.json")
    item = approvals["attestations"]["extraction_independently_checked"]
    item["independent_reviewer"] = item["reviewer"]
    write_json(project.path / "approvals.json", approvals)
    with pytest.raises(WorkflowError, match="distinct"):
        workflow.preflight()


def test_real_run_rejects_synthetic_records(prepared):
    project, kb, _ = prepared
    (project.path / "SYNTHETIC_DEMO").unlink()
    workflow = Workflow(project, kb, DemoLLM(kb))
    with pytest.raises(WorkflowError, match="synthetic"):
        workflow.preflight()


class ModifyReviewLLM(DemoLLM):
    def __init__(self, kb, transform):
        super().__init__(kb)
        self.transform = transform

    def complete(self, role, task, schema, payload):
        value = super().complete(role, task, schema, payload)
        if role == "reviewer" and "manuscript" in payload:
            return self.transform(value, payload)
        return value


def test_ready_with_blocking_issue_is_not_ready(prepared):
    project, kb, _ = prepared

    def contradict(value, payload):
        value["decision"] = "internal_ready"
        value["checks"] = {key: True for key in value["checks"]}
        return value

    result = Workflow(project, kb, ModifyReviewLLM(kb, contradict)).run()
    assert result["status"] == "NEEDS_HUMAN"
    assert "contradicts" in result["reason"]


def test_dropping_prior_issue_is_rejected(prepared):
    project, kb, _ = prepared

    def drop(value, payload):
        if payload["previous_review"]:
            value["issues"] = []
            value["resolved_issue_ids"] = []
        return value

    result = Workflow(project, kb, ModifyReviewLLM(kb, drop)).run()
    assert result["status"] == "NEEDS_HUMAN"
    assert "dropped" in result["reason"]


def test_future_signature_rejected(prepared):
    project, _, workflow = prepared
    approvals = read_json(project.path / "approvals.json")
    approvals["attestations"]["protocol_locked"]["date"] = "2999-01-01"
    write_json(project.path / "approvals.json", approvals)
    with pytest.raises(WorkflowError, match="future"):
        workflow.preflight()


def test_writer_does_not_receive_reviewer_exemplar_text(prepared):
    project, kb, _ = prepared
    learning = read_json(project.path / "reviewer_learning.json")
    seen = []

    class InspectLLM(DemoLLM):
        def complete(self, role, task, schema, payload):
            if role == "writer" and "analysis" in payload:
                assert "reviewer_corpus" not in payload
                assert "SYNTHETIC EXEMPLAR" not in str(payload)
                teaching = payload["reviewer_teaching"]
                assert teaching["limitations"] == learning["limitations"]
                assert teaching["source_snapshot"] == learning["source_snapshot"]
                for taught, learned in zip(teaching["rules"], learning["rules"]):
                    assert "evidence" not in taught
                    assert taught["writing_guidance"] == learned["writing_guidance"]
                    assert taught["source_references"] == [
                        {"paper_id": item["paper_id"], "chunk_id": item["chunk_id"]}
                        for item in learned["evidence"]
                    ]
                assert payload["writer_corpus"] == kb.corpus("writer")
                seen.append(role)
            elif role == "reviewer" and "manuscript" in payload:
                assert payload["manuscript"]["guidance_applications"]
                assert payload["reviewer_teaching"]["rules"]
                seen.append(role)
            return super().complete(role, task, schema, payload)

    assert Workflow(project, kb, InspectLLM(kb)).run()["status"] == "DEMO_INTERNAL_READY"
    assert seen == ["writer", "reviewer", "writer", "reviewer"]


class ModifyWriterLLM(DemoLLM):
    def __init__(self, kb, transform):
        super().__init__(kb)
        self.transform = transform

    def complete(self, role, task, schema, payload):
        value = super().complete(role, task, schema, payload)
        if role == "writer" and "analysis" in payload:
            return self.transform(value, payload)
        return value


@pytest.mark.parametrize("change", ["omitted", "duplicate", "unknown", "no_explanation", "no_location", "blocked"])
def test_invalid_teaching_application_blocks_run(prepared, change):
    project, kb, _ = prepared

    def alter(value, payload):
        entries = value["guidance_applications"]
        if change == "omitted":
            entries.clear()
        elif change == "duplicate":
            entries.append(dict(entries[0]))
        elif change == "unknown":
            entries[0]["rule_id"] = "UNKNOWN"
        elif change == "no_explanation":
            entries[0]["explanation"] = " "
        elif change == "no_location":
            entries[0]["location"] = " "
        else:
            entries[0]["decision"] = "blocked"
        return value

    result = Workflow(project, kb, ModifyWriterLLM(kb, alter)).run()
    assert result["status"] == "NEEDS_HUMAN"
    assert result["rounds"] == 1
    assert not (Path(result["path"]) / "final_manuscript.md").exists()


def test_scope_based_non_applicability_can_be_reviewed(prepared):
    project, kb, _ = prepared

    def alter(value, payload):
        item = value["guidance_applications"][0]
        item.update(decision="not_applicable", location="",
                    explanation="Synthetic scope exception for this software test, subject to reviewer assessment.")
        return value

    result = Workflow(project, kb, ModifyWriterLLM(kb, alter)).run()
    assert result["status"] == "DEMO_INTERNAL_READY"


def test_blocked_teaching_cannot_be_declared_ready(prepared):
    project, kb, _ = prepared

    def alter(value, payload):
        item = value["guidance_applications"][0]
        item.update(decision="blocked", location="", explanation="Required material is missing.")
        value["unresolved"] = [item["rule_id"] + ": Required material is missing."]
        return value

    result = Workflow(project, kb, ModifyWriterLLM(kb, alter)).run()
    assert result["status"] == "NEEDS_HUMAN"
    assert not (Path(result["path"]) / "final_manuscript.md").exists()


def test_legacy_learning_requires_relearning(prepared):
    project, _, workflow = prepared
    learning = read_json(project.path / "reviewer_learning.json")
    del learning["rules"][0]["writing_guidance"]
    write_json(project.path / "reviewer_learning.json", learning)
    result = workflow.run()
    assert result["status"] == "NEEDS_HUMAN"
    assert "rerun learn" in result["reason"]
    assert workflow.llm.calls == 0


@pytest.mark.parametrize("invalid", ["empty_action", "empty_sections", "fabricated_quote", "duplicate_rule"])
def test_learning_checks_guidance_and_source_evidence(prepared, invalid):
    project, kb, _ = prepared

    class InvalidLearningLLM(DemoLLM):
        def complete(self, role, task, schema, payload):
            value = super().complete(role, task, schema, payload)
            rule = value["rules"][0]
            if invalid == "empty_action":
                rule["writing_guidance"]["recommended_action"] = " "
            elif invalid == "empty_sections":
                rule["writing_guidance"]["target_sections"] = []
            elif invalid == "fabricated_quote":
                rule["evidence"][0]["quote"] = "This quote was not in any supplied exemplar."
            else:
                value["rules"].append(dict(rule))
            return value

    original = read_json(project.path / "reviewer_learning.json")
    with pytest.raises(WorkflowError):
        ReviewerAgent(project, kb, InvalidLearningLLM(kb)).learn()
    assert read_json(project.path / "reviewer_learning.json") == original


def test_mid_run_protocol_change_aborts(prepared):
    project, kb, _ = prepared

    class MutatingLLM(DemoLLM):
        def complete(self, role, task, schema, payload):
            value = super().complete(role, task, schema, payload)
            if role == "writer":
                protocol = read_json(project.protocol_path)
                protocol["topic"] += " changed during writing"
                write_json(project.protocol_path, protocol)
            return value

    result = Workflow(project, kb, MutatingLLM(kb)).run()
    assert result["status"] == "NEEDS_HUMAN"
    assert "changed" in result["reason"]


def test_init_never_overwrites_existing_directory(tmp_path):
    write_text(tmp_path / "valuable.txt", "keep")
    with pytest.raises(WorkflowError, match="existing"):
        Project.init(tmp_path)
    assert (tmp_path / "valuable.txt").read_text() == "keep"


def test_writer_requires_responses_to_every_issue(prepared):
    project, kb, _ = prepared

    class MissingResponseLLM(DemoLLM):
        def complete(self, role, task, schema, payload):
            value = super().complete(role, task, schema, payload)
            if role == "writer" and payload.get("review"):
                value["responses"] = []
            return value

    result = Workflow(project, kb, MissingResponseLLM(kb)).run()
    assert result["status"] == "NEEDS_HUMAN"
    assert "every prior review issue" in result["reason"]


def test_writer_cannot_change_computed_statistics(prepared):
    project, kb, _ = prepared

    class FabricatingLLM(DemoLLM):
        def complete(self, role, task, schema, payload):
            value = super().complete(role, task, schema, payload)
            if role == "writer" and "analysis" in payload:
                value["reported_statistics"]["effect"] += 0.5
            return value

    result = Workflow(project, kb, FabricatingLLM(kb)).run()
    assert result["status"] == "NEEDS_HUMAN"
    assert "statistics differ" in result["reason"]


def test_mid_run_revocation_of_approval_aborts(prepared):
    project, kb, _ = prepared

    class RevokingLLM(DemoLLM):
        def complete(self, role, task, schema, payload):
            value = super().complete(role, task, schema, payload)
            if role == "writer" and "analysis" in payload:
                approvals = read_json(project.path / "approvals.json")
                approvals["attestations"]["protocol_locked"]["approved"] = False
                write_json(project.path / "approvals.json", approvals)
            return value

    result = Workflow(project, kb, RevokingLLM(kb)).run()
    assert result["status"] == "NEEDS_HUMAN"
    assert "changed" in result["reason"]
