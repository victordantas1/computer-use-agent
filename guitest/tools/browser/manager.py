"""Ciclo de vida do `Browser` compartilhado pela aplicação.

Um `Browser` do Playwright é caro de subir e suporta múltiplos
`BrowserContext`s isolados (cookies/localStorage/rede separados) sem custo
extra — por isso ele é o único singleton real desta camada. Cada request usa
`new_session()` para obter uma `BrowserSession` própria, que abre seu(s)
`BrowserContext`(s) via `new_test_context()` normalmente; o `Browser` em si
nunca é fechado por uma request, só no shutdown da aplicação.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from playwright.async_api import Browser, Playwright, async_playwright

from .session import BrowserSession, SessionConfig


class BrowserManager:
    def __init__(self) -> None:
        self._pw: Playwright | None = None
        self._browser: Browser | None = None

    async def start(self, *, headless: bool = True) -> None:
        self._pw = await async_playwright().start()
        self._browser = await self._pw.chromium.launch(headless=headless)

    async def close(self) -> None:
        if self._browser:
            await self._browser.close()
        if self._pw:
            await self._pw.stop()

    def new_session(
        self, run_dir: str | Path, base_url: str | None = None, **kwargs: Any
    ) -> BrowserSession:
        """Cria uma BrowserSession nova para uma request, contra o Browser
        compartilhado. Não abre BrowserContext ainda — isso acontece no
        primeiro `new_test_context()` (tipicamente via a tool
        `test_case_begin`), como já acontecia antes desta classe existir."""
        assert self._browser, "chame start() antes de new_session()"
        cfg = SessionConfig(run_dir=Path(run_dir), base_url=base_url, **kwargs)
        return BrowserSession(cfg, browser=self._browser)
