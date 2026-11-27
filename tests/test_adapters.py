import json
import urllib.error

import pytest

from meta_agents.contracts import S, obj
from meta_agents.io import WorkflowError, parse_json
from meta_agents.llm import ResponsesLLM
from meta_agents.project import protocol_template
from meta_agents.retrieval import PubMed, RetrieverAgent


class Response:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self):
        return self.data.encode("utf-8")


def provider(monkeypatch, **changes):
    monkeypatch.setenv("OPENAI_API_KEY", "unit-test-secret")
    monkeypatch.setenv("META_MODEL", "unit-test-model")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://example.invalid/v1")
    limits = {**protocol_template()["limits"], **changes}
    audit = []
    llm = ResponsesLLM(limits, lambda kind, payload: audit.append((kind, payload)))
    return llm, audit


def successful_response(value):
    return Response(json.dumps({"status": "completed", "id": "test-response",
                                "output": [{"type": "message", "content": [
                                    {"type": "output_text", "text": json.dumps(value)}]}]}))


def test_responses_request_and_redacted_audit(monkeypatch):
    llm, audit = provider(monkeypatch)
    requests = []

    def open_request(request, timeout):
        requests.append((request, timeout))
        return successful_response({"answer": "ok"})

    monkeypatch.setattr("urllib.request.urlopen", open_request)
    result = llm.complete("writer", "test", obj({"answer": S}), {"text": "private article"})
    assert result == {"answer": "ok"}
    body = parse_json(requests[0][0].data.decode())
    assert body["store"] is False
    assert body["text"]["format"]["strict"] is True
    assert requests[0][1] == 180
    assert "unit-test-secret" not in str(audit)
    assert "private article" not in str(audit)


def test_call_cap_prevents_another_request(monkeypatch):
    llm, _ = provider(monkeypatch, max_llm_calls=1)
    calls = []

    def request(*args, **kwargs):
        calls.append(1)
        return successful_response({"answer": "ok"})

    monkeypatch.setattr("urllib.request.urlopen", request)
    llm.complete("writer", "test", obj({"answer": S}), {})
    with pytest.raises(WorkflowError, match="budget"):
        llm.complete("writer", "test", obj({"answer": S}), {})
    assert len(calls) == 1


def test_context_limit_does_not_truncate_or_call(monkeypatch):
    llm, _ = provider(monkeypatch, max_context_chars=10)
    with pytest.raises(WorkflowError, match="silently truncated"):
        llm.complete("writer", "test", obj({"answer": S}), {"article": "x" * 100})
    assert llm.calls == 0


def test_incomplete_or_refused_output_is_not_used(monkeypatch):
    llm, _ = provider(monkeypatch)
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: Response('{"status":"incomplete"}'))
    with pytest.raises(WorkflowError, match="incomplete"):
        llm.complete("writer", "test", obj({"answer": S}), {})


def test_http_errors_do_not_retry_or_expose_response(monkeypatch):
    llm, _ = provider(monkeypatch)
    calls = []

    def request(*args, **kwargs):
        calls.append(1)
        raise urllib.error.HTTPError("https://example.invalid", 429, "sensitive provider body", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", request)
    with pytest.raises(WorkflowError, match="HTTP 429") as error:
        llm.complete("writer", "test", obj({"answer": S}), {})
    assert "sensitive" not in str(error.value)
    assert len(calls) == 1


def test_missing_key_does_not_use_codex_credentials(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("META_MODEL", raising=False)
    with pytest.raises(WorkflowError, match="Set OPENAI"):
        ResponsesLLM(protocol_template()["limits"], lambda *a: None)


def test_http_base_url_not_allowed(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("META_MODEL", "test")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://example.invalid")
    with pytest.raises(WorkflowError, match="HTTPS"):
        ResponsesLLM(protocol_template()["limits"], lambda *a: None)


def test_pubmed_rate_limit_has_bounded_retries():
    calls = []

    def open_request(*args, **kwargs):
        calls.append(1)
        raise urllib.error.HTTPError("https://example.invalid", 429, "rate limit", {}, None)

    client = PubMed(email="researcher@example.org", opener=open_request, sleep=lambda _: None)
    with pytest.raises(WorkflowError, match="HTTP 429"):
        client.search("example", 100)
    assert len(calls) == 3


def test_pubmed_search_keeps_cap_visible():
    client = PubMed(email="researcher@example.org", sleep=lambda _: None,
                    opener=lambda *a, **kw: Response('{"esearchresult":{"count":"200","idlist":["123","124"]}}'))
    count, ids = client.search("example", 2)
    assert count == 200
    assert ids == ["123", "124"]


def test_retrieval_preserves_query_and_truncation(prepared):
    project, kb, _ = prepared

    class FakePubMed:
        def search(self, query, cap):
            return 200, ["999"]

        def fetch(self, ids):
            return [{"paper_id": "PMID:999", "pmid": "999",
                     "publication_types": ["Meta-Analysis"], "citation_status": "verified_pubmed"}]

    result = RetrieverAgent(project, kb, pubmed=FakePubMed()).search()
    assert all(item["truncated"] for item in result)
    assert result[0]["query"] == project.protocol["search"]["reviewer_query"]
    assert result[0]["routed"] == ["PMID:999"]
    assert result[1]["routed"] == []
