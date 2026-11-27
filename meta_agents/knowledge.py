import sqlite3
from pathlib import Path

from .io import WorkflowError, canonical, digest, now, parse_json


COLLECTIONS = ("reviewer", "writer")
REVIEW_TYPES = {"Meta-Analysis", "Systematic Review", "Review"}
UNSAFE_TYPES = {"Retracted Publication", "Retraction of Publication", "Published Erratum",
                "Expression of Concern", "Corrected and Republished Article"}


class KnowledgeBase:
    def __init__(self, project):
        self.path = Path(project) / "knowledge.sqlite3"
        self.db = sqlite3.connect(str(self.path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS papers (
                collection TEXT NOT NULL CHECK(collection IN ('reviewer','writer')),
                paper_id TEXT NOT NULL,
                metadata TEXT NOT NULL,
                fulltext TEXT NOT NULL DEFAULT '',
                access_note TEXT NOT NULL DEFAULT '',
                PRIMARY KEY(collection, paper_id)
            );
            CREATE TABLE IF NOT EXISTS chunks (
                collection TEXT NOT NULL, paper_id TEXT NOT NULL,
                chunk_id TEXT NOT NULL, locator TEXT NOT NULL, text TEXT NOT NULL,
                PRIMARY KEY(collection, paper_id, chunk_id)
            );
            CREATE TABLE IF NOT EXISTS events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL
            );
        """)
        self.db.commit()

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def event(self, kind, payload):
        with self.db:
            self.db.execute("INSERT INTO events(timestamp,kind,payload) VALUES (?,?,?)",
                            (now(), kind, canonical(payload)))

    def events(self, kind=None):
        query = "SELECT timestamp,kind,payload FROM events"
        args = ()
        if kind:
            query += " WHERE kind=?"
            args = (kind,)
        query += " ORDER BY event_id"
        return [{"timestamp": r["timestamp"], "kind": r["kind"], "payload": parse_json(r["payload"])}
                for r in self.db.execute(query, args)]

    def add_paper(self, collection, paper):
        if collection not in COLLECTIONS:
            raise WorkflowError("Unknown knowledge collection.")
        types = set(paper.get("publication_types", []))
        if types & UNSAFE_TYPES or paper.get("flagged", False):
            quarantined = {**paper, "quarantined": True}
            with self.db:
                self.db.execute("UPDATE papers SET metadata=? WHERE paper_id=?",
                                (canonical(quarantined), paper["paper_id"]))
            self.event("quarantined", {"paper_id": paper["paper_id"], "types": sorted(types)})
            return False
        existing = self.db.execute("SELECT metadata FROM papers WHERE paper_id=?", (paper["paper_id"],)).fetchall()
        if any(parse_json(item["metadata"]).get("quarantined") for item in existing):
            self.event("quarantine_requires_adjudication", {"paper_id": paper["paper_id"]})
            return False
        if collection == "reviewer" and "Meta-Analysis" not in types:
            raise WorkflowError("Reviewer exemplars must be indexed meta-analyses.")
        if collection == "writer" and types & REVIEW_TYPES:
            self.event("review_lead", {"paper_id": paper["paper_id"], "reason": "Not primary evidence."})
            return False
        if paper.get("citation_status") not in ("verified_pubmed", "synthetic"):
            raise WorkflowError("Unverified citations cannot enter the automated evidence corpus.")
        with self.db:
            self.db.execute(
                """INSERT INTO papers(collection,paper_id,metadata) VALUES (?,?,?)
                   ON CONFLICT(collection,paper_id) DO UPDATE SET metadata=excluded.metadata""",
                (collection, paper["paper_id"], canonical(paper)),
            )
        return True

    def attach_text(self, collection, paper_id, text, access_note):
        if not text.strip() or not access_note.strip():
            raise WorkflowError("Nonempty full text and lawful source/access note are required.")
        if not self.db.execute("SELECT 1 FROM papers WHERE collection=? AND paper_id=?",
                               (collection, paper_id)).fetchone():
            raise WorkflowError("Paper not found in the selected collection: " + paper_id)
        lines = text.splitlines()
        content_hash = digest(text)[:16]
        with self.db:
            self.db.execute("UPDATE papers SET fulltext=?,access_note=? WHERE collection=? AND paper_id=?",
                            (text, access_note, collection, paper_id))
            self.db.execute("DELETE FROM chunks WHERE collection=? AND paper_id=?", (collection, paper_id))
            for start in range(0, len(lines), 20):
                end = min(start + 20, len(lines))
                chunk_id = "{}:{}:L{}-{}".format(paper_id, content_hash, start + 1, end)
                self.db.execute("INSERT INTO chunks VALUES (?,?,?,?,?)",
                                (collection, paper_id, chunk_id, "L{}-{}".format(start + 1, end),
                                 "\n".join(lines[start:end])))
        self.event("fulltext_attached", {"collection": collection, "paper_id": paper_id,
                                        "sha256": digest(text), "access_note": access_note})

    def corpus(self, collection):
        if collection not in COLLECTIONS:
            raise WorkflowError("Unknown knowledge collection.")
        records = []
        for row in self.db.execute("SELECT * FROM papers WHERE collection=? ORDER BY paper_id", (collection,)):
            metadata = parse_json(row["metadata"])
            if metadata.get("quarantined"):
                continue
            chunks = [dict(chunk) for chunk in self.db.execute(
                "SELECT chunk_id,locator,text FROM chunks WHERE collection=? AND paper_id=? ORDER BY rowid",
                (collection, row["paper_id"]))]
            records.append({"metadata": metadata, "has_fulltext": bool(row["fulltext"]),
                            "access_note": row["access_note"], "chunks": chunks})
        return records

    def verify_evidence(self, evidence, collection, require=True):
        if require and not evidence:
            raise WorkflowError("At least one exact source quote is required.")
        for item in evidence:
            paper = self.db.execute("SELECT metadata FROM papers WHERE collection=? AND paper_id=?",
                                    (collection, item["paper_id"])).fetchone()
            if paper and parse_json(paper["metadata"]).get("quarantined"):
                raise WorkflowError("Quarantined source cannot support evidence: " + item["paper_id"])
            row = self.db.execute(
                "SELECT text FROM chunks WHERE collection=? AND paper_id=? AND chunk_id=?",
                (collection, item["paper_id"], item["chunk_id"])).fetchone()
            quote = item["quote"].strip()
            if not row or len(quote) < 8 or quote not in row["text"]:
                raise WorkflowError("Missing or fabricated source quote: " + item["paper_id"])

    def snapshot(self):
        return {collection: self.corpus(collection) for collection in COLLECTIONS}
