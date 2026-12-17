from __future__ import annotations

import json
from pathlib import Path

from contracts.consultorios_tools import (
    CONSULTORIO_TOOLS,
    BuscarNormativaArgs,
    ConsultarChecklistArgs,
    GuardarChecklistArgs,
    ItemChecklistInput,
    ListarChecklistsArgs,
)
from core.llm_client import ToolCall
from knowledge.chunking import chunk_file
from knowledge.embeddings import make_embedder
from knowledge.ingest import load_dir
from knowledge.store import COLLECTION, open_store
from tools.consultorios import (
    buscar_normativa,
    consultar_checklist,
    guardar_checklist,
    idempotency_key,
    listar_checklists,
)
from tools.consultorios_runner import ApprovalToolRunner

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "corpus"


def _sample_items() -> list[ItemChecklistInput]:
    return [
        ItemChecklistInput(
            requisito="Contar con recipiente rígido rojo para punzocortantes.",
            norma_citada="NOM-087-SEMARNAT-SSA1-2002 › 6.2.2",
            categoria="rpbi",
        )
    ]


def test_consultorio_tools_export_openai_schemas():
    names = [spec.name for spec in CONSULTORIO_TOOLS]
    assert names == [
        "buscar_normativa",
        "listar_checklists",
        "consultar_checklist",
        "guardar_checklist",
    ]
    for spec in CONSULTORIO_TOOLS:
        schema = spec.to_openai()
        assert schema["type"] == "function"
        assert schema["function"]["name"] == spec.name


def test_guardar_checklist_is_idempotent(tmp_path):
    db = tmp_path / "checklists.json"
    args = GuardarChecklistArgs(
        consultorio="Consultorio Centro",
        titulo="Revisión inicial RPBI",
        items=_sample_items(),
    )
    first = guardar_checklist(args, request_id="req-1", db_path=db)
    second = guardar_checklist(args, request_id="req-1", db_path=db)
    third = guardar_checklist(args, request_id="req-2", db_path=db)

    assert first["id"] == "CHK-1001"
    assert first["duplicado"] is False
    assert second["id"] == "CHK-1001"
    assert second["duplicado"] is True
    assert third["id"] == "CHK-1002"
    assert third["duplicado"] is False


def test_idempotency_key_normalizes_text():
    items = [{"norma_citada": "NOM-087", "requisito": "Bote rojo"}]
    k1 = idempotency_key("r1", "  Consultorio  Centro ", "Revisión RPBI", items)
    k2 = idempotency_key("r1", "consultorio centro", "revision   rpbi", items)
    assert k1 == k2


def test_listar_y_consultar_checklist(tmp_path):
    db = tmp_path / "checklists.json"
    args = GuardarChecklistArgs(
        consultorio="Consultorio Norte",
        titulo="Checklist NOM-005",
        items=_sample_items(),
    )
    guardar_checklist(args, request_id="req-1", db_path=db)

    lista = listar_checklists(ListarChecklistsArgs(consultorio="consultorio norte"), db_path=db)
    assert lista["total"] == 1
    assert lista["checklists"][0]["id"] == "CHK-1001"

    detalle = consultar_checklist(ConsultarChecklistArgs(checklist_id="CHK-1001"), db_path=db)
    assert detalle["titulo"] == "Checklist NOM-005"

    missing = consultar_checklist(ConsultarChecklistArgs(checklist_id="CHK-9999"), db_path=db)
    assert missing["error"]["tipo"] == "negocio"


def test_approval_runner_blocks_write_without_human_approval(tmp_path, monkeypatch):
    monkeypatch.setattr("tools.consultorios.CHECKLISTS_PATH", tmp_path / "checklists.json")
    runner = ApprovalToolRunner(CONSULTORIO_TOOLS, approval_fn=lambda _n, _a: False)
    payload = json.dumps(
        {
            "consultorio": "Consultorio Sur",
            "titulo": "Checklist RPBI",
            "items": [i.model_dump() for i in _sample_items()],
        }
    )
    msg = runner.execute(ToolCall(id="c1", name="guardar_checklist", arguments=payload))
    res = json.loads(msg["content"])
    assert res["error"]["tipo"] == "permiso"
    assert not (tmp_path / "checklists.json").exists()


def test_approval_runner_executes_write_when_approved(tmp_path, monkeypatch):
    monkeypatch.setattr("tools.consultorios.CHECKLISTS_PATH", tmp_path / "checklists.json")
    runner = ApprovalToolRunner(CONSULTORIO_TOOLS, approval_fn=lambda _n, _a: True)
    payload = json.dumps(
        {
            "consultorio": "Consultorio Sur",
            "titulo": "Checklist RPBI",
            "items": [i.model_dump() for i in _sample_items()],
        }
    )
    msg = runner.execute(ToolCall(id="c2", name="guardar_checklist", arguments=payload))
    res = json.loads(msg["content"])
    assert res["id"] == "CHK-1001"
    assert res["duplicado"] is False


def test_buscar_normativa_offline_with_fake_embedder(tmp_path):
    store_dir = tmp_path / "chroma"
    store = open_store(make_embedder("fake"), path=store_dir, name=COLLECTION)
    for doc in load_dir(CORPUS):
        store.index_document(doc, chunk_file([doc]))

    res = buscar_normativa(
        BuscarNormativaArgs(consulta="punzocortantes", norma="NOM-087-SEMARNAT-SSA1-2002", k=3),
        store_path=store_dir,
        embedder_kind="fake",
    )
    assert res["encontrado"] is True
    assert len(res["resultados"]) == 3
    assert all(r["norma"] == "NOM-087-SEMARNAT-SSA1-2002" for r in res["resultados"])
