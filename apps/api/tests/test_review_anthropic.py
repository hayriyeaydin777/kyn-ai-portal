"""Run the real LangChain and Anthropic adapters against an in-memory transport."""

import json
from uuid import uuid4

import httpx
from anthropic import DefaultHttpxClient
from langchain_anthropic import ChatAnthropic

from app.models.agent_version import AgentVersion
from app.schemas.code_review import CodeReviewCreate
from app.services.review_agent import run_review

# The Anthropic SDK switched HTTP clients across supported releases.
if not issubclass(DefaultHttpxClient, httpx.Client):
    import httpx2 as httpx


def test_anthropic_receives_redacted_check_results_and_returns_a_draft():
    tools = ["run_code_review_checks", "generate_test_skeleton"]
    version = AgentVersion(
        agent_id=uuid4(),
        version=1,
        prompt_version="review-v1",
        input_schema="{}",
        output_schema="{}",
        allowed_tools=json.dumps(tools),
        status="approved",
    )
    review = CodeReviewCreate(source_snippet="def synthetic_double(x):\n    return x * 2")
    summary = "C006: Add a docstring."
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        first = len(requests) == 1
        block = (
            {"type": "tool_use", "id": "check_1", "name": tools[0], "input": {}}
            if first
            else {"type": "text", "text": summary}
        )
        return httpx.Response(
            200,
            json={
                "id": f"msg_{len(requests)}",
                "type": "message",
                "role": "assistant",
                "model": "offline-model",
                "content": [block],
                "stop_reason": "tool_use" if first else "end_turn",
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        model = ChatAnthropic(
            model="offline-model",
            api_key="offline",
            base_url="https://example.invalid",
            http_client=client,
            max_retries=0,
        )
        draft = run_review(version, review, model)

    first, second = requests
    assert {tool["name"] for tool in first["tools"]} == set(tools)
    assert all(not tool["input_schema"].get("properties") for tool in first["tools"])
    result = second["messages"][-1]["content"][0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "check_1"
    assert "C006" in result["content"]
    assert "synthetic_double" not in json.dumps(requests)
    assert draft.summary == summary
    assert draft.tools_used == ["run_code_review_checks"]
    assert draft.test_skeleton is None
