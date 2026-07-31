"""Tipos compartilhados pelas browser tools.

Regra: toda tool devolve algo serializável e estruturado. O Report Agent e o
Coding Agent consomem `steps.jsonl` / `verdict.json` sem parsear texto livre.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict
from typing import Any, Literal

Verdict = Literal["pass", "fail", "error"]


@dataclass
class SnapshotNode:
    ref: str | None
    depth: int
    role: str
    name: str
    value: str
    state: list[str]
    tag: str
    stable: str
    interactive: bool

    @classmethod
    def from_js(cls, d: dict[str, Any]) -> "SnapshotNode":
        return cls(
            ref=d.get("ref"),
            depth=int(d.get("depth", 0)),
            role=d.get("role", "generic"),
            name=d.get("name", ""),
            value=d.get("value", ""),
            state=list(d.get("state", [])),
            tag=d.get("tag", ""),
            stable=d.get("stable", ""),
            interactive=bool(d.get("interactive", False)),
        )

    def render(self) -> str:
        pad = "  " * self.depth
        if self.role == "text":
            return f'{pad}- text "{self.name}"'
        head = f'{pad}- [{self.ref}] {self.role}'
        if self.name:
            head += f' "{self.name}"'
        if self.value:
            head += f" value={self.value!r}"
        if self.state:
            head += " " + " ".join(f"[{s}]" for s in self.state)
        return head


@dataclass
class StepRecord:
    """Uma linha de steps.jsonl. É o insumo do script de reprodução."""

    index: int
    case_id: str
    action: str
    intent: str
    ref: str | None = None
    stable_selector: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    url_before: str = ""
    url_after: str = ""
    ok: bool = True
    error: str | None = None
    duration_ms: int = 0
    timestamp: float = field(default_factory=time.time)
    console_errors_delta: int = 0
    failed_requests_delta: int = 0

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AssertionResult:
    name: str
    verdict: Verdict
    expected: Any = None
    actual: Any = None
    message: str = ""
    evidence: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    def render(self) -> str:
        mark = {"pass": "PASS", "fail": "FAIL", "error": "ERROR"}[self.verdict]
        out = f"{mark} {self.name}"
        if self.verdict != "pass":
            out += f"\n  esperado: {self.expected!r}\n  obtido:   {self.actual!r}"
            if self.message:
                out += f"\n  detalhe:  {self.message}"
        if self.evidence:
            out += "\n  evidencia: " + ", ".join(self.evidence)
        return out


class StaleRefError(RuntimeError):
    """Ref não existe mais no DOM — o agente precisa tirar novo snapshot."""
