"""Browser tools baseadas em Playwright para o agente de testes de GUI.

Uso típico dentro do DeepAgents:

    from guitest.tools.browser import build_session, make_browser_tools

    session = await build_session(
        run_dir=f"./runs/{run_id}",
        base_url="https://app.exemplo.com",
        headless=True,
        ignore_console_patterns=("ResizeObserver loop",),
        ignore_status_urls=("/telemetry", "/analytics"),
    )
    browser_tools = make_browser_tools(session)

    agent = create_deep_agent(
        subagents=[{
            "name": "test-executor",
            "description": "Executa um caso de teste por vez no browser.",
            "system_prompt": EXECUTOR_PROMPT,
            "tools": browser_tools,   # explícito: não herda as tools do pai
        }],
        ...
    )
"""

from .factory import build_session, make_browser_tools
from .session import BrowserSession, SessionConfig
from .types import AssertionResult, SnapshotNode, StaleRefError, StepRecord

__all__ = [
    "AssertionResult",
    "BrowserSession",
    "SessionConfig",
    "SnapshotNode",
    "StaleRefError",
    "StepRecord",
    "build_session",
    "make_browser_tools",
]
