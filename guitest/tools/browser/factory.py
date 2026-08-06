"""Fábrica das browser tools.

A sessão é injetada por closure — nunca por variável global mutável — em
`s`, que pode ser uma `BrowserSession` concreta (uso standalone, uma sessão
por chamada de `make_browser_tools`) ou o proxy de `context.py` (uso com
agente singleton: as tools são construídas uma única vez e `s` resolve a
sessão da request atual em tempo de chamada, via `session_scope()`). Em
ambos os casos as tools continuam sendo objetos LangChain comuns que os
subagents do DeepAgents consomem sem adaptação.
"""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from .assertions import make_assertion_tools
from .context import current_session_proxy
from .interaction import make_interaction_tools
from .navigation import make_navigation_tools
from .observation import make_observation_tools
from .session import BrowserSession, SessionConfig


def make_session_tools(s: BrowserSession | None = None) -> list[BaseTool]:
    s = s if s is not None else current_session_proxy

    @tool
    async def test_case_begin(case_id: str, storage_state: str = "") -> str:
        """Inicia um caso de teste em um contexto de browser limpo e isolado.

        Args:
            case_id: identificador do plano, ex.: "case_003".
            storage_state: nome de um estado salvo (cookies/localStorage) a
                restaurar — use para pular o login em casos que não o testam.
        """
        await s.new_test_context(case_id, storage_state or None)
        return f"caso {case_id} iniciado em contexto limpo"

    @tool
    async def save_storage_state(name: str) -> str:
        """Salva cookies e localStorage do contexto atual sob um nome.

        Faça isso uma vez após o login e restaure nos demais casos.
        """
        return f"estado salvo em {await s.save_storage_state(name)}"

    @tool
    async def trace_start() -> str:
        """Inicia o trace do Playwright (screenshots + snapshots por ação).
        Ative ao investigar um bug que você pretende reportar."""
        await s.start_trace()
        return "trace iniciado"

    @tool
    async def trace_stop() -> str:
        """Encerra o trace e devolve o caminho do .zip, anexável ao bug report."""
        return f"trace salvo em {await s.stop_trace()}"

    return [test_case_begin, save_storage_state, trace_start, trace_stop]


def make_browser_tools(
    session: BrowserSession | None = None,
    *,
    include_assertions: bool = True,
    include_session_control: bool = True,
) -> list[BaseTool]:
    """Monta a lista de tools a passar em `subagents=[{... "tools": [...]}]`.

    O Test Executor recebe tudo. Um subagent de exploração livre pode receber
    `include_assertions=False` e `include_session_control=False`, ficando apenas
    com navegação, interação e observação.

    Args:
        session: se informada, as tools ficam ligadas a essa BrowserSession
            específica (uso standalone/scripts). Se omitida (o padrão para um
            agente singleton), as tools resolvem a sessão ativa via
            `context.current_session_proxy` — trocada por request através de
            `context.session_scope()`. Ver docs/request-isolation-spec.md.
    """
    s = session if session is not None else current_session_proxy
    tools: list[BaseTool] = []
    tools += make_observation_tools(s)
    tools += make_navigation_tools(s)
    tools += make_interaction_tools(s)
    if include_assertions:
        tools += make_assertion_tools(s)
    if include_session_control:
        tools += make_session_tools(s)
    return tools


async def build_session(
    run_dir, base_url: str | None = None, headless: bool = True, **kwargs
) -> BrowserSession:
    from pathlib import Path

    session = BrowserSession(
        SessionConfig(run_dir=Path(run_dir), base_url=base_url, headless=headless, **kwargs)
    )
    await session.start()
    return session
