"""
aervyra/llm/explainer.py
------------------------
High-level conversational explainer interface.

Master Prompt Requirements (Section 9):
1. Answers operator questions ("why did you pre-cool at 15:40?").
2. Executes read-only diagnostic tools.
3. Every number stated must come from tool output.
4. Output is prominently labeled "[Generated Explanation]".
5. Prompt-injection defense: Cannot execute any commands or mutate controller state.
"""

from __future__ import annotations

import json
from typing import Optional

from aervyra.config import AervyraConfig
from aervyra.llm.base import (
    LLMProvider,
    LLMResponse,
    Message,
    Role,
    ToolCall,
)
from aervyra.llm.tools import ReadOnlyToolRegistry
from aervyra.tariff import TariffConfig


_SYSTEM_PROMPT = """You are Aervyra's read-only decision explainer.
You have access to read-only diagnostic tools.
RULES:
1. You are strictly READ-ONLY. You cannot change setpoints or send commands to equipment.
2. Every numerical value (temperatures, costs, kW, kWh, parameters) MUST originate directly from tool results.
3. If a tool returns no data or an error, state clearly that data is unavailable. Do NOT make up numbers.
4. Always explain that results produced by the synthetic simulator are SIMULATED and Evidence Tier T1.
"""


class LLMExplainer:
    """
    Conversational interface providing human-readable explanations of controller decisions.
    """

    def __init__(
        self,
        config: AervyraConfig,
        tariff: TariffConfig,
        provider: Optional[LLMProvider] = None,
        enabled: bool = True,
    ) -> None:
        self.config = config
        self.tariff = tariff
        self.provider = provider
        self.enabled = enabled
        self.tools = ReadOnlyToolRegistry(config, tariff)

    def explain(self, query: str) -> str:
        """
        Process a user question, call appropriate tools, and return formatted explanation.
        """
        if not self.enabled or self.provider is None:
            return (
                "[Generated Explanation - Disabled]\n"
                "The LLM explainer is currently disabled or no provider is configured. "
                "The deterministic controller continues operating normally without interruption."
            )

        messages = [
            Message(role=Role.SYSTEM, content=_SYSTEM_PROMPT),
            Message(role=Role.USER, content=query),
        ]
        tool_defs = self.tools.get_tool_definitions()

        # Step 1: Initial call to model
        resp = self.provider.complete(messages, tools=tool_defs)
        if resp.is_error:
            return (
                f"[Generated Explanation - Error]\n"
                f"LLM Provider error: {resp.error_message}\n"
                f"The deterministic controller continues operating normally without interruption."
            )

        # Step 2: If model requested tools, execute them
        if resp.tool_calls:
            tool_outputs: list[str] = []
            for call in resp.tool_calls:
                result = self.tools.execute_tool(call)
                tool_outputs.append(f"Tool {call.tool_name} returned: {json.dumps(result)}")

            # Append assistant message with tool calls and tool responses
            messages.append(Message(role=Role.ASSISTANT, content=resp.content, tool_calls=resp.tool_calls))
            messages.append(Message(role=Role.TOOL, content="\n".join(tool_outputs)))

            # Step 3: Final synthesis
            final_resp = self.provider.complete(messages)
            content = final_resp.content if not final_resp.is_error else resp.content
        else:
            content = resp.content

        banner = "[Generated Explanation - Read-Only AI Interface]\n"
        return banner + content.strip()
