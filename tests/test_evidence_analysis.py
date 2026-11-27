import numpy as np
import pytest

from meta_agents.analysis import check_extraction, run_analysis, transformed
from meta_agents.io import WorkflowError, parse_json, read_json
from meta_agents.retrieval import parse_articles


def test_unknown_or_fabricated_evidence_rejected(prepared):
    _, kb, _ = prepared
    record = kb.corpus("writer")[0]
    evidence = {"paper_id": record["metadata"]["paper_id"], "chunk_id": record["chunks"][0]["chunk_id"],
                "quote": "A wholly invented numerical result"}
    with pytest.raises(WorkflowError, match="fabricated"):
        kb.verify_evidence([evidence], "writer")


def test_collection_boundary_is_enforced(prepared):
    _, kb, _ = prepared
    record = kb.corpus("reviewer")[0]
    chunk = record["chunks"][0]
    with pytest.raises(WorkflowError):
        kb.verify_evidence([{"paper_id": record["metadata"]["paper_id"],
                             "chunk_id": chunk["chunk_id"], "quote": chunk["text"]}], "writer")
    assert kb.add_paper("writer", {"paper_id": "DEMO:bad-review",
                                  "publication_types": ["Meta-Analysis"], "citation_status": "synthetic"}) is False


@pytest.mark.parametrize("field,value", [
    ("cohort_id", "DEMO-cohort-1"), ("study_id", "DEMO-study-1"),
    ("measure", "HR"), ("timepoint", "5 years"), ("adjustment", "adjusted"),
    ("ci_lower", -1), ("ci_level", 0.9), ("effect", float("nan")),
])
def test_invalid_or_incompatible_rows_rejected(prepared, field, value):
    project, kb, _ = prepared
    data = read_json(project.path / "extraction.proposed.json")
    data["rows"][1][field] = value
    with pytest.raises(WorkflowError):
        check_extraction(data, project.protocol, kb)


def test_all_records_must_be_screened(prepared):
    project, kb, _ = prepared
    data = read_json(project.path / "extraction.proposed.json")
    data["screening"].pop()
    with pytest.raises(WorkflowError, match="omitted"):
        check_extraction(data, project.protocol, kb)


def test_ratio_transformation_has_known_value():
    row = {"measure": "RR", "effect": 2, "ci_lower": 1, "ci_upper": 4}
    effect, se = transformed(row)
    assert effect == pytest.approx(np.log(2))
    assert se == pytest.approx((np.log(4) - np.log(1)) / (2 * 1.959963984540054))


def test_asymmetric_ci_requires_adjudication():
    with pytest.raises(WorkflowError, match="symmetric"):
        transformed({"measure": "RR", "effect": 1.5, "ci_lower": 0.2, "ci_upper": 1.6})


def test_pool_matches_published_library_contract(prepared):
    from statsmodels.stats.meta_analysis import combine_effects
    project, _, _ = prepared
    extraction = read_json(project.path / "extraction.proposed.json")
    result = run_analysis(extraction, project.protocol)
    pairs = [transformed(row) for row in extraction["rows"]]
    reference = combine_effects(np.array([p[0] for p in pairs]),
                                np.array([p[1] ** 2 for p in pairs]),
                                method_re="iterated", use_t=True)
    ci = reference.conf_int(use_t=True)[3]
    assert result["pooled"]["effect"] == pytest.approx(np.exp(reference.mean_effect_re))
    assert result["pooled"]["ci_lower"] == pytest.approx(np.exp(ci[0]))
    assert result["pooled"]["ci_upper"] == pytest.approx(np.exp(ci[1]))
    assert sum(row["weight"] for row in result["studies"]) == pytest.approx(1)
    assert len(result["leave_one_out"]) == 4
    assert result["I_squared_percent"] >= 0


def test_no_pooling_one_study(prepared):
    project, _, _ = prepared
    data = read_json(project.path / "extraction.proposed.json")
    data["rows"] = data["rows"][:1]
    with pytest.raises(WorkflowError, match="two"):
        run_analysis(data, project.protocol)


def test_pubmed_metadata_xml_parsing_and_retraction_flag():
    xml = """<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID>
    <Article><ArticleTitle>A <i>formatted</i> title</ArticleTitle>
    <Journal><Title>Test Journal</Title><JournalIssue><PubDate><Year>2024</Year></PubDate></JournalIssue></Journal>
    <Abstract><AbstractText Label="RESULTS">A source abstract.</AbstractText></Abstract>
    <PublicationTypeList><PublicationType>Journal Article</PublicationType></PublicationTypeList></Article>
    <CommentsCorrectionsList><CommentsCorrections RefType="RetractionIn"><PMID>124</PMID>
    </CommentsCorrections></CommentsCorrectionsList></MedlineCitation>
    <PubmedData><ArticleIdList><ArticleId IdType="doi">10.1000/ABC</ArticleId></ArticleIdList></PubmedData>
    </PubmedArticle></PubmedArticleSet>"""
    paper = parse_articles(xml)[0]
    assert paper["paper_id"] == "PMID:123"
    assert paper["title"] == "A formatted title"
    assert paper["doi"] == "10.1000/abc"
    assert paper["flagged"] is True
    assert paper["abstract"] == "RESULTS: A source abstract."


def test_retracted_articles_are_quarantined(prepared):
    _, kb, _ = prepared
    assert kb.add_paper("writer", {
        "paper_id": "DEMO:retracted", "publication_types": ["Retracted Publication"],
        "citation_status": "synthetic",
    }) is False
    assert kb.events("quarantined")


def test_new_retraction_removes_previously_active_source(prepared):
    project, kb, workflow = prepared
    record = kb.corpus("writer")[0]
    metadata = record["metadata"]
    evidence = {"paper_id": metadata["paper_id"], "chunk_id": record["chunks"][0]["chunk_id"],
                "quote": record["chunks"][0]["text"]}
    assert kb.add_paper("writer", {**metadata, "publication_types": ["Retracted Publication"]}) is False
    assert metadata["paper_id"] not in [item["metadata"]["paper_id"] for item in kb.corpus("writer")]
    with pytest.raises(WorkflowError, match="Quarantined"):
        kb.verify_evidence([evidence], "writer")
    assert kb.add_paper("writer", metadata) is False
    assert workflow.run()["status"] == "NEEDS_HUMAN"


@pytest.mark.parametrize("text", ['{"a":1,"a":2}', '{"a":NaN}', '{"a":Infinity}'])
def test_json_rejects_ambiguous_or_nonfinite_values(text):
    with pytest.raises(ValueError):
        parse_json(text)
