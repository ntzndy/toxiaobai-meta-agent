import argparse
import json
import sys
from pathlib import Path

from .io import WorkflowError
from .knowledge import KnowledgeBase
from .project import Project
from .retrieval import RetrieverAgent
from .workflow import Workflow, status


def parser():
    root = argparse.ArgumentParser(description="Evidence-traceable three-role meta-analysis agents.")
    commands = root.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="Create a new project and protocol template.")
    init.add_argument("project")
    init.add_argument("--topic", default="REQUIRES_HUMAN_INPUT")
    for name in ("plan-search", "search", "learn", "extract", "approval-template", "run", "status"):
        command = commands.add_parser(name)
        command.add_argument("project")
    attach = commands.add_parser("attach-text", help="Attach lawfully obtained UTF-8 text/Markdown to an indexed paper.")
    attach.add_argument("project")
    attach.add_argument("--collection", required=True, choices=("reviewer", "writer"))
    attach.add_argument("--paper-id", required=True)
    attach.add_argument("--file", required=True)
    attach.add_argument("--access-note", required=True)
    corpus = commands.add_parser("corpus", help="Inspect one isolated collection including evidence chunk IDs.")
    corpus.add_argument("project")
    corpus.add_argument("--collection", required=True, choices=("reviewer", "writer"))
    demo = commands.add_parser("demo", help="Run fabricated data and a deterministic model without an API key.")
    demo.add_argument("project", nargs="?", default="demo-output")
    demo.add_argument("--stall", action="store_true", help="Demonstrate non-convergence handling.")
    return root


def execute(args):
    if args.command == "init":
        project = Project.init(args.project, args.topic)
        with KnowledgeBase(project.path):
            pass
        return {"project": str(project.path), "next": "Complete protocol.json; no LLM or database search was run."}
    if args.command == "demo":
        from .demo import create_demo
        _, result = create_demo(args.project, "stall" if args.stall else "converge")
        return result
    project = Project(args.project)
    with KnowledgeBase(project.path) as kb:
        workflow = Workflow(project, kb)
        if args.command == "status":
            return status(project, kb)
        if args.command == "corpus":
            return kb.corpus(args.collection)
        if args.command == "attach-text":
            path = Path(args.file).resolve()
            if path.suffix.lower() not in (".txt", ".md"):
                raise WorkflowError("Provide a checked UTF-8 .txt/.md export; binary PDF ingestion is not implemented.")
            kb.attach_text(args.collection, args.paper_id, path.read_text(encoding="utf-8"),
                           args.access_note + " | imported from " + str(path))
            return {"attached": args.paper_id, "collection": args.collection,
                    "notice": "Source attached, not independently verified; old approvals are invalidated."}
        if args.command == "plan-search":
            return RetrieverAgent(project, kb, workflow.llm).plan()
        if args.command == "search":
            return RetrieverAgent(project, kb).search()
        if args.command == "learn":
            return workflow.learn()
        if args.command == "extract":
            return workflow.extract()
        if args.command == "approval-template":
            return {"template": str(workflow.approval_template()),
                    "next": "People review inputs and create approvals.json; agents must not approve."}
        if args.command == "run":
            return workflow.run()
    raise WorkflowError("Unknown command.")


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = execute(args)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        status_code = result.get("status") if isinstance(result, dict) else None
        return 0 if status_code in (None, "INTERNAL_READY", "DEMO_INTERNAL_READY") else 2
    except (WorkflowError, ValueError, OSError) as error:
        print("Stopped: " + str(error), file=sys.stderr)
        return 2
