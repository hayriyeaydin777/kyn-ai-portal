"""Scripted chat model for reproducible local runs of the real LangChain tool loop."""

import json

from langchain.messages import AIMessage, ToolMessage
from langchain_core.language_models import BaseChatModel
from langchain_core.outputs import ChatGeneration, ChatResult

from app.services.review_agent import CHECK, SKELETON


class OfflineReviewModel(BaseChatModel):
    tool_names: tuple[str, ...] = ()

    @property
    def _llm_type(self) -> str:
        return "scripted-review"

    def bind_tools(self, tools, **kwargs):
        return self.model_copy(update={"tool_names": tuple(tool.name for tool in tools)})

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        results = [m for m in messages if isinstance(m, ToolMessage)]
        if not results:
            reply = _call(CHECK)
        else:
            findings = json.loads(results[0].content)
            blocked = any(f["severity"] == "high" for f in findings)
            if len(results) == 1 and SKELETON in self.tool_names and not blocked:
                reply = _call(SKELETON)
            else:
                summary = " ".join(f"{f['rule_id']} {f['message']}" for f in findings)
                reply = AIMessage(content=summary or "No findings from the configured checks.")
        return ChatResult(generations=[ChatGeneration(message=reply)])


def _call(name: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"id": f"call_{name}", "name": name, "args": {}}])
