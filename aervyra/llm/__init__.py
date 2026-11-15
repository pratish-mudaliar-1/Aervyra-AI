"""
aervyra/llm
-----------
Optional read-only LLM agent layer.
NOTE: Deferred for Peltier bench sensing phase (llm_enabled: false in configs/default.yaml).
"""

from aervyra.llm.base import (
    LLMProvider,
    LLMResponse,
    Message,
    Role,
    ToolCall,
    ToolDefinition,
)
from aervyra.llm.cloud import CloudProvider
from aervyra.llm.explainer import LLMExplainer
from aervyra.llm.ollama import OllamaProvider
from aervyra.llm.tools import ReadOnlyToolRegistry

__all__ = [
    "CloudProvider",
    "LLMExplainer",
    "LLMProvider",
    "LLMResponse",
    "Message",
    "OllamaProvider",
    "ReadOnlyToolRegistry",
    "Role",
    "ToolCall",
    "ToolDefinition",
]
