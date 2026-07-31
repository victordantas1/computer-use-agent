"""Tools de navegação e sincronização.

Nota deliberada: não existe `browser_sleep`. Se o agente puder dormir, ele vai
dormir — e o teste vira loteria. Toda espera passa por uma condição observável.
"""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from .session import BrowserSession


def make_navigation_tools(s: BrowserSession) -> list[BaseTool]:
    @tool
    async def browser_navigate(url: str, intent: str) -> str:
        """Navega para uma URL (absoluta, ou relativa à base_url do alvo).

        Args:
            url: destino, ex.: "/login" ou "https://app.exemplo.com/login".
            intent: o que você espera encontrar lá, ex.: "abrir a tela de login".

        Retorna o snapshot da página de destino.
        """

        async def go(_):
            await s.page.goto(url, wait_until="domcontentloaded")

        result = await s.act("navigate", intent, go, args={"url": url}, observe=False)
        if result.startswith("AÇÃO FALHOU"):
            return result
        s._last_snapshot = ""  # página nova: diff não faz sentido
        return result + "\n\n" + await s.snapshot()

    @tool
    async def browser_back(intent: str) -> str:
        """Volta uma entrada no histórico do navegador."""

        async def go(_):
            await s.page.go_back(wait_until="domcontentloaded")

        return await s.act("back", intent, go)

    @tool
    async def browser_forward(intent: str) -> str:
        """Avança uma entrada no histórico do navegador."""

        async def go(_):
            await s.page.go_forward(wait_until="domcontentloaded")

        return await s.act("forward", intent, go)

    @tool
    async def browser_reload(intent: str) -> str:
        """Recarrega a página atual. Útil para verificar persistência de estado."""

        async def go(_):
            await s.page.reload(wait_until="domcontentloaded")

        return await s.act("reload", intent, go)

    @tool
    async def browser_wait_for(
        intent: str,
        text: str | None = None,
        text_gone: str | None = None,
        ref: str | None = None,
        state: str = "visible",
        timeout_ms: int = 5000,
    ) -> str:
        """Espera por uma condição observável antes de continuar.

        Use exatamente UMA condição:
            text: espera o texto aparecer na página.
            text_gone: espera o texto desaparecer (ex.: um spinner "Carregando").
            ref + state: espera o elemento atingir "visible", "hidden",
                "attached" ou "detached".

        Prefira sempre esta tool a supor que a página já carregou.
        """

        async def go(_):
            if text is not None:
                await s.page.get_by_text(text, exact=False).first.wait_for(
                    state="visible", timeout=timeout_ms
                )
            elif text_gone is not None:
                await s.page.get_by_text(text_gone, exact=False).first.wait_for(
                    state="hidden", timeout=timeout_ms
                )
            elif ref is not None:
                await s.locator(ref).first.wait_for(state=state, timeout=timeout_ms)
            else:
                raise ValueError("informe text, text_gone ou ref")

        return await s.act(
            "wait_for",
            intent,
            go,
            args={"text": text, "text_gone": text_gone, "ref": ref, "state": state},
        )

    @tool
    async def browser_tabs(action: str, index: int = 0) -> str:
        """Gerencia abas abertas.

        Args:
            action: "list", "select" ou "close".
            index: índice da aba (0-based) para "select" e "close".
        """
        pages = [p for p in s.context.pages if not p.is_closed()] if s.context else []
        if action == "list":
            return "\n".join(
                f"[{i}] {p.url} — {await p.title()}" for i, p in enumerate(pages)
            ) or "nenhuma aba aberta"
        if action == "select":
            if index >= len(pages):
                return f"aba {index} não existe (há {len(pages)})"
            s._page = pages[index]
            await s._page.bring_to_front()
            s._last_snapshot = ""
            return f"aba {index} selecionada\n\n" + await s.snapshot()
        if action == "close":
            if index >= len(pages):
                return f"aba {index} não existe"
            await pages[index].close()
            s._page = None
            return f"aba {index} fechada"
        return "ação inválida: use list, select ou close"

    @tool
    async def browser_set_dialog_policy(accept: bool, prompt_text: str = "") -> str:
        """Define como o PRÓXIMO alert/confirm/prompt será tratado.

        Por padrão, diálogos são dispensados automaticamente. Chame esta tool
        ANTES da ação que dispara o diálogo se precisar aceitá-lo.
        """
        s.set_dialog_policy(accept=accept, prompt_text=prompt_text or None, once=True)
        return f"próximo diálogo será {'aceito' if accept else 'dispensado'}"

    return [
        browser_navigate,
        browser_back,
        browser_forward,
        browser_reload,
        browser_wait_for,
        browser_tabs,
        browser_set_dialog_policy,
    ]
