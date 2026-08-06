"""Binding request-scoped da BrowserSession ativa, via contextvars.

Existe para permitir que o agente (e as browser tools) sejam singleton por
processo, enquanto cada request continua com sua própria BrowserSession —
sem recriar tools nem agente a cada request.

Funciona porque tanto o ToolNode do LangGraph (`asyncio.gather` sobre as tool
calls de um turno) quanto `astream_events` (`asyncio.create_task` da
execução real) despacham a execução em `asyncio.Task`s filhas da task que
chamou `agent.ainvoke`/`astream_events` — e toda Task nova copia o
`contextvars.Context` do ponto em que foi criada. Ou seja: um `ContextVar`
setado antes de invocar o agente está disponível, isolado por request, em
toda a árvore de tool calls daquele turno (ver docs/request-isolation-spec.md).
"""

from __future__ import annotations

import contextvars
from contextlib import asynccontextmanager
from typing import AsyncIterator

from .session import BrowserSession

current_session: contextvars.ContextVar[BrowserSession] = contextvars.ContextVar(
    "guitest_current_browser_session"
)


class NoActiveBrowserSession(RuntimeError):
    """Uma tool foi chamada fora de um `session_scope()` ativo."""


def _resolve() -> BrowserSession:
    try:
        return current_session.get()
    except LookupError as exc:
        raise NoActiveBrowserSession(
            "nenhuma BrowserSession ativa nesta task — chame dentro de "
            "session_scope()"
        ) from exc


class _SessionProxy:
    """Repassa leitura E escrita de atributos para a BrowserSession da
    request atual, resolvida em tempo de chamada (nunca em tempo de
    construção das tools).

    Precisa interceptar `__setattr__` também: algumas tools escrevem em `s`
    (ex.: navigation.py faz `s._page = ...` e `s._last_snapshot = ""`). Sem
    isso, essas escritas criariam atributos no proxy singleton — compartilhado
    por todas as requests — em vez de na sessão da request atual.
    """

    def __getattr__(self, name: str):
        return getattr(_resolve(), name)

    def __setattr__(self, name: str, value: object) -> None:
        setattr(_resolve(), name, value)


current_session_proxy = _SessionProxy()


@asynccontextmanager
async def session_scope(session: BrowserSession) -> AsyncIterator[BrowserSession]:
    """Ativa `session` como a BrowserSession corrente para esta task (e para
    toda task filha criada a partir daqui). Ao sair, desfaz o bind e fecha o
    BrowserContext da request — mas não o Browser compartilhado, ver
    `BrowserSession.close()`."""
    token = current_session.set(session)
    try:
        yield session
    finally:
        current_session.reset(token)
        await session.close()
