"""Ciclo de vida da sessão, captura de evidências e primitivas de ação.

Um `BrowserContext` por caso de teste. O `Browser` pode ser próprio desta
sessão (uso standalone, via `start()`) ou compartilhado entre várias sessões
via `BrowserManager` (uso com agente singleton) — ver `manager.py`. As tools
são wrappers finos sobre os métodos desta classe — toda a lógica de
sincronização, resolução de refs e registro de evidências mora aqui.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from playwright.async_api import (
    Browser,
    BrowserContext,
    Dialog,
    Locator,
    Page,
    Playwright,
    Request,
    Response,
    async_playwright,
)
from playwright.async_api import Error as PWError
from playwright.async_api import TimeoutError as PWTimeout

from .js_snapshot import SNAPSHOT_JS
from .snapshot import diff_snapshots, render_snapshot
from .types import StaleRefError, StepRecord

REF_ATTR = "data-gt-ref"


@dataclass
class SessionConfig:
    run_dir: Path
    base_url: str | None = None
    headless: bool = True
    viewport: tuple[int, int] = (1280, 800)
    default_timeout_ms: int = 5_000
    settle_timeout_ms: int = 1_500
    max_snapshot_nodes: int = 400
    ignore_console_patterns: tuple[str, ...] = ()
    ignore_status_urls: tuple[str, ...] = ()
    record_video: bool = False


class BrowserSession:
    def __init__(self, config: SessionConfig, browser: Browser | None = None) -> None:
        self.cfg = config
        self.cfg.run_dir.mkdir(parents=True, exist_ok=True)

        self._pw: Playwright | None = None
        self._browser: Browser | None = browser
        # True quando esta sessão lançou seu próprio Browser (uso standalone,
        # via start()) — só então close() deve derrubá-lo. Quando o Browser
        # vem de um BrowserManager compartilhado, close() mexe só no context.
        self._owns_browser: bool = browser is None
        self.context: BrowserContext | None = None
        self._page: Page | None = None

        self.case_id: str = "unassigned"
        self.step_index: int = 0

        # buffers de evidência, resetados a cada caso de teste
        self.console: list[dict[str, Any]] = []
        self.page_errors: list[dict[str, Any]] = []
        self.network: list[dict[str, Any]] = []
        self.dialogs: list[dict[str, Any]] = []

        self._last_snapshot: str = ""
        self._dialog_policy: dict[str, Any] = {"accept": False, "text": None, "once": False}

    # ------------------------------------------------------------------ setup

    async def start(self) -> None:
        """Só necessário no uso standalone (sem BrowserManager): lança um
        Browser dedicado a esta sessão. Quando o Browser já veio injetado
        (fluxo por-request via BrowserManager.new_session), é no-op."""
        if self._browser is not None:
            return
        self._pw = await async_playwright().start()
        self._browser = await self._pw.chromium.launch(headless=self.cfg.headless)

    async def close(self) -> None:
        if self.context:
            try:
                await self.context.close()
            except PWError:
                pass
        if not self._owns_browser:
            return
        if self._browser:
            try:
                await self._browser.close()
            except PWError:
                pass
        if self._pw:
            await self._pw.stop()

    async def new_test_context(
        self, case_id: str, storage_state: str | None = None
    ) -> None:
        """Isolamento por caso de teste: contexto novo, buffers zerados."""
        assert self._browser, "chame start() antes"
        if self.context:
            await self.context.close()

        self.case_id = case_id
        self.step_index = 0
        self.console.clear()
        self.page_errors.clear()
        self.network.clear()
        self.dialogs.clear()
        self._last_snapshot = ""

        state_path = self._storage_path(storage_state) if storage_state else None
        self.context = await self._browser.new_context(
            viewport={"width": self.cfg.viewport[0], "height": self.cfg.viewport[1]},
            base_url=self.cfg.base_url,
            storage_state=str(state_path) if state_path and state_path.exists() else None,
            record_video_dir=str(self.case_dir / "video") if self.cfg.record_video else None,
        )
        self.context.set_default_timeout(self.cfg.default_timeout_ms)
        self.context.on("page", self._wire_page)

        self._page = await self.context.new_page()
        self._wire_page(self._page)

    @property
    def case_dir(self) -> Path:
        d = self.cfg.run_dir / self.case_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def page(self) -> Page:
        if not self._page or self._page.is_closed():
            pages = [p for p in (self.context.pages if self.context else []) if not p.is_closed()]
            if not pages:
                raise RuntimeError("nenhuma página aberta")
            self._page = pages[-1]
        return self._page

    # --------------------------------------------------------------- listeners

    def _wire_page(self, page: Page) -> None:
        page.on("console", self._on_console)
        page.on("pageerror", self._on_page_error)
        page.on("response", self._on_response)
        page.on("requestfailed", self._on_request_failed)
        page.on("dialog", self._on_dialog)

    def _on_console(self, msg: Any) -> None:
        self.console.append(
            {
                "type": msg.type,
                "text": msg.text,
                "url": (msg.location or {}).get("url", ""),
                "ts": time.time(),
            }
        )

    def _on_page_error(self, err: Any) -> None:
        self.page_errors.append({"text": str(err), "ts": time.time()})

    def _on_response(self, res: Response) -> None:
        self.network.append(
            {
                "url": res.url,
                "status": res.status,
                "method": res.request.method,
                "resource_type": res.request.resource_type,
                "ts": time.time(),
            }
        )

    def _on_request_failed(self, req: Request) -> None:
        self.network.append(
            {
                "url": req.url,
                "status": 0,
                "method": req.method,
                "resource_type": req.resource_type,
                "failure": (req.failure or ""),
                "ts": time.time(),
            }
        )

    def _on_dialog(self, dialog: Dialog) -> None:
        """Diálogos são sempre tratados, senão a página trava e o teste vira
        timeout — um falso negativo caro. A política default é dispensar."""
        policy = dict(self._dialog_policy)
        self.dialogs.append(
            {"type": dialog.type, "message": dialog.message, "accepted": policy["accept"], "ts": time.time()}
        )
        if policy["once"]:
            self._dialog_policy = {"accept": False, "text": None, "once": False}

        async def _handle() -> None:
            try:
                if policy["accept"]:
                    await dialog.accept(policy["text"] or "")
                else:
                    await dialog.dismiss()
            except PWError:
                pass

        import asyncio

        asyncio.ensure_future(_handle())

    def set_dialog_policy(self, accept: bool, prompt_text: str | None, once: bool = True) -> None:
        self._dialog_policy = {"accept": accept, "text": prompt_text, "once": once}

    # ------------------------------------------------------------ sincronização

    async def _settle(self) -> None:
        """Espera curta e tolerante. Nunca `networkidle` — em SPA com polling
        ou websocket ele nunca resolve e vira flakiness sistemática."""
        try:
            await self.page.wait_for_load_state(
                "domcontentloaded", timeout=self.cfg.settle_timeout_ms
            )
        except PWTimeout:
            pass
        try:
            await self.page.wait_for_function(
                "() => document.readyState !== 'loading'",
                timeout=self.cfg.settle_timeout_ms,
            )
        except (PWTimeout, PWError):
            pass

    # -------------------------------------------------------------- snapshot

    async def snapshot_payload(
        self, region_ref: str | None = None, offset: int = 0, max_nodes: int | None = None
    ) -> dict[str, Any]:
        return await self.page.evaluate(
            SNAPSHOT_JS,
            {
                "maxNodes": max_nodes or self.cfg.max_snapshot_nodes,
                "offset": offset,
                "rootRef": region_ref,
            },
        )

    async def snapshot(
        self,
        region_ref: str | None = None,
        offset: int = 0,
        max_nodes: int | None = None,
    ) -> str:
        payload = await self.snapshot_payload(region_ref, offset, max_nodes)
        text = render_snapshot(payload)
        if region_ref is None and offset == 0:
            self._last_snapshot = text
        return text

    async def snapshot_diff(self) -> str:
        """Snapshot pós-ação, devolvido como diff contra o anterior."""
        payload = await self.snapshot_payload()
        text = render_snapshot(payload)
        out = diff_snapshots(self._last_snapshot, text)
        self._last_snapshot = text
        return out

    # ----------------------------------------------------------- resolução ref

    def locator(self, ref: str) -> Locator:
        return self.page.locator(f'[{REF_ATTR}="{ref}"]')

    async def _resolve(self, ref: str) -> tuple[Locator, str]:
        loc = self.locator(ref)
        try:
            if await loc.count() == 0:
                raise StaleRefError(
                    f"{ref} não existe no DOM atual. A página provavelmente mudou — "
                    f"chame browser_snapshot novamente antes de agir."
                )
        except PWError as exc:
            raise StaleRefError(f"{ref} não pôde ser resolvido: {exc}") from exc
        stable = await loc.first.get_attribute("data-testid") or ""
        return loc.first, stable

    # ------------------------------------------------------------------ steps

    def _log_step(self, record: StepRecord) -> None:
        with (self.case_dir / "steps.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record.to_json(), ensure_ascii=False) + "\n")

    async def act(
        self,
        action: str,
        intent: str,
        fn,
        ref: str | None = None,
        args: dict[str, Any] | None = None,
        observe: bool = True,
    ) -> str:
        """Envelope comum de toda ação: resolve o ref, executa, espera assentar,
        registra o passo e devolve o diff da página."""
        self.step_index += 1
        started = time.perf_counter()
        url_before = self.page.url
        console_before = len(self._console_errors())
        failed_before = len(self._failed_requests())
        stable = None
        error: str | None = None

        try:
            if ref is not None:
                loc, _ = await self._resolve(ref)
                stable = await self._stable_selector(ref)
                await fn(loc)
            else:
                await fn(None)
            await self._settle()
            ok = True
        except StaleRefError as exc:
            ok, error = False, str(exc)
        except PWTimeout as exc:
            ok, error = False, f"timeout: {exc}"
        except PWError as exc:
            ok, error = False, f"playwright: {exc}"

        record = StepRecord(
            index=self.step_index,
            case_id=self.case_id,
            action=action,
            intent=intent,
            ref=ref,
            stable_selector=stable,
            args=args or {},
            url_before=url_before,
            url_after=self.page.url,
            ok=ok,
            error=error,
            duration_ms=int((time.perf_counter() - started) * 1000),
            console_errors_delta=len(self._console_errors()) - console_before,
            failed_requests_delta=len(self._failed_requests()) - failed_before,
        )
        self._log_step(record)

        if not ok:
            return f"AÇÃO FALHOU ({action}): {error}"

        header = f"ok: {action}"
        if record.console_errors_delta:
            header += f" | ATENÇÃO: {record.console_errors_delta} novo(s) erro(s) de console"
        if record.failed_requests_delta:
            header += f" | ATENÇÃO: {record.failed_requests_delta} request(s) com falha"
        if url_before != record.url_after:
            header += f" | navegou para {record.url_after}"

        if not observe:
            return header
        return header + "\n\n" + await self.snapshot_diff()

    async def _stable_selector(self, ref: str) -> str | None:
        try:
            return await self.page.evaluate(
                """(ref) => {
                    const el = document.querySelector('[data-gt-ref="' + ref + '"]');
                    return el ? (el.getAttribute('data-testid') || el.id || '') : null;
                }""",
                ref,
            )
        except PWError:
            return None

    # ------------------------------------------------------------- oracles raw

    def _console_errors(self) -> list[dict[str, Any]]:
        out = [c for c in self.console if c["type"] == "error"]
        out += [{"type": "pageerror", **e} for e in self.page_errors]
        return [
            c
            for c in out
            if not any(p in c.get("text", "") for p in self.cfg.ignore_console_patterns)
        ]

    def _failed_requests(self) -> list[dict[str, Any]]:
        return [
            n
            for n in self.network
            if (n["status"] == 0 or n["status"] >= 400)
            and not any(u in n["url"] for u in self.cfg.ignore_status_urls)
        ]

    # ----------------------------------------------------------- estado/artefato

    def _storage_path(self, name: str) -> Path:
        d = self.cfg.run_dir / "_storage"
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{name}.json"

    async def save_storage_state(self, name: str) -> str:
        assert self.context
        path = self._storage_path(name)
        await self.context.storage_state(path=str(path))
        return str(path)

    async def start_trace(self) -> None:
        assert self.context
        await self.context.tracing.start(screenshots=True, snapshots=True, sources=False)

    async def stop_trace(self) -> str:
        assert self.context
        path = self.case_dir / "trace.zip"
        await self.context.tracing.stop(path=str(path))
        return str(path)

    async def screenshot(self, name: str, full_page: bool = False, ref: str | None = None) -> str:
        path = self.case_dir / "screenshots" / f"{name}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        if ref:
            loc, _ = await self._resolve(ref)
            await loc.screenshot(path=str(path))
        else:
            await self.page.screenshot(path=str(path), full_page=full_page)
        return str(path)

    def dump_evidence(self) -> dict[str, str]:
        """Escreve console.log e network.json no diretório do caso."""
        console_path = self.case_dir / "console.log"
        console_path.write_text(
            "\n".join(f"[{c['type']}] {c.get('text','')}" for c in self.console),
            encoding="utf-8",
        )
        network_path = self.case_dir / "network.json"
        network_path.write_text(json.dumps(self.network, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"console": str(console_path), "network": str(network_path)}
