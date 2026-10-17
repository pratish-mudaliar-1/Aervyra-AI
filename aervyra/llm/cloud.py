"""
aervyra/llm/cloud.py
--------------------
Adapter for free-tier cloud LLM APIs (OpenAI-compatible or Gemini).

Master Prompt Requirements (Section 2, 9):
1. Key loaded strictly from environment variable, NEVER in code or git.
2. Exponential backoff on HTTP 429 rate limits.
3. Complete failure tolerance: If unreachable, disabled, or rate-limited,
   controller runs completely unchanged.
"""

from __future__ import annotations

import json
import logging
import os
import time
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


class CloudProvider(LLMProvider):
    """
    Generic OpenAI-compatible or Cloud API provider adapter.
    Reads API key exclusively from environment variable.
    """

    def __init__(
        self,
        api_key_env_var: str = "AERVYRA_LLM_API_KEY",
        endpoint: str = "https://api.openai.com/v1/chat/completions",
        model: str = "gpt-4o-mini",
        max_retries: int = 2,
        base_backoff_s: float = 1.0,
        timeout_s: float = 10.0,
    ) -> None:
        self.api_key_env_var = api_key_env_var
        self.endpoint = endpoint
        self.model = model
        self.max_retries = max_retries
        self.base_backoff_s = base_backoff_s
        self.timeout_s = timeout_s

    @property
    def api_key(self) -> Optional[str]:
        """Fetch API key strictly from environment."""
        return os.environ.get(self.api_key_env_var)

    @property
    def provider_name(self) -> str:
        return f"Cloud ({self.model})"

    def complete(
        self,
        messages: list[Message],
        tools: Optional[list[ToolDefinition]] = None,
    ) -> LLMResponse:
        """
        Execute completion with exponential backoff on HTTP 429 rate limit.
        """
        key = self.api_key
        if not key:
            err = (
                f"Cloud LLM API key not found in environment variable '{self.api_key_env_var}'. "
                "LLM explainer is disabled."
            )
            logger.info(err)
            return LLMResponse(content="", is_error=True, error_message=err)

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {
                    "role": m.role.value,
                    "content": m.content,
                }
                for m in messages
            ],
        }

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
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        }

        last_error = ""
        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(self.endpoint, data=req_data, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    data = json.loads(resp.read().decode("utf-8"))

                choices = data.get("choices", [])
                if not choices:
                    return LLMResponse(content="", is_error=True, error_message="No choices in response")

                msg_data = choices[0].get("message", {})
                content = msg_data.get("content") or ""
                tool_calls: list[ToolCall] = []

                for raw_call in msg_data.get("tool_calls", []):
                    fn = raw_call.get("function", {})
                    fn_args = fn.get("arguments", "{}")
                    if isinstance(fn_args, str):
                        try:
                            fn_args = json.loads(fn_args)
                        except Exception:
                            fn_args = {}
                    tool_calls.append(
                        ToolCall(
                            tool_name=fn.get("name", ""),
                            arguments=fn_args,
                            call_id=raw_call.get("id", ""),
                        )
                    )

                return LLMResponse(
                    content=content,
                    tool_calls=tool_calls,
                    raw_response=data,
                    is_error=False,
                )

            except urllib.error.HTTPError as exc:
                if exc.code == 429:  # Rate limited
                    backoff = self.base_backoff_s * (2 ** attempt)
                    last_error = f"Rate limited (429). Attempt {attempt + 1}/{self.max_retries + 1}. Backoff {backoff}s."
                    logger.warning(last_error)
                    if attempt < self.max_retries:
                        time.sleep(backoff)
                        continue
                else:
                    last_error = f"HTTP error {exc.code}: {exc.reason}"
                    break

            except urllib.error.URLError as exc:
                last_error = f"Network connection error: {exc.reason}"
                break

            except Exception as exc:
                last_error = f"Unexpected cloud provider error: {exc}"
                break

        return LLMResponse(content="", is_error=True, error_message=last_error)
