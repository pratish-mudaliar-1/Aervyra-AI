"""
aervyra/llm/ollama.py
---------------------
Local open model provider via Ollama.

Master Prompt Requirements (Section 2, 9):
- Local open model via Ollama (default, no key, no rate limit).
- Tolerates daemon offline, connection refused, or timeouts without crashing.
- Returns formatted LLMResponse.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Any, Optional

from aervyra.llm.base import (
    LLMProvider,
    LLMResponse,
    Message,
    Role,
    ToolCall,
    ToolDefinition,
)

logger = logging.getLogger(__name__)


class OllamaProvider(LLMProvider):
    """
    Adapter for local Ollama instances (e.g., llama3.2, mistral, qwen2.5).
    """

    def __init__(
        self,
        model: str = "llama3.2",
        endpoint: str = "http://localhost:11434/api/chat",
        timeout_s: float = 10.0,
    ) -> None:
        self.model = model
        self.endpoint = endpoint
        self.timeout_s = timeout_s

    @property
    def provider_name(self) -> str:
        return f"Ollama ({self.model})"

    def complete(
        self,
        messages: list[Message],
        tools: Optional[list[ToolDefinition]] = None,
    ) -> LLMResponse:
        """
        Send chat completion request to local Ollama instance.
        """
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {
                    "role": m.role.value,
                    "content": m.content,
                }
                for m in messages
            ],
            "stream": False,
        }

        # Convert tool definitions if supported
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in tools
            ]

        req_data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.endpoint,
            data=req_data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            msg_data = data.get("message", {})
            content = msg_data.get("content", "")
            tool_calls: list[ToolCall] = []

            for raw_call in msg_data.get("tool_calls", []):
                fn = raw_call.get("function", {})
                tool_calls.append(
                    ToolCall(
                        tool_name=fn.get("name", ""),
                        arguments=fn.get("arguments", {}),
                    )
                )

            return LLMResponse(
                content=content,
                tool_calls=tool_calls,
                raw_response=data,
                is_error=False,
            )

        except urllib.error.URLError as exc:
            err = f"Ollama connection failed ({self.endpoint}): {exc.reason}"
            logger.warning(err)
            return LLMResponse(content="", is_error=True, error_message=err)

        except Exception as exc:
            err = f"Ollama request error: {exc}"
            logger.warning(err)
            return LLMResponse(content="", is_error=True, error_message=err)
