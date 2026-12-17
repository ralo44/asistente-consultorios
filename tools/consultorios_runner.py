"""Políticas y runner con aprobación humana para las herramientas de consultorios.

Extiende `ToolRunner` sin modificar `agents/`: toda herramienta con permiso
`"escritura"` o `"peligrosa"` exige confirmación explícita de `approval_fn`.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from agents.tools import ToolPolicy, ToolRunner
from contracts.tool_schemas import tool_error

ApprovalFn = Callable[[str, dict[str, Any]], bool]

CONSULTORIO_POLITICAS: dict[str, ToolPolicy] = {
    "buscar_normativa": ToolPolicy("lectura", timeout_s=30),
    "listar_checklists": ToolPolicy("lectura", timeout_s=2),
    "consultar_checklist": ToolPolicy("lectura", timeout_s=2),
    "guardar_checklist": ToolPolicy("escritura", idempotente=True, timeout_s=5),
}


class ApprovalToolRunner(ToolRunner):
    """`ToolRunner` que exige aprobación humana antes de ejecutar escrituras."""

    def __init__(
        self,
        *args: Any,
        approval_fn: ApprovalFn | None = None,
        politicas: dict[str, ToolPolicy] = CONSULTORIO_POLITICAS,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, politicas=politicas, **kwargs)
        self.approval_fn = approval_fn
        self.aprobar = None

    def _record(
        self, name: str, result: dict, intentos: int, aprobada: bool | None = None
    ) -> dict:
        return super()._record(name, result, intentos)

    def _run(self, name: str, arguments: str | dict) -> dict:
        politica = self.politica(name)
        if politica.permiso in ("escritura", "peligrosa") and self.permitida(name):
            try:
                parsed = json.loads(arguments) if isinstance(arguments, str) else arguments
            except json.JSONDecodeError:
                parsed = {}
            aprobado = bool(self.approval_fn and self.approval_fn(name, parsed))
            if not aprobado:
                result = tool_error(
                    "permiso",
                    f"La acción de escritura '{name}' requiere aprobación humana.",
                    sugerencia="Muestra la propuesta al responsable y solicita confirmación.",
                )
                return self._record(name, result, intentos=0)
        return super()._run(name, arguments)
