import json
from uuid import uuid4

import pytest
from langchain.messages import AIMessage
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel

from app.models.agent_version import AgentVersion
from app.providers.offline_review import OfflineReviewModel
from app.schemas.code_review import CodeReviewCreate
from app.services.review_agent import CHECK, SKELETON, ReviewError, run_review
from scripts import review_agent as demo


class ScriptedModel(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


@pytest.fixture
def version():
    return AgentVersion(
        agent_id=uuid4(),
        version=1,
        prompt_version="review-v1",
        status="approved",
        input_schema="{}",
        output_schema="{}",
        allowed_tools=json.dumps([CHECK, SKELETON]),
    )


@pytest.fixture
def review():
    return CodeReviewCreate(source_snippet="def capacity(limit, used):\n    return limit - used\n")


def _call(name, **args):
    return {"id": str(uuid4()), "name": name, "args": args}


def _request(*calls):
    return AIMessage(content="", tool_calls=list(calls))


def test_review_runs_portal_tools_without_executing_source(version, review):
    review.source_snippet += "raise RuntimeError('must never execute')\n"
    draft = run_review(version, review, OfflineReviewModel())
    assert draft.tools_used == [CHECK, SKELETON]
    assert [f.rule_id for f in draft.findings] == ["C006"]
    assert "C006" in draft.summary
    assert "test_capacity_happy_path" in draft.test_skeleton


def test_catalog_can_disable_test_generation(version, review):
    version.allowed_tools = json.dumps([CHECK])
    draft = run_review(version, review, OfflineReviewModel())
    assert draft.tools_used == [CHECK]
    assert draft.test_skeleton is None
    rogue = ScriptedModel(responses=[_request(_call(CHECK)), _request(_call(SKELETON))])
    with pytest.raises(ReviewError, match="permitted"):
        run_review(version, review, rogue)


def test_high_severity_blocks_test_generation_even_if_requested(version):
    review = CodeReviewCreate(source_snippet="def broken(:")
    draft = run_review(version, review, OfflineReviewModel())
    assert draft.tools_used == [CHECK]
    assert "C005" in draft.summary
    rogue = ScriptedModel(responses=[_request(_call(CHECK)), _request(_call(SKELETON))])
    with pytest.raises(ReviewError, match="blocked"):
        run_review(version, review, rogue)


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "draft"),
        ("status", "retired"),
        ("prompt_version", "another-v1"),
        ("allowed_tools", "{"),
        ("allowed_tools", "{}"),
        ("allowed_tools", "[{}]"),
        ("allowed_tools", "[]"),
        ("allowed_tools", json.dumps([CHECK, "read_evidence"])),
        ("allowed_tools", json.dumps([CHECK, "unknown_tool"])),
    ],
)
def test_bad_version_fails_before_model_invocation(version, review, field, value):
    setattr(version, field, value)
    with pytest.raises(ReviewError):
        run_review(version, review, ScriptedModel(responses=[]))


@pytest.mark.parametrize(
    "responses",
    [
        [_request(_call(SKELETON))],
        [_request(_call("unregistered"))],
        [_request(_call(CHECK, source="replacement"))],
        [_request(_call(CHECK), _call(SKELETON))],
        [_request(_call(CHECK)), _request(_call(CHECK))],
        [_request(_call(CHECK)), _request(_call(SKELETON)), _request(_call(SKELETON))],
        [AIMessage(content="Skipped checks.")],
        [_request(_call(CHECK)), AIMessage(content=" ")],
        [_request(_call(CHECK)), AIMessage(content="No problems here.")],
        [_request(_call(CHECK)), AIMessage(content="C999 invented finding")],
    ],
)
def test_invalid_turn_cannot_return_a_draft(version, review, responses):
    with pytest.raises(ReviewError):
        run_review(version, review, ScriptedModel(responses=responses))


def test_demo_never_selects_a_live_model_implicitly(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "claude")
    assert isinstance(demo._model(None), OfflineReviewModel)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ReviewError, match="ANTHROPIC_API_KEY"):
        demo._model("example-model")


def test_no_findings_needs_no_citation(version):
    review = CodeReviewCreate(
        source_snippet='def capacity():\n    """Return the limit."""\n    return 7'
    )
    draft = run_review(version, review, OfflineReviewModel())
    assert draft.findings == []
    assert "No findings" in draft.summary


def test_reads_catalog_version_without_advancing_it(session, monkeypatch, version):
    monkeypatch.setattr("app.db.engine", session.get_bind())
    version.status = "draft"
    session.add(version)
    session.commit()
    assert demo._version(version.id).status == "draft"
    with pytest.raises(ReviewError, match="not found"):
        demo._version(uuid4())
