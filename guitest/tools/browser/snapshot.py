"""Renderização e diff de snapshots.

O JS devolve nós crus; aqui viram texto legível pelo agente. O diff existe
porque reenviar a árvore inteira a cada ação estouraria o orçamento de
contexto rapidamente numa sessão de teste longa — só o que mudou importa.
"""

from __future__ import annotations

import difflib
from typing import Any

from .types import SnapshotNode


def render_snapshot(payload: dict[str, Any]) -> str:
    if payload.get("error"):
        return f"(erro ao capturar snapshot: {payload['error']})"

    nodes = [SnapshotNode.from_js(n) for n in payload.get("nodes", [])]
    body = "\n".join(n.render() for n in nodes) if nodes else "(nenhum nó relevante)"

    header = f"url: {payload.get('url', '')}"
    title = payload.get("title")
    if title:
        header += f" | título: {title}"

    footer = ""
    if payload.get("truncated"):
        total = payload.get("total", 0)
        shown = payload.get("offset", 0) + len(nodes)
        footer = (
            f"\n\n(truncado: mostrando {shown} de {total} nós — use "
            f"browser_snapshot(offset={shown}) para continuar)"
        )

    return f"{header}\n\n{body}{footer}"


def diff_snapshots(before: str, after: str, context: int = 1) -> str:
    """Diff linha-a-linha entre dois snapshots renderizados.

    Sem snapshot anterior (primeira observação da página), não há o que
    diferenciar: devolve o snapshot inteiro.
    """
    if not before:
        return after
    if before == after:
        return "(sem mudanças observáveis na página)"

    before_lines = before.splitlines()
    after_lines = after.splitlines()
    matcher = difflib.SequenceMatcher(a=before_lines, b=after_lines, autojunk=False)
    opcodes = matcher.get_opcodes()

    out: list[str] = []
    for idx, (tag, i1, i2, j1, j2) in enumerate(opcodes):
        if tag == "equal":
            span = i2 - i1
            if span <= context * 2:
                out.extend(f"  {line}" for line in before_lines[i1:i2])
                continue
            if idx > 0:
                out.extend(f"  {line}" for line in before_lines[i1 : i1 + context])
            out.append(f"  ... ({span - 2 * context} linha(s) inalterada(s)) ...")
            if idx < len(opcodes) - 1:
                out.extend(f"  {line}" for line in before_lines[i2 - context : i2])
            continue
        if tag in ("delete", "replace"):
            out.extend(f"- {line}" for line in before_lines[i1:i2])
        if tag in ("insert", "replace"):
            out.extend(f"+ {line}" for line in after_lines[j1:j2])

    return "\n".join(out)
