"""Valida o isolamento por request do desenho descrito em
docs/request-isolation-spec.md: tools singleton, sessão por request via
contextvars, e o Browser compartilhado nunca é derrubado por uma request
isolada.

Não sobe um Chromium real — o que está sob teste é isolamento de estado
Python (ContextVar/proxy) e a lógica de quem fecha o quê em close(), não o
comportamento do Playwright em si. Sessões "reais" (com BrowserContext de
verdade) são cobertas por smoke test manual, documentado no plano.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

from guitest.tools.browser.context import (
    NoActiveBrowserSession,
    current_session_proxy,
    session_scope,
)
from guitest.tools.browser.session import BrowserSession, SessionConfig

import pytest


class _FakeSession:
    """Sessão mínima só para exercitar o proxy/ContextVar, sem Playwright."""

    def __init__(self, tag: str) -> None:
        self.tag = tag
        self.closed = False

    async def close(self) -> None:
        self.closed = True


async def test_proxy_raises_outside_scope():
    with pytest.raises(NoActiveBrowserSession):
        _ = current_session_proxy.tag


async def test_proxy_resolves_and_forwards_writes_inside_scope():
    session = _FakeSession("only")
    async with session_scope(session):
        assert current_session_proxy.tag == "only"
        current_session_proxy.tag = "mutated"
        assert session.tag == "mutated"
    assert session.closed


async def test_concurrent_requests_never_see_each_others_session():
    """Reproduz em miniatura o que o ToolNode faz com tool calls paralelas:
    duas 'requests' concorrentes, cada uma lendo e escrevendo via o mesmo
    proxy singleton, nunca devem enxergar o valor uma da outra."""
    session_a, session_b = _FakeSession("A"), _FakeSession("B")
    seen: dict[str, str] = {}

    async def run(session: _FakeSession, label: str) -> None:
        async with session_scope(session):
            await asyncio.sleep(0)
            seen[f"{label}_before"] = current_session_proxy.tag
            current_session_proxy.tag = f"{label}-written"
            await asyncio.sleep(0)
            seen[f"{label}_after"] = current_session_proxy.tag

    await asyncio.gather(run(session_a, "A"), run(session_b, "B"))

    assert seen == {
        "A_before": "A",
        "A_after": "A-written",
        "B_before": "B",
        "B_after": "B-written",
    }
    assert session_a.closed and session_b.closed


async def test_close_tears_down_own_browser_when_standalone(tmp_path):
    """BrowserSession(cfg) sem `browser=` (uso standalone, via build_session)
    continua derrubando seu próprio Browser/Playwright em close()."""
    session = BrowserSession(SessionConfig(run_dir=tmp_path))
    session.context = AsyncMock()
    session._browser = AsyncMock()
    session._pw = AsyncMock()

    await session.close()

    session.context.close.assert_awaited_once()
    session._browser.close.assert_awaited_once()
    session._pw.stop.assert_awaited_once()


async def test_close_leaves_shared_browser_running(tmp_path):
    """BrowserSession(cfg, browser=...) (fluxo BrowserManager, por request)
    fecha só o context — nunca o Browser compartilhado."""
    shared_browser = AsyncMock()
    session = BrowserSession(SessionConfig(run_dir=tmp_path), browser=shared_browser)
    session.context = AsyncMock()

    await session.close()

    session.context.close.assert_awaited_once()
    shared_browser.close.assert_not_awaited()
