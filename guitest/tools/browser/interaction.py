"""Tools de interação.

Toda ação exige `intent`. Não é burocracia: o intent entra em steps.jsonl e é o
que permite ao Report Agent distinguir "o clique falhou" de "o clique funcionou
mas o efeito esperado não aconteceu" — a diferença entre um bug de teste e um
bug do produto.
"""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from .session import BrowserSession


def make_interaction_tools(s: BrowserSession) -> list[BaseTool]:
    @tool
    async def browser_click(ref: str, intent: str, double: bool = False, button: str = "left") -> str:
        """Clica em um elemento identificado pelo `ref` do último snapshot.

        Args:
            ref: identificador do snapshot, ex.: "ref_12".
            intent: o efeito esperado, ex.: "abrir o modal de novo alerta".
            double: duplo clique.
            button: "left", "right" ou "middle".

        Retorna as mudanças observadas na página após o clique.
        """

        async def go(loc):
            await loc.scroll_into_view_if_needed()
            if double:
                await loc.dblclick(button=button)
            else:
                await loc.click(button=button)

        return await s.act("click", intent, go, ref=ref, args={"double": double, "button": button})

    @tool
    async def browser_type(
        ref: str,
        text: str,
        intent: str,
        clear: bool = True,
        submit: bool = False,
    ) -> str:
        """Digita texto em um campo.

        Args:
            ref: campo alvo do último snapshot.
            text: conteúdo a digitar.
            intent: ex.: "preencher o e-mail com um endereço inválido".
            clear: limpa o valor atual antes de digitar.
            submit: pressiona Enter ao final.
        """

        async def go(loc):
            await loc.scroll_into_view_if_needed()
            if clear:
                await loc.fill("")
                await loc.fill(text)
            else:
                await loc.click()
                await loc.type(text, delay=10)
            if submit:
                await loc.press("Enter")

        return await s.act(
            "type", intent, go, ref=ref, args={"text": text, "clear": clear, "submit": submit}
        )

    @tool
    async def browser_select_option(ref: str, values: list[str], intent: str) -> str:
        """Seleciona uma ou mais opções em um <select>.

        Args:
            values: rótulos visíveis ou valores das opções.
        """

        async def go(loc):
            try:
                await loc.select_option(label=values)
            except Exception:
                await loc.select_option(value=values)

        return await s.act("select_option", intent, go, ref=ref, args={"values": values})

    @tool
    async def browser_check(ref: str, checked: bool, intent: str) -> str:
        """Marca ou desmarca um checkbox / radio / switch."""

        async def go(loc):
            await loc.check() if checked else await loc.uncheck()

        return await s.act("check", intent, go, ref=ref, args={"checked": checked})

    @tool
    async def browser_hover(ref: str, intent: str) -> str:
        """Passa o mouse sobre um elemento. Use para menus e tooltips que só
        aparecem em hover."""

        async def go(loc):
            await loc.scroll_into_view_if_needed()
            await loc.hover()

        return await s.act("hover", intent, go, ref=ref)

    @tool
    async def browser_press_key(key: str, intent: str, ref: str | None = None) -> str:
        """Pressiona uma tecla, opcionalmente com foco em `ref`.

        Args:
            key: ex.: "Enter", "Escape", "Tab", "Control+A", "ArrowDown".
        """

        async def go(loc):
            if loc is not None:
                await loc.press(key)
            else:
                await s.page.keyboard.press(key)

        return await s.act("press_key", intent, go, ref=ref, args={"key": key})

    @tool
    async def browser_drag(from_ref: str, to_ref: str, intent: str) -> str:
        """Arrasta um elemento sobre outro (drag and drop)."""

        async def go(_):
            await s.locator(from_ref).first.drag_to(s.locator(to_ref).first)

        return await s.act("drag", intent, go, args={"from": from_ref, "to": to_ref})

    @tool
    async def browser_upload_file(ref: str, paths: list[str], intent: str) -> str:
        """Envia arquivos para um input de upload.

        Use caminhos de fixtures gerados pelo Test Data Agent em /data.
        """

        async def go(loc):
            await loc.set_input_files(paths)

        return await s.act("upload_file", intent, go, ref=ref, args={"paths": paths})

    @tool
    async def browser_scroll(intent: str, ref: str | None = None, delta_y: int = 600) -> str:
        """Rola a página (ou um contêiner, se `ref` for informado).

        Útil quando o snapshot vem truncado por conteúdo com carregamento
        preguiçoso (lazy loading / scroll infinito).
        """

        async def go(loc):
            if loc is not None:
                await loc.scroll_into_view_if_needed()
            await s.page.mouse.wheel(0, delta_y)

        return await s.act("scroll", intent, go, ref=ref, args={"delta_y": delta_y})

    return [
        browser_click,
        browser_type,
        browser_select_option,
        browser_check,
        browser_hover,
        browser_press_key,
        browser_drag,
        browser_upload_file,
        browser_scroll,
    ]
