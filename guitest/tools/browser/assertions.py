"""Tools de asserção — os oracles.

É o que separa um agente de teste de um agente de navegação. Todas devolvem um
veredito estruturado e o acumulam em `verdict.json`, que é o insumo do Report
Agent. Nenhuma delas levanta exceção: uma asserção que falha é um resultado, não
um erro de execução.
"""

from __future__ import annotations

import json
import re

from langchain_core.tools import BaseTool, tool
from playwright.async_api import Error as PWError
from playwright.async_api import TimeoutError as PWTimeout

from .session import BrowserSession
from .types import AssertionResult


def make_assertion_tools(s: BrowserSession) -> list[BaseTool]:
    results: list[AssertionResult] = []

    def record(r: AssertionResult) -> str:
        results.append(r)
        path = s.case_dir / "verdict.json"
        payload = {
            "case_id": s.case_id,
            "assertions": [x.to_json() for x in results],
            "verdict": (
                "fail"
                if any(x.verdict == "fail" for x in results)
                else "error"
                if any(x.verdict == "error" for x in results)
                else "pass"
            ),
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return r.render()

    @tool
    async def assert_visible(intent: str, ref: str | None = None, text: str | None = None) -> str:
        """Verifica que um elemento (por `ref`) ou um texto está visível.

        Args:
            intent: o que esta asserção prova, ex.: "confirmação de envio aparece".
        """
        try:
            if ref:
                loc = s.locator(ref).first
            elif text:
                loc = s.page.get_by_text(text, exact=False).first
            else:
                return record(
                    AssertionResult("assert_visible", "error", message="informe ref ou text")
                )
            visible = await loc.is_visible()
            return record(
                AssertionResult(
                    name=f"assert_visible({intent})",
                    verdict="pass" if visible else "fail",
                    expected="visível",
                    actual="visível" if visible else "não visível/inexistente",
                )
            )
        except (PWError, PWTimeout) as exc:
            return record(AssertionResult("assert_visible", "error", message=str(exc)))

    @tool
    async def assert_text(
        expected: str, intent: str, ref: str | None = None, mode: str = "contains"
    ) -> str:
        """Compara o texto de um elemento (ou da página) com o esperado.

        Args:
            mode: "exact", "contains" ou "regex".
            ref: se omitido, compara contra o texto visível da página inteira.
        """
        try:
            actual = (
                await s.locator(ref).first.inner_text()
                if ref
                else await s.page.inner_text("body")
            )
            actual_norm = " ".join(actual.split())
            if mode == "exact":
                ok = actual_norm == expected
            elif mode == "regex":
                ok = re.search(expected, actual_norm) is not None
            else:
                ok = expected in actual_norm
            return record(
                AssertionResult(
                    name=f"assert_text({intent})",
                    verdict="pass" if ok else "fail",
                    expected=f"{mode}: {expected}",
                    actual=actual_norm[:400],
                )
            )
        except (PWError, PWTimeout) as exc:
            return record(AssertionResult("assert_text", "error", message=str(exc)))

    @tool
    async def assert_value(ref: str, expected: str, intent: str) -> str:
        """Verifica o valor atual de um campo de formulário."""
        try:
            actual = await s.locator(ref).first.input_value()
            return record(
                AssertionResult(
                    name=f"assert_value({intent})",
                    verdict="pass" if actual == expected else "fail",
                    expected=expected,
                    actual=actual,
                )
            )
        except (PWError, PWTimeout) as exc:
            return record(AssertionResult("assert_value", "error", message=str(exc)))

    @tool
    async def assert_url(pattern: str, intent: str, mode: str = "contains") -> str:
        """Verifica a URL atual. `mode`: "contains", "exact" ou "regex"."""
        actual = s.page.url
        if mode == "exact":
            ok = actual == pattern
        elif mode == "regex":
            ok = re.search(pattern, actual) is not None
        else:
            ok = pattern in actual
        return record(
            AssertionResult(
                name=f"assert_url({intent})",
                verdict="pass" if ok else "fail",
                expected=f"{mode}: {pattern}",
                actual=actual,
            )
        )

    @tool
    async def assert_element_count(ref_role: str, expected: int, intent: str, name_filter: str = "") -> str:
        """Conta elementos por papel de acessibilidade e compara com o esperado.

        Use para verificar listas: "a tabela deve ter 5 linhas após o filtro".

        Args:
            ref_role: papel ARIA, ex.: "row", "listitem", "link".
            name_filter: filtra pelo nome acessível, se informado.
        """
        try:
            loc = s.page.get_by_role(ref_role, name=name_filter or None)
            actual = await loc.count()
            return record(
                AssertionResult(
                    name=f"assert_element_count({intent})",
                    verdict="pass" if actual == expected else "fail",
                    expected=expected,
                    actual=actual,
                )
            )
        except (PWError, PWTimeout) as exc:
            return record(AssertionResult("assert_element_count", "error", message=str(exc)))

    @tool
    async def assert_no_console_errors(intent: str, ignore_patterns: list[str] | None = None) -> str:
        """Falha se houve erros de console ou exceções JS não tratadas durante o
        caso de teste. Chame ao final de todo caso — é o oracle mais barato e o
        que mais pega regressão silenciosa.
        """
        ignore = ignore_patterns or []
        errs = [
            e
            for e in s._console_errors()
            if not any(p in e.get("text", "") for p in ignore)
        ]
        return record(
            AssertionResult(
                name=f"assert_no_console_errors({intent})",
                verdict="pass" if not errs else "fail",
                expected="0 erros",
                actual=f"{len(errs)} erro(s)",
                message="\n".join(e.get("text", "")[:200] for e in errs[:5]),
                evidence=[str(s.case_dir / "console.log")] if errs else [],
            )
        )

    @tool
    async def assert_no_failed_requests(intent: str, allowlist: list[str] | None = None) -> str:
        """Falha se alguma requisição HTTP retornou >= 400 ou falhou na rede.

        Args:
            allowlist: substrings de URL a ignorar (ex.: endpoints de telemetria).
        """
        allow = allowlist or []
        bad = [r for r in s._failed_requests() if not any(a in r["url"] for a in allow)]
        return record(
            AssertionResult(
                name=f"assert_no_failed_requests({intent})",
                verdict="pass" if not bad else "fail",
                expected="nenhuma requisição com falha",
                actual=f"{len(bad)} requisição(ões)",
                message="\n".join(f"{r['status']} {r['url']}" for r in bad[:5]),
                evidence=[str(s.case_dir / "network.json")] if bad else [],
            )
        )

    @tool
    async def report_finding(
        title: str, severity: str, expected: str, actual: str, steps_summary: str
    ) -> str:
        """Registra um achado que NÃO é coberto por uma asserção formal —
        comportamento estranho, inconsistência de UX, suspeita de bug de estado.

        Args:
            severity: "blocker", "major", "minor" ou "observation".
        """
        r = AssertionResult(
            name=f"finding: {title}",
            verdict="fail" if severity in ("blocker", "major") else "pass",
            expected=expected,
            actual=actual,
            message=f"[{severity}] {steps_summary}",
        )
        record(r)
        path = s.case_dir / "findings.jsonl"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "title": title,
                        "severity": severity,
                        "expected": expected,
                        "actual": actual,
                        "steps": steps_summary,
                        "url": s.page.url,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
        return f"achado registrado em {path}"

    @tool
    async def finalize_case(intent: str) -> str:
        """Encerra o caso de teste: grava console.log, network.json e o
        verdict.json consolidado. Chame SEMPRE ao terminar um caso, mesmo que
        tudo tenha passado.
        """
        paths = s.dump_evidence()
        verdict = (
            "fail"
            if any(x.verdict == "fail" for x in results)
            else "error"
            if any(x.verdict == "error" for x in results)
            else "pass"
        )
        return (
            f"caso {s.case_id} encerrado: {verdict.upper()} "
            f"({len(results)} asserções, {s.step_index} passos)\n"
            f"evidências: {paths['console']}, {paths['network']}"
        )

    return [
        assert_visible,
        assert_text,
        assert_value,
        assert_url,
        assert_element_count,
        assert_no_console_errors,
        assert_no_failed_requests,
        report_finding,
        finalize_case,
    ]
