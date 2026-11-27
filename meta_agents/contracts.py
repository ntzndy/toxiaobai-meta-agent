from jsonschema import Draft202012Validator

from .io import WorkflowError


def obj(fields):
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


def arr(items):
    return {"type": "array", "items": items}


S = {"type": "string"}
N = {"type": "number"}
B = {"type": "boolean"}


def choice(*values):
    return {"type": "string", "enum": list(values)}


EVIDENCE = obj({"paper_id": S, "chunk_id": S, "quote": S})
RULE = obj({
    "id": S,
    "criterion": S,
    "rationale": S,
    "scope": S,
    "writing_guidance": obj({
        "target_sections": arr(S),
        "recommended_action": S,
        "pitfalls": arr(S),
    }),
    "evidence": arr(EVIDENCE),
})
LEARNING = obj({"rules": arr(RULE), "limitations": arr(S)})
SEARCH_PLAN = obj({"reviewer_query": S, "writer_query": S, "rationale": S})
ROW = obj({
    "paper_id": S,
    "study_id": S,
    "cohort_id": S,
    "synthesis_id": S,
    "outcome": S,
    "comparison": S,
    "timepoint": S,
    "design": S,
    "adjustment": S,
    "measure": choice("RR", "OR", "HR", "MD"),
    "effect": N,
    "ci_lower": N,
    "ci_upper": N,
    "ci_level": N,
    "ci_method": choice("wald"),
    "evidence": arr(EVIDENCE),
})
SCREENING = obj({
    "paper_id": S,
    "decision": choice("include", "exclude", "unclear"),
    "reason": S,
    "evidence": arr(EVIDENCE),
})
EXTRACTION = obj({"screening": arr(SCREENING), "rows": arr(ROW), "questions": arr(S)})
CLAIM = obj({"claim": S, "evidence": arr(EVIDENCE)})
RESPONSE = obj({"issue_id": S, "response": S, "location": S})
GUIDANCE_APPLICATION = obj({
    "rule_id": S,
    "decision": choice("applied", "not_applicable", "blocked"),
    "explanation": S,
    "location": S,
})
MANUSCRIPT = obj({
    "markdown": S,
    "reported_statistics": obj({
        "k": {"type": "integer", "minimum": 2},
        "measure": choice("RR", "OR", "HR", "MD"),
        "effect": N, "ci_lower": N, "ci_upper": N,
        "tau_squared_analysis_scale": N, "I_squared_percent": N,
    }),
    "claims": arr(CLAIM),
    "guidance_applications": arr(GUIDANCE_APPLICATION),
    "responses": arr(RESPONSE),
    "unresolved": arr(S),
})
ISSUE = obj({
    "id": S,
    "severity": choice("critical", "major", "minor"),
    "category": S,
    "location": S,
    "problem": S,
    "required_action": S,
})
REVIEW = obj({
    "decision": choice("internal_ready", "revise", "needs_human"),
    "score": {"type": "integer", "minimum": 0, "maximum": 100},
    "summary": S,
    "checks": obj({
        "reporting": B,
        "methods": B,
        "numerical_consistency": B,
        "evidence_traceability": B,
        "claims_proportionate": B,
    }),
    "issues": arr(ISSUE),
    "resolved_issue_ids": arr(S),
})


def validate(value, schema, name):
    errors = sorted(Draft202012Validator(schema).iter_errors(value), key=lambda e: str(e.path))
    if errors:
        error = errors[0]
        location = ".".join(str(part) for part in error.path)
        raise WorkflowError("{} invalid at {}: {}".format(name, location or "<root>", error.message))
    return value
