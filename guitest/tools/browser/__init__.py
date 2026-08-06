"""Browser tools baseadas em Playwright para o agente de testes de GUI.

Dois padrões de uso:

**1. Standalone** — uma sessão por processo/script, sem servidor por trás:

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

**2. Agente singleton com isolamento por request** — um único `Browser`, um
único agente/lista de tools por processo, e um `BrowserContext` isolado por
request (ver docs/request-isolation-spec.md para o desenho completo):

    from guitest.tools.browser import BrowserManager, make_browser_tools, session_scope

    manager = BrowserManager()
    await manager.start(headless=True)

    browser_tools = make_browser_tools()   # sem session: usa o proxy da request atual
    agent = create_deep_agent(subagents=[{..., "tools": browser_tools}])

    # por request:
    async def handle_request(case_id: str, run_dir: str, user_input: str):
        session = manager.new_session(run_dir, base_url="https://app.exemplo.com")
        async with session_scope(session):   # troca a sessão ativa só nesta task
            return await agent.ainvoke({"messages": [...]})
        # ao sair do `async with`, o BrowserContext desta request já foi fechado
"""

from .context import NoActiveBrowserSession, current_session_proxy, session_scope
from .factory import build_session, make_browser_tools
from .manager import BrowserManager
from .session import BrowserSession, SessionConfig
from .types import AssertionResult, SnapshotNode, StaleRefError, StepRecord

__all__ = [
    "AssertionResult",
    "BrowserManager",
    "BrowserSession",
    "NoActiveBrowserSession",
    "SessionConfig",
    "SnapshotNode",
    "StaleRefError",
    "StepRecord",
    "build_session",
    "current_session_proxy",
    "make_browser_tools",
    "session_scope",
]
