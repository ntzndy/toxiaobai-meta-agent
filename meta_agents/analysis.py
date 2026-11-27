import math
import warnings

import numpy as np
import scipy
import statsmodels
from scipy.stats import norm
from statsmodels.stats.meta_analysis import combine_effects

from .contracts import EXTRACTION, validate
from .io import WorkflowError
from .project import PLAN_FIELDS


def check_extraction(extraction, protocol, kb):
    validate(extraction, EXTRACTION, "extraction")
    records = {p["metadata"]["paper_id"]: p for p in kb.corpus("writer")}
    screened = {}
    for item in extraction["screening"]:
        pid = item["paper_id"]
        if pid not in records or pid in screened or not item["reason"].strip():
            raise WorkflowError("Every writer paper needs exactly one explained screening decision.")
        if item["evidence"]:
            kb.verify_evidence(item["evidence"], "writer")
            if any(e["paper_id"] != pid for e in item["evidence"]):
                raise WorkflowError("Screening evidence must come from the screened report.")
        if item["decision"] == "include":
            if not records[pid]["has_fulltext"]:
                raise WorkflowError("Included studies require lawful full texts: " + pid)
            kb.verify_evidence(item["evidence"], "writer")
        screened[pid] = item["decision"]
    if set(screened) != set(records):
        raise WorkflowError("Screening omitted writer records.")
    seen_studies, seen_cohorts, row_papers = set(), set(), set()
    plan = protocol["analysis"]
    for row in extraction["rows"]:
        pid = row["paper_id"]
        if screened.get(pid) != "include":
            raise WorkflowError("An analysis row must reference an included primary-study report.")
        for key in PLAN_FIELDS + ("measure",):
            if row[key] != plan[key]:
                raise WorkflowError("Incompatible analysis group field: " + key)
        for key, seen in (("study_id", seen_studies), ("cohort_id", seen_cohorts)):
            value = row[key].strip()
            if not value or value.lower() in ("unknown", "unclear", "na", "n/a") or value in seen:
                raise WorkflowError("Missing or duplicate {}: correlated effects need human resolution.".format(key))
            seen.add(value)
        kb.verify_evidence(row["evidence"], "writer")
        if any(e["paper_id"] != pid for e in row["evidence"]):
            raise WorkflowError("Effect evidence must come from its own primary-study report.")
        values = [row[key] for key in ("effect", "ci_lower", "ci_upper", "ci_level")]
        if any(isinstance(value, bool) or not math.isfinite(value) for value in values):
            raise WorkflowError("Effect and confidence intervals must be finite real numbers.")
        if row["ci_level"] != 0.95 or row["ci_method"] != "wald":
            raise WorkflowError("Only reported two-sided 95% Wald intervals are supported.")
        if not row["ci_lower"] < row["effect"] < row["ci_upper"]:
            raise WorkflowError("Invalid confidence interval bounds.")
        if row["measure"] in ("RR", "OR", "HR") and row["ci_lower"] <= 0:
            raise WorkflowError("Ratio effects and interval bounds must be positive.")
        row_papers.add(pid)
    if row_papers != {pid for pid, decision in screened.items() if decision == "include"}:
        raise WorkflowError("Every included report needs one compatible analysis row in this single-group MVP.")
    return extraction


def transformed(row):
    convert = math.log if row["measure"] in ("RR", "OR", "HR") else float
    effect, lower, upper = [convert(row[key]) for key in ("effect", "ci_lower", "ci_upper")]
    if abs(effect - (lower + upper) / 2) > 0.1 * (upper - lower):
        raise WorkflowError("Interval is not approximately symmetric on the analysis scale; adjudicate it.")
    se = (upper - lower) / (2 * norm.ppf(0.975))
    return effect, se


def _fit(effects, variances):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return combine_effects(np.asarray(effects), np.asarray(variances), method_re="iterated", use_t=True)


def run_analysis(extraction, protocol):
    rows = extraction["rows"]
    if len(rows) < 2:
        raise WorkflowError("At least two independent compatible studies are required for pooling.")
    pairs = [transformed(row) for row in rows]
    effects, variances = [p[0] for p in pairs], [p[1] ** 2 for p in pairs]
    fit = _fit(effects, variances)
    if not np.isfinite([fit.mean_effect_re, fit.tau2, fit.var_hksj_re]).all() or fit.var_hksj_re <= 0:
        raise WorkflowError("Degenerate HKSJ variance; do not silently switch the prespecified method.")
    convert = math.exp if protocol["analysis"]["measure"] in ("RR", "OR", "HR") else float
    interval = fit.conf_int(alpha=0.05, use_t=True)[3]
    pooled = {"effect": convert(float(fit.mean_effect_re)),
              "ci_lower": convert(float(interval[0])), "ci_upper": convert(float(interval[1]))}
    if not all(math.isfinite(v) for v in pooled.values()):
        raise WorkflowError("Non-finite pooled estimate or interval.")
    study_results = [
        {**row, "analysis_effect": effect, "analysis_se": se, "weight": float(weight)}
        for row, (effect, se), weight in zip(rows, pairs, fit.weights_rel_re)
    ]
    leave_one_out = []
    if len(rows) >= 3:
        for i, row in enumerate(rows):
            reduced = _fit(effects[:i] + effects[i + 1:], variances[:i] + variances[i + 1:])
            leave_one_out.append({"omitted_study": row["study_id"],
                                  "pooled_effect": convert(float(reduced.mean_effect_re))})
    notes = [
        "Only the prespecified single synthesis group is implemented.",
        "Risk of bias, certainty, eligibility and clinical comparability require documented human assessment.",
        "No prediction interval or small-study/publication-bias test has been computed.",
        "Unmodified HKSJ can be narrow when residual heterogeneity is low; inspect with a statistician.",
    ]
    if len(rows) < 10:
        notes.append("Fewer than 10 studies: small-study asymmetry tests would be difficult to interpret.")
    return {
        "method": dict(protocol["analysis"]), "k": len(rows), "pooled": pooled,
        "tau_squared_analysis_scale": float(fit.tau2), "Q": max(0.0, float(fit.q)),
        "I_squared_percent": max(0.0, float(fit.i2) * 100),
        "studies": study_results, "leave_one_out": leave_one_out, "warnings": notes,
        "software": {"statsmodels": statsmodels.__version__, "numpy": np.__version__, "scipy": scipy.__version__},
    }


def forest_plot(analysis, path, synthetic=False):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rows = analysis["studies"]
    fig, ax = plt.subplots(figsize=(9, max(3.5, 0.45 * len(rows) + 2)))
    for i, row in enumerate(rows):
        ax.errorbar(row["effect"], i, xerr=[[row["effect"] - row["ci_lower"]],
                                           [row["ci_upper"] - row["effect"]]],
                    fmt="s", color="#246851", capsize=3)
    pooled = analysis["pooled"]
    ax.errorbar(pooled["effect"], len(rows),
                xerr=[[pooled["effect"] - pooled["ci_lower"]], [pooled["ci_upper"] - pooled["effect"]]],
                fmt="D", color="#983f4a", capsize=4)
    ax.set_yticks(list(range(len(rows) + 1)))
    ax.set_yticklabels([row["study_id"] for row in rows] + ["Pooled (PM / HKSJ)"])
    ratio = analysis["method"]["measure"] in ("RR", "OR", "HR")
    if ratio:
        ax.set_xscale("log")
    ax.axvline(1 if ratio else 0, color="#777777", linestyle="--", linewidth=0.8)
    ax.invert_yaxis()
    ax.set_xlabel(analysis["method"]["measure"] + " (95% CI)")
    ax.set_title("SYNTHETIC DEMO - NOT RESEARCH EVIDENCE" if synthetic else "Meta-analysis")
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)
