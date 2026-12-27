"""Run the review agent on a fixed synthetic example. Offline unless --model is set."""

import argparse
import json
import os
from uuid import UUID

from langchain_core.language_models import BaseChatModel
from sqlmodel import Session

from app.models.agent_version import AgentVersion
from app.providers.offline_review import OfflineReviewModel
from app.schemas.code_review import CodeReviewCreate
from app.services.review_agent import CHECK, PROMPT_VERSION, SKELETON, ReviewError, run_review

SAMPLES = {
    "standard": "def remaining_capacity(limit, used):\n    return max(0, limit - used)\n",
    "syntax-error": "def remaining_capacity(limit, used)\n    return limit - used\n",
}


def _version(version_id: UUID | None) -> AgentVersion:
    if version_id is None:
        # In-memory fixture only. This never creates or promotes a catalog entry.
        return AgentVersion(
            agent_id=UUID(int=1),
            version=1,
            prompt_version=PROMPT_VERSION,
            input_schema="{}",
            output_schema="{}",
            status="approved",
            allowed_tools=json.dumps([CHECK, SKELETON]),
        )

    from app.db import engine

    with Session(engine) as session:
        version = session.get(AgentVersion, version_id)
        if version is None:
            raise ReviewError("Agent version not found.")
        return version


def _model(model_name: str | None) -> BaseChatModel:
    if model_name is None:
        return OfflineReviewModel()
    if not model_name.strip() or not os.getenv("ANTHROPIC_API_KEY"):
        raise ReviewError("Live mode requires a model ID and ANTHROPIC_API_KEY.")

    from langchain_anthropic import ChatAnthropic

    return ChatAnthropic(model=model_name, max_tokens=512, timeout=30, max_retries=0)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=SAMPLES, default="standard")
    parser.add_argument(
        "--version-id", type=UUID, help="Read a catalog version instead of the fixture."
    )
    parser.add_argument("--model", help="Opt into paid Anthropic calls with this Claude model ID.")
    args = parser.parse_args()

    try:
        version = _version(args.version_id)
        review = CodeReviewCreate(source_snippet=SAMPLES[args.case])
        draft = run_review(version, review, _model(args.model))
    except ReviewError as exc:
        parser.error(str(exc))
    except Exception as exc:  # noqa: BLE001
        # Provider and database exceptions may contain sensitive request details.
        parser.error(f"Review failed ({type(exc).__name__}). Check model and catalog settings.")

    print("Mode:", "live Anthropic" if args.model else "offline scripted model")
    print("Tools:", " -> ".join(draft.tools_used))
    print("Draft for human review:", draft.summary)
    if draft.test_skeleton:
        print("\nSuggested tests (not executed):\n" + draft.test_skeleton)


if __name__ == "__main__":
    main()
