"""LLM adapters for MythLedger.

Only the native ``openai`` AsyncOpenAI SDK is used. Two interchangeable
implementations are exported:

* :class:`~app.llm.client.LLMClient` - a real OpenAI-compatible client.
* :class:`~app.llm.mock_client.MockLLMClient` - a deterministic offline client
  used for zero-cost demos, tests and evaluations.

The factory :func:`build_llm_client` chooses between them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - imports only for type checkers
    from app.llm.client import LLMClient
    from app.llm.mock_client import MockLLMClient

__all__ = ["LLMClient", "MockLLMClient", "build_llm_client"]


def __getattr__(name: str):
    # Lazily expose classes so importing ``app.llm`` does not require the
    # optional heavyweight SDK stack until it is actually needed.
    if name == "LLMClient":
        from app.llm.client import LLMClient

        return LLMClient
    if name == "MockLLMClient":
        from app.llm.mock_client import MockLLMClient

        return MockLLMClient
    if name == "build_llm_client":
        from app.llm.client import build_llm_client

        return build_llm_client
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
