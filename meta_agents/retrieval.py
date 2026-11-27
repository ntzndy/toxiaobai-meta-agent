import os
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from .contracts import SEARCH_PLAN
from .io import WorkflowError, parse_json, write_json


API = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"


def node_text(node):
    return "".join(node.itertext()).strip() if node is not None else ""


def parse_articles(xml):
    root = ET.fromstring(xml)
    if root.find(".//ERROR") is not None:
        raise WorkflowError("PubMed returned an XML error.")
    papers = []
    for article in root.findall(".//PubmedArticle"):
        citation = article.find("MedlineCitation")
        pmid = node_text(citation.find("PMID"))
        if not pmid.isdigit():
            raise WorkflowError("PubMed record missing a valid PMID.")
        core = citation.find("Article")
        doi = ""
        for identifier in article.findall("./PubmedData/ArticleIdList/ArticleId"):
            if identifier.get("IdType") == "doi":
                doi = node_text(identifier).lower()
        corrections = [{"type": item.get("RefType", ""), "pmid": node_text(item.find("PMID"))}
                       for item in citation.findall("./CommentsCorrectionsList/CommentsCorrections")]
        flagged = any(item["type"] in {
            "RetractionIn", "RetractionOf", "ExpressionOfConcernIn", "ExpressionOfConcernFor",
            "ErratumIn", "UpdateIn", "RepublishedIn",
        } for item in corrections)
        abstract = "\n".join(
            (part.get("Label", "") + ": " if part.get("Label") else "") + node_text(part)
            for part in core.findall("./Abstract/AbstractText")
        )
        papers.append({
            "paper_id": "PMID:" + pmid, "pmid": pmid, "doi": doi,
            "title": node_text(core.find("ArticleTitle")),
            "journal": node_text(core.find("./Journal/Title")),
            "publication_date": node_text(core.find("./Journal/JournalIssue/PubDate")),
            "authors": [node_text(a.find("LastName")) + " " + node_text(a.find("Initials"))
                        for a in core.findall("./AuthorList/Author")],
            "abstract": abstract,
            "publication_types": [node_text(t) for t in core.findall("./PublicationTypeList/PublicationType")],
            "citation_status": "verified_pubmed", "corrections": corrections, "flagged": flagged,
        })
    return papers


class PubMed:
    def __init__(self, email=None, opener=None, sleep=time.sleep):
        self.email = email or os.environ.get("NCBI_EMAIL", "")
        if not self.email or "@" not in self.email:
            raise WorkflowError("Set NCBI_EMAIL to a real contact email before querying PubMed.")
        self.key = os.environ.get("NCBI_API_KEY", "")
        self.opener = opener or urllib.request.urlopen
        self.sleep = sleep

    def request(self, endpoint, params):
        values = {**params, "db": "pubmed", "tool": "meta_analysis_agents", "email": self.email}
        if self.key:
            values["api_key"] = self.key
        data = urllib.parse.urlencode(values).encode("ascii")
        request = urllib.request.Request(API + endpoint, data=data, method="POST")
        for attempt in range(3):
            self.sleep(0.4)
            try:
                with self.opener(request, timeout=60) as response:
                    return response.read().decode("utf-8")
            except urllib.error.HTTPError as error:
                if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                    raise WorkflowError("PubMed HTTP {}; search not completed.".format(error.code)) from error
                self.sleep(2 ** attempt)
            except (urllib.error.URLError, TimeoutError, OSError) as error:
                raise WorkflowError("PubMed connection failed; search not completed.") from error
        raise WorkflowError("PubMed request failed.")

    def search(self, query, retmax):
        raw = parse_json(self.request("esearch.fcgi", {
            "term": query, "retmax": retmax, "retmode": "json", "sort": "pub date",
        }))
        result = raw.get("esearchresult", {})
        if result.get("ERROR") or result.get("errorlist") or "count" not in result:
            raise WorkflowError("PubMed rejected the search; inspect the query.")
        return int(result["count"]), result.get("idlist", [])

    def fetch(self, ids):
        papers = []
        for start in range(0, len(ids), 100):
            batch = ids[start:start + 100]
            papers.extend(parse_articles(self.request("efetch.fcgi", {
                "id": ",".join(batch), "retmode": "xml", "rettype": "abstract",
            })))
        if {p["pmid"] for p in papers} != set(ids):
            raise WorkflowError("PubMed fetch was incomplete; no successful search was recorded.")
        return papers


class RetrieverAgent:
    def __init__(self, project, kb, llm=None, pubmed=None):
        self.project, self.kb, self.llm, self.pubmed = project, kb, llm, pubmed

    def plan(self):
        self.project.require_protocol()
        proposal = self.llm.complete("retriever", "Propose two reproducible PubMed searches.", SEARCH_PLAN,
                                     {"protocol": self.project.protocol})
        write_json(self.project.path / "search_plan.proposed.json", proposal)
        return proposal

    def search(self):
        self.project.require_protocol()
        client = self.pubmed or PubMed()
        summaries = []
        for collection in ("reviewer", "writer"):
            query = self.project.protocol["search"][collection + "_query"].strip()
            if not query:
                raise WorkflowError("Set both queries in protocol.json; plan-search can propose them.")
        for collection in ("reviewer", "writer"):
            query = self.project.protocol["search"][collection + "_query"].strip()
            cap = self.project.protocol["search"]["retmax"]
            self.kb.event("search_started", {"collection": collection, "database": "PubMed", "query": query})
            try:
                count, ids = client.search(query, cap)
                papers = client.fetch(ids)
                routed, skipped = [], []
                for paper in papers:
                    if collection == "reviewer" and "Meta-Analysis" not in paper["publication_types"]:
                        skipped.append(paper["paper_id"])
                        continue
                    if self.kb.add_paper(collection, paper):
                        routed.append(paper["paper_id"])
                    else:
                        skipped.append(paper["paper_id"])
                summary = {"collection": collection, "database": "PubMed", "query": query,
                           "total": count, "retrieved": len(ids), "retmax": cap,
                           "truncated": count > len(ids), "ids": ids, "routed": routed, "skipped": skipped}
                self.kb.event("search_completed", summary)
                summaries.append(summary)
            except Exception:
                self.kb.event("search_failed", {"collection": collection, "database": "PubMed", "query": query})
                raise
        write_json(self.project.path / "search_ledger.json", self.kb.events("search_completed"))
        return summaries
