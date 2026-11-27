from pathlib import Path

from .contracts import N, S, choice, obj, validate
from .io import WorkflowError, read_json, write_json, write_text


PLAN_FIELDS = ("synthesis_id", "outcome", "comparison", "timepoint", "design", "adjustment")
PROTOCOL_SCHEMA = obj({
    "topic": S,
    "pico": obj({"population": S, "exposure_or_intervention": S, "comparator": S, "outcome": S}),
    "eligibility": S,
    "target_journal": S,
    "registration": S,
    "search": obj({"reviewer_query": S, "writer_query": S, "retmax": {"type": "integer", "minimum": 1, "maximum": 1000}}),
    "analysis": obj({
        **{key: S for key in PLAN_FIELDS},
        "measure": choice("RR", "OR", "HR", "MD"),
        "model": choice("random"),
        "tau_estimator": choice("PM"),
        "interval": choice("HKSJ"),
        "alpha": N,
    }),
    "limits": obj({
        "max_rounds": {"type": "integer", "minimum": 1, "maximum": 10},
        "stagnation_rounds": {"type": "integer", "minimum": 1, "maximum": 5},
        "max_llm_calls": {"type": "integer", "minimum": 1, "maximum": 40},
        "max_context_chars": {"type": "integer", "minimum": 1000, "maximum": 1000000},
        "max_output_tokens": {"type": "integer", "minimum": 1000, "maximum": 30000},
    }),
})


def protocol_template(topic="REQUIRES_HUMAN_INPUT"):
    return {
        "topic": topic,
        "pico": {key: "REQUIRES_HUMAN_INPUT" for key in ("population", "exposure_or_intervention", "comparator", "outcome")},
        "eligibility": "REQUIRES_HUMAN_INPUT",
        "target_journal": "REQUIRES_HUMAN_INPUT",
        "registration": "REQUIRES_HUMAN_INPUT: record an ID, or explain not registered.",
        "search": {"reviewer_query": "", "writer_query": "", "retmax": 100},
        "analysis": {
            "synthesis_id": "primary",
            "outcome": "REQUIRES_HUMAN_INPUT",
            "comparison": "REQUIRES_HUMAN_INPUT",
            "timepoint": "REQUIRES_HUMAN_INPUT",
            "design": "REQUIRES_HUMAN_INPUT",
            "adjustment": "REQUIRES_HUMAN_INPUT",
            "measure": "RR", "model": "random", "tau_estimator": "PM", "interval": "HKSJ", "alpha": 0.05,
        },
        "limits": {"max_rounds": 5, "stagnation_rounds": 2, "max_llm_calls": 16,
                   "max_context_chars": 160000, "max_output_tokens": 12000},
    }


class Project:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.protocol_path = self.path / "protocol.json"
        if not self.protocol_path.is_file():
            raise WorkflowError("Project not initialized; run init first: " + str(self.path))
        self.protocol = validate(read_json(self.protocol_path), PROTOCOL_SCHEMA, "protocol")
        if self.protocol["analysis"]["alpha"] != 0.05:
            raise WorkflowError("Version 1 supports only two-sided 95% confidence intervals (alpha=0.05).")

    @classmethod
    def init(cls, path, topic="REQUIRES_HUMAN_INPUT"):
        path = Path(path).resolve()
        if path.exists() and any(path.iterdir()):
            raise WorkflowError("init requires a new or empty directory; existing files were not changed.")
        path.mkdir(parents=True, exist_ok=True)
        for role in ("reviewer", "writer"):
            (path / "knowledge_bases" / role).mkdir(parents=True, exist_ok=True)
        write_text(path / "knowledge_bases" / "README.md", (
            "# Role-specific source libraries\n\n"
            "reviewer/ stores published meta-analysis exemplars and their original PDFs.\n"
            "writer/ stores candidate primary-study reports and their original PDFs.\n\n"
            "Keep source URLs, identifiers and versions with the files. These folders archive\n"
            "original documents; knowledge.sqlite3 stores the role-scoped reading index.\n"
            "Placing a PDF here does not automatically parse it or update the index.\n"
            "Use the existing attach-text workflow for checked text exports.\n"
        ))
        write_json(path / "protocol.json", protocol_template(topic))
        write_text(path / "quality_assessment.md", (
            "# Human Quality Assessment\n\nREQUIRES_HUMAN_INPUT\n\n"
            "Record study-level risk-of-bias domains, supporting locations and adjudication;\n"
            "outcome-level certainty with reasons; search completion across databases;\n"
            "full-text exclusion reasons; overlapping cohort decisions; protocol deviations;\n"
            "registration and journal requirements. Identify the independent reviewers.\n"
        ))
        return cls(path)

    def require_protocol(self):
        text = str(self.protocol)
        if "REQUIRES_HUMAN_INPUT" in text:
            raise WorkflowError("Complete protocol.json before using real agents.")
        for key in ("topic", "eligibility", "target_journal", "registration"):
            if not self.protocol[key].strip():
                raise WorkflowError("Protocol field is empty: " + key)
        for value in list(self.protocol["pico"].values()) + [self.protocol["analysis"][key] for key in PLAN_FIELDS]:
            if not value.strip():
                raise WorkflowError("PICO and analysis group fields must be explicit and nonempty.")

    def quality_text(self):
        path = self.path / "quality_assessment.md"
        return path.read_text(encoding="utf-8") if path.exists() else ""
