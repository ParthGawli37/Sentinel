"""Provider-neutral model client, role routing, fallback and usage metering (ADR-002, ADR-005)."""

from sentinel.llm.client import LLMClient, OpenAICompatClient
from sentinel.llm.fake import FakeLLM
from sentinel.llm.providers import PROVIDERS, ModelRoute, ProviderConfig, get_provider, resolve_key
from sentinel.llm.router import RouteHealth, Router
from sentinel.llm.types import Completion, Message, ToolCall, ToolSchema, Usage

__all__ = [
    "PROVIDERS",
    "Completion",
    "FakeLLM",
    "LLMClient",
    "Message",
    "ModelRoute",
    "OpenAICompatClient",
    "ProviderConfig",
    "RouteHealth",
    "Router",
    "ToolCall",
    "ToolSchema",
    "Usage",
    "get_provider",
    "resolve_key",
]
