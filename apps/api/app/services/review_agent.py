"""LangChain review agent for the portal's synthetic Python examples."""

import json
import re
from dataclasses import dataclass

from langchain.agents import create_agent
from langchain.agents.middleware import AgentState, Runtime, after_model
from langchain.messages import AIMessage, ToolMessage
from langchain.tools import tool
from langchain_core.language_models import BaseChatModel
from langsmith import tracing_context

from app.data.agent_tool_catalog import validate_tools
from app.models.agent_version import AgentVersion
from app.schemas.code_review import CodeReviewCreate
from app.services.code_review_checks import CodeFinding, run_all_checks
from app.services.test_skeleton_generator import generate_test_skeleton

CHECK = "run_code_review_checks"
SKELETON = "generate_test_skeleton"
PROMPT_VERSION = "review-v1"
PROMPT = """Review the synthetic Python sample using the tools provided.
First call run_code_review_checks. If available and useful, request a test
skeleton after the checks, unless a high severity finding needs attention first.
Use one tool per turn, each at most once, with no arguments. Finish with a short
draft for a human reviewer. Include a rule ID if there are findings, and only
cite IDs from the checks. Never claim tests ran."""


class ReviewError(ValueError):
    """A version, tool call or final draft violated the review contract."""


@dataclass
class ReviewDraft:
    summary: str
    findings: list[CodeFinding]
    tools_used: list[str]
    test_skeleton: str | None


def _review_tools(version: AgentVersion) -> set[str]:
    if version.status != "approved" or version.prompt_version != PROMPT_VERSION:
        raise ReviewError("An approved review-v1 agent version is required.")
    try:
        names = json.loads(version.allowed_tools)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ReviewError("Invalid tool configuration.") from exc
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise ReviewError("Invalid tool configuration.")
    allowed = set(names)
    if validate_tools(names) or CHECK not in allowed or allowed - {CHECK, SKELETON}:
        raise ReviewError(
            "Review requires code checks and permits only the optional test skeleton."
        )
    return allowed


def run_review(
    version: AgentVersion, review: CodeReviewCreate, model: BaseChatModel
) -> ReviewDraft:
    """Run one bounded, read-only review. The caller supplies the model and catalog version."""
    allowed = _review_tools(version)
    source = review.source_snippet

    @tool(CHECK, response_format="content_and_artifact")
    def checks() -> tuple[str, list[CodeFinding]]:
        """Inspect the fixed Python sample for code quality issues without executing it."""
        findings = run_all_checks(source)
        # Keep identifiers, source and local result objects out of the model context.
        evidence = [
            {
                "rule_id": f.rule_id,
                "line": f.line,
                "severity": f.severity,
                "message": "Missing public docstring." if f.rule_id == "C006" else f.message,
            }
            for f in findings
        ]
        return json.dumps(evidence), findings

    @tool(SKELETON, response_format="content_and_artifact")
    def skeleton() -> tuple[str, str]:
        """Draft a pytest skeleton for the fixed sample. No tests are executed."""
        draft = generate_test_skeleton(source)
        status = draft.splitlines()[0] if draft.startswith("#") else "Test skeleton drafted."
        return status, draft

    @after_model
    def guard(state: AgentState, runtime: Runtime) -> None:
        # Check the entire turn before LangChain can schedule parallel or repeated calls.
        reply = state["messages"][-1]
        if not isinstance(reply, AIMessage) or reply.invalid_tool_calls:
            raise ReviewError("Invalid model response.")
        outputs = [m for m in state["messages"] if isinstance(m, ToolMessage)]
        if any(m.status != "success" for m in outputs):
            raise ReviewError("Review tool failed.")
        if not reply.tool_calls:
            if not outputs or not reply.text.strip():
                raise ReviewError("A draft requires completed checks and a summary.")
            return
        call = reply.tool_calls[0]
        if len(reply.tool_calls) != 1 or call["args"] or call["name"] not in allowed:
            raise ReviewError("Only one permitted, argument-free tool call is allowed per turn.")
        if not outputs and call["name"] == CHECK:
            return
        if (
            len(outputs) == 1
            and call["name"] == SKELETON
            and not any(f.severity == "high" for f in outputs[0].artifact)
        ):
            return
        raise ReviewError("Unexpected tool order, repeated call or blocked test generation.")

    agent = create_agent(
        model,
        tools=[checks, skeleton] if SKELETON in allowed else [checks],
        system_prompt=PROMPT,
        middleware=[guard],
    )
    with tracing_context(enabled=False):
        result = agent.invoke(
            {"messages": [{"role": "user", "content": "Review the supplied sample."}]},
            config={"recursion_limit": 12},
        )
    messages = result["messages"]
    outputs = [m for m in messages if isinstance(m, ToolMessage)]
    summary = messages[-1].text.strip()
    findings = outputs[0].artifact
    cited = set(re.findall(r"\bC\d+\b", summary.upper()))
    if (findings and not cited) or cited.difference(f.rule_id for f in findings):
        raise ReviewError("Draft must cite a finding when present and only use observed rule IDs.")
    return ReviewDraft(
        summary=summary,
        findings=findings,
        tools_used=[m.name for m in outputs],
        test_skeleton=outputs[1].artifact if len(outputs) == 2 else None,
    )
