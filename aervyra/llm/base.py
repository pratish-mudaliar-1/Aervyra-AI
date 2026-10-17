"""
aervyra/llm/base.py
-------------------
Provider-agnostic interface and data models for the optional read-only LLM explainer.

Master Prompt Requirements (Sections 2, 5.11, 9, 12, 15):
1. LLM is an interface around the brain, NEVER in the control path.
2. Provider-agnostic abstraction: complete(messages, tools) -> LLMResponse.
3. LLM output must NEVER reach PlantInterface (strictly read-only).
4. System runs identically when LLM is disabled, unreachable, or rate-limited.
5. All outputs labelled "[Generated Explanation]".
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional


class Role(str, Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


@dataclass(frozen=True)
class ToolDefinition:
    """Specification of a read-only callable tool presented to the LLM."""
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    """A tool invocation requested by the model."""
    tool_name: str
    arguments: dict[str, Any]
    call_id: str = ""


@dataclass(frozen=True)
class Message:
    """A single conversation turn."""
    role: Role
    content: str
    tool_calls: Optional[list[ToolCall]] = None
    tool_call_id: Optional[str] = None


@dataclass(frozen=True)
class LLMResponse:
    """Model completion result."""
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw_response: Optional[dict[str, Any]] = None
    is_error: bool = False
    error_message: str = ""


class LLMProvider(ABC):
    """
    Abstract base class for LLM providers.
    All implementations must be fault-tolerant and never raise unhandled exceptions
    into the control loop.
    """

    @abstractmethod
    def complete(
        self,
        messages: list[Message],
        tools: Optional[list[ToolDefinition]] = None,
    ) -> LLMResponse:
        """Execute a completion request."""
        ...

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Identifier for logging and reporting."""
        ...
