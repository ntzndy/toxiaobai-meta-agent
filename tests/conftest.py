import pytest

from meta_agents.demo import DemoLLM, create_demo
from meta_agents.knowledge import KnowledgeBase
from meta_agents.workflow import Workflow


@pytest.fixture
def demo_project(tmp_path):
    project, result = create_demo(tmp_path / "demo")
    assert result["status"] == "DEMO_INTERNAL_READY"
    return project


@pytest.fixture
def prepared(demo_project):
    with KnowledgeBase(demo_project.path) as kb:
        yield demo_project, kb, Workflow(demo_project, kb, DemoLLM(kb))
