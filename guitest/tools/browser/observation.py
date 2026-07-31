"""Tools de observação.

Hierarquia de custo, do mais barato ao mais caro: snapshot < console/network <
screenshot. A docstring de cada uma comunica isso ao agente, porque um agente
que tira screenshot a cada passo estoura o orçamento de contexto na metade do
plano de testes.
"""

from __future__ import annotations

import json

from langchain_core.tools import BaseTool, tool

from .session import BrowserSession


def make_observation_tools(s: BrowserSession) -> list[BaseTool]:
    @tool
    async def browser_snapshot(
        region_ref: str | None = None, offset: int = 0
    ) -> str:
        """Árvore de acessibilidade da página com refs estáveis (ex.: ref_12).

        Esta é sua observação primária: use-a antes de qualquer interação e
        sempre que uma ação retornar "ref stale". Os refs valem apenas para o
        snapshot mais recente.

        Args:
            region_ref: limita o snapshot à subárvore de um elemento — use para
                focar num modal ou numa tabela quando o snapshot vier truncado.
            offset: continua a listagem a partir do nó N (paginação).
        """
        return await s.snapshot(region_ref=region_ref, offset=offset)

    @tool
    async def browser_screenshot(
        name: str, full_page: bool = False, ref: str | None = None
    ) -> str:
        """Captura uma imagem da página. CARO em contexto — use apenas quando a
        verificação for genuinamente visual (layout quebrado, sobreposição,
        renderização de gráfico) ou como evidência de um bug já detectado.
        Para ler conteúdo, use browser_snapshot.

        Args:
            name: nome do arquivo, ex.: "bug-modal-sobreposto".
            ref: captura apenas o elemento, em vez da página inteira.
        """
        path = await s.screenshot(name, full_page=full_page, ref=ref)
        return f"screenshot salvo em {path}"

    @tool
    async def browser_console(level: str = "error", limit: int = 30) -> str:
        """Mensagens de console acumuladas desde o início do caso de teste.

        Args:
            level: "error", "warning", "log" ou "all".
        """
        msgs = s.console if level == "all" else [c for c in s.console if c["type"] == level]
        msgs = msgs[-limit:]
        errs = [f"[pageerror] {e['text']}" for e in s.page_errors[-limit:]]
        lines = [f"[{m['type']}] {m['text']}" for m in msgs] + errs
        return "\n".join(lines) if lines else "(console limpo)"

    @tool
    async def browser_network(only_failures: bool = True, limit: int = 30) -> str:
        """Requisições HTTP observadas na página.

        Args:
            only_failures: apenas status 0 (falha de rede) e >= 400.
        """
        entries = s._failed_requests() if only_failures else s.network
        entries = entries[-limit:]
        if not entries:
            return "(nenhuma requisição correspondente)"
        return "\n".join(
            f"{e['status']:>3} {e['method']:<6} {e['url']}" for e in entries
        )

    @tool
    async def browser_current_page() -> str:
        """URL e título da página ativa. Barato — use para confirmar navegação."""
        return json.dumps({"url": s.page.url, "title": await s.page.title()}, ensure_ascii=False)

    @tool
    async def browser_read_text(ref: str | None = None) -> str:
        """Texto visível da página ou de um elemento. Use quando precisar do
        conteúdo literal (mensagem de erro, valor de célula) e o nome acessível
        do snapshot tiver vindo truncado.
        """
        if ref:
            loc = s.locator(ref).first
            return (await loc.inner_text())[:4000]
        return (await s.page.inner_text("body"))[:4000]

    return [
        browser_snapshot,
        browser_screenshot,
        browser_console,
        browser_network,
        browser_current_page,
        browser_read_text,
    ]
