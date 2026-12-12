"""Tool registry — MCP-first (foundation component F2).

Every real integration is an MCP server, registered here and contributed back
to the shared library so the next builder reuses it. Check the library before
writing anything new.

The ONE real integration rule (Charter 11) is enforced: more than one entry
under tools.real in agent.yaml raises at startup.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import AgentSpec, ToolCfg, get_settings
from .mocks import MOCK_TOOLS

_BACKEND_DIR = Path(__file__).resolve().parents[2]
# Environment passed to MCP server subprocesses. The SDK's default environment
# is deliberately minimal; forward only what a server needs, never the gateway key.
_MCP_ENV_PREFIXES = ("COMPANIES_HOUSE_",)


def _call_mcp_stdio(tool: ToolCfg, arguments: dict[str, Any]) -> Any:
    """One call to a stdio MCP server whose tool is named like the registry tool."""
    from mcp import Client, StdioServerParameters

    params = StdioServerParameters(
        command=sys.executable if tool.command in (None, "python") else tool.command,
        args=tool.args,
        cwd=str(_BACKEND_DIR),
        env={k: v for k, v in os.environ.items() if k.startswith(_MCP_ENV_PREFIXES)},
    )

    async def _run() -> Any:
        async with Client(params, read_timeout_seconds=60) as client:
            result = await client.call_tool(tool.name, arguments)
        if result.is_error:
            text = " ".join(getattr(c, "text", "") for c in result.content)
            raise RuntimeError(text or f"{tool.name} returned an error")
        data = result.structured_content
        if data is None:
            data = json.loads("".join(getattr(c, "text", "") for c in result.content) or "null")
        if isinstance(data, dict) and set(data) == {"result"}:
            data = data["result"]
        return data

    return asyncio.run(_run())


@dataclass
class ToolCall:
    name: str
    ok: bool
    result: Any = None
    error: str | None = None


@dataclass
class ToolRegistry:
    spec: AgentSpec
    calls: list[ToolCall] = field(default_factory=list)
    _handlers: dict[str, Callable[..., Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if len(self.spec.tools.real) > 1:
            raise ValueError(
                "Charter rule: exactly ONE real integration per agent. "
                f"agent.yaml declares {len(self.spec.tools.real)}. "
                "Mock the rest — this is what makes a one-week agent possible."
            )
        for tool in self.spec.tools.mocked:
            handler = MOCK_TOOLS.get(tool.name)
            if handler:
                self._handlers[tool.name] = handler
        for tool in self.spec.tools.real:
            self._handlers[tool.name] = self._real_handler(tool)

    def _real_handler(self, tool: ToolCfg) -> Callable[..., Any]:
        name = tool.name

        def handler(**kwargs: Any) -> Any:
            settings = get_settings()
            if settings.agent_mode == "offline":
                sample = MOCK_TOOLS.get(name)
                if sample:
                    return sample(**kwargs)
                return {"_offline": True, "tool": name, "args": kwargs}
            # Live: connect over MCP. Requires the `mcp` extra.
            if tool.transport != "stdio":
                raise NotImplementedError(f"{name}: only stdio MCP servers are wired so far")
            return _call_mcp_stdio(tool, kwargs)

        return handler

    @property
    def names(self) -> list[str]:
        return sorted(self._handlers)

    def call(self, name: str, **kwargs: Any) -> ToolCall:
        handler = self._handlers.get(name)
        if handler is None:
            call = ToolCall(name=name, ok=False, error="tool not allowed for this agent")
            self.calls.append(call)
            return call
        try:
            call = ToolCall(name=name, ok=True, result=handler(**kwargs))
        except Exception as exc:  # noqa: BLE001
            call = ToolCall(name=name, ok=False, error=str(exc))
        self.calls.append(call)
        return call

    @property
    def success_rate(self) -> float:
        if not self.calls:
            return 1.0
        return sum(1 for c in self.calls if c.ok) / len(self.calls)


def get_registry(spec: AgentSpec) -> ToolRegistry:
    return ToolRegistry(spec=spec)
