"""Aplicación FastAPI principal para cms-core-api (14 endpoints del contrato)."""

import base64
import hmac
import json
import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import CORS_ORIGINS
from .database import get_connection, init_db, new_uuid, utc_now_iso
from .integrations import (
    ExternalServiceUnavailableError,
    dispatch_to_review_agent,
    fetch_document_metrics,
    trigger_static_pipeline,
)
from .schemas import (
    ArchiveOut,
    DocumentCreateIn,
    DocumentCreateOut,
    DocumentGetOut,
    DocumentUpdateIn,
    DocumentUpdateOut,
    MetricsOut,
    PublicDocumentItemOut,
    PublicDocumentListOut,
    PublishIn,
    PublishOut,
    ReviewReportIn,
    ReviewReportOut,
    SubmitReviewOut,
    TemplateCreateIn,
    TemplateCreateOut,
    TemplateDeleteOut,
    TemplateItemOut,
    TemplateListOut,
    TemplateUpdateIn,
    TemplateUpdateOut,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="API de Gestión de Contenido y Orquestación Editorial (cms-core-api)",
    version="1.0.0",
    description=(
        "Implementación académica de cms-core-api basada en "
        "Especificacion_API_CMS_Core_v1.pdf con persistencia SQLite "
        "y adaptadores desacoplados para servicios vecinos."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def require_admin_key(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> None:
    """Protección básica de escrituras para demostración usando CMS_ADMIN_TOKEN."""
    expected = os.getenv("CMS_ADMIN_TOKEN", "").strip()
    if not expected:
        return
    if not x_api_key or not hmac.compare_digest(x_api_key, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Se requiere una clave válida en la cabecera X-API-Key para realizar cambios.",
        )


def _check_idempotency(conn, idem_key: str | None, endpoint: str) -> JSONResponse | None:
    if not idem_key:
        return None
    row = conn.execute(
        "SELECT status_code, response_body FROM idempotency_keys WHERE idem_key = ? AND endpoint = ?",
        (idem_key, endpoint),
    ).fetchone()
    if row:
        return JSONResponse(status_code=row["status_code"], content=json.loads(row["response_body"]))
    return None


def _save_idempotency(conn, idem_key: str | None, endpoint: str, code: int, payload: dict[str, Any]) -> None:
    if not idem_key:
        return
    conn.execute(
        """
        INSERT OR IGNORE INTO idempotency_keys (idem_key, endpoint, status_code, response_body, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (idem_key, endpoint, code, json.dumps(payload), utc_now_iso()),
    )


def _normalize_blocks(blocks: list[Any]) -> list[dict[str, Any]]:
    normalized = []
    for block in blocks:
        item = block.model_dump() if hasattr(block, "model_dump") else dict(block)
        if not item.get("block_id"):
            item["block_id"] = new_uuid()
        normalized.append(item)
    return normalized


def _validate_required_metadata(
    metadata_contract: list[dict[str, Any]],
    metadata_values: dict[str, Any] | None,
) -> list[str]:
    values = metadata_values or {}
    missing = []
    for rule in metadata_contract:
        if rule.get("is_required"):
            key = rule["field_key"]
            val = values.get(key)
            if val is None or (isinstance(val, str) and val.strip() == ""):
                missing.append(key)
    return missing


def _has_textual_content(canvas_blocks: list[dict[str, Any]]) -> bool:
    for block in canvas_blocks:
        payload = block.get("content_payload") or {}
        for val in payload.values():
            if isinstance(val, str) and val.strip():
                return True
    return False


def _encode_cursor(created_at: str, template_id: str) -> str:
    payload = json.dumps({"created_at": created_at, "template_id": template_id}).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii")


def _decode_cursor(cursor: str) -> tuple[str, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        data = json.loads(raw)
        return str(data["created_at"]), str(data["template_id"])
    except Exception as exc:
        raise HTTPException(status_code=422, detail="cursor de paginación inválido.") from exc


def _row_to_template_item(row) -> TemplateItemOut:
    return TemplateItemOut(
        template_id=row["template_id"],
        name=row["name"],
        target_type=row["target_type"],
        is_default=bool(row["is_default"]),
        allow_published_edit=bool(row["allow_published_edit"]),
        metadata_contract=json.loads(row["metadata_contract"]),
        layout_structure=json.loads(row["layout_structure"]),
    )


def _row_to_document_out(row) -> DocumentGetOut:
    return DocumentGetOut(
        document_id=row["document_id"],
        title=row["title"],
        slug=row["slug"],
        content_type=row["content_type"],
        status=row["status"],
        template_id=row["template_id"],
        frozen_template=json.loads(row["frozen_template"]) if row["frozen_template"] else None,
        metadata_values=json.loads(row["metadata_values"]) if row["metadata_values"] else None,
        canvas_blocks=json.loads(row["canvas_blocks"]),
        latest_review=json.loads(row["latest_review"]) if row["latest_review"] else None,
        updated_at=row["updated_at"],
        published_at=row["published_at"],
    )


@app.get("/health", tags=["Sistema"])
def health_check():
    return {"status": "ok"}


# 1. Creación de Plantilla
@app.post("/api/v1/templates", response_model=TemplateCreateOut, status_code=status.HTTP_201_CREATED, tags=["Plantillas"], dependencies=[Depends(require_admin_key)])
def create_template(
    body: TemplateCreateIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    if len(body.metadata_contract) == 0:
        raise HTTPException(
            status_code=422,
            detail="metadata_contract no puede estar vacío.",
        )
    conn = get_connection()
    try:
        cached = _check_idempotency(conn, idempotency_key, "POST:/api/v1/templates")
        if cached:
            return cached

        existing = conn.execute("SELECT 1 FROM templates WHERE name = ?", (body.name,)).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="Ya existe una plantilla con ese name.")

        template_id = new_uuid()
        created_at = utc_now_iso()
        if body.is_default:
            conn.execute("UPDATE templates SET is_default = 0")

        conn.execute(
            """
            INSERT INTO templates (
                template_id, name, target_type, is_default,
                allow_published_edit, metadata_contract, layout_structure, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                template_id,
                body.name,
                body.target_type,
                1 if body.is_default else 0,
                1 if body.allow_published_edit else 0,
                json.dumps([item.model_dump() for item in body.metadata_contract]),
                json.dumps(body.layout_structure),
                created_at,
            ),
        )
        out = {
            "template_id": template_id,
            "name": body.name,
            "target_type": body.target_type,
            "is_default": body.is_default,
            "allow_published_edit": body.allow_published_edit,
            "created_at": created_at,
        }
        _save_idempotency(conn, idempotency_key, "POST:/api/v1/templates", 201, out)
        conn.commit()
        return out
    finally:
        conn.close()


# 2. Consulta y Listado de Plantillas
@app.get("/api/v1/templates", response_model=TemplateListOut, tags=["Plantillas"])
def list_templates(
    target_type: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
):
    conn = get_connection()
    try:
        clauses: list[str] = []
        params: list[Any] = []
        if target_type:
            clauses.append("target_type = ?")
            params.append(target_type)
        if cursor:
            cursor_ts, cursor_id = _decode_cursor(cursor)
            clauses.append("(created_at < ? OR (created_at = ? AND template_id > ?))")
            params.extend([cursor_ts, cursor_ts, cursor_id])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"""
            SELECT * FROM templates
            {where}
            ORDER BY created_at DESC, template_id ASC
            LIMIT ?
            """,
            (*params, limit + 1),
        ).fetchall()

        has_more = len(rows) > limit
        page_rows = rows[:limit]
        items = [_row_to_template_item(r) for r in page_rows]
        next_cursor = (
            _encode_cursor(page_rows[-1]["created_at"], page_rows[-1]["template_id"])
            if has_more and page_rows
            else None
        )
        return TemplateListOut(items=items, next_cursor=next_cursor)
    finally:
        conn.close()


# 3. Actualización de Plantilla
@app.put("/api/v1/templates/{template_id}", response_model=TemplateUpdateOut, tags=["Plantillas"], dependencies=[Depends(require_admin_key)])
def update_template(template_id: str, body: TemplateUpdateIn):
    if len(body.metadata_contract) == 0:
        raise HTTPException(status_code=422, detail="metadata_contract no puede estar vacío.")
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM templates WHERE template_id = ?", (template_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Plantilla no encontrada.")

        if body.target_type is not None and body.target_type != row["target_type"]:
            raise HTTPException(status_code=409, detail="target_type es inmutable tras crearse.")
        if (
            body.allow_published_edit is not None
            and body.allow_published_edit != bool(row["allow_published_edit"])
        ):
            raise HTTPException(status_code=409, detail="allow_published_edit es inmutable tras crearse.")

        if bool(row["is_default"]) and not body.is_default:
            others = conn.execute(
                "SELECT COUNT(*) AS c FROM templates WHERE is_default = 1 AND template_id != ?",
                (template_id,),
            ).fetchone()["c"]
            if others == 0:
                raise HTTPException(
                    status_code=422,
                    detail="Debe existir al menos una plantilla con is_default == true.",
                )

        if body.is_default:
            conn.execute("UPDATE templates SET is_default = 0 WHERE template_id != ?", (template_id,))

        conn.execute(
            """
            UPDATE templates
            SET name = ?, is_default = ?, metadata_contract = ?, layout_structure = ?
            WHERE template_id = ?
            """,
            (
                body.name,
                1 if body.is_default else 0,
                json.dumps([item.model_dump() for item in body.metadata_contract]),
                json.dumps(body.layout_structure),
                template_id,
            ),
        )
        conn.commit()
        return TemplateUpdateOut(
            template_id=template_id,
            name=body.name,
            is_default=body.is_default,
            metadata_contract=body.metadata_contract,
            layout_structure=body.layout_structure,
        )
    finally:
        conn.close()


# 4. Eliminación de Plantilla con Reasignación Híbrida
@app.delete("/api/v1/templates/{template_id}", response_model=TemplateDeleteOut, tags=["Plantillas"], dependencies=[Depends(require_admin_key)])
def delete_template(
    template_id: str,
    fallback_template_id: str | None = Query(default=None),
):
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM templates WHERE template_id = ?", (template_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Plantilla no encontrada.")

        total = conn.execute("SELECT COUNT(*) AS c FROM templates").fetchone()["c"]
        if total <= 1:
            raise HTTPException(
                status_code=409,
                detail="No se puede eliminar la última plantilla del sistema.",
            )

        if fallback_template_id:
            fb = conn.execute(
                "SELECT template_id FROM templates WHERE template_id = ? AND template_id != ?",
                (fallback_template_id, template_id),
            ).fetchone()
            if not fb:
                raise HTTPException(status_code=422, detail="fallback_template_id no existe.")
            active_fallback = fb["template_id"]
        else:
            fb = conn.execute(
                """
                SELECT template_id FROM templates
                WHERE template_id != ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (template_id,),
            ).fetchone()
            active_fallback = fb["template_id"]

        if bool(row["is_default"]) or not fallback_template_id:
            conn.execute("UPDATE templates SET is_default = 1 WHERE template_id = ?", (active_fallback,))

        res = conn.execute(
            """
            UPDATE documents
            SET template_id = ?
            WHERE template_id = ? AND status IN ('BORRADOR', 'EN_REVISION')
            """,
            (active_fallback, template_id),
        )
        reassigned_count = res.rowcount

        # Para documentos PUBLICADO/ARCHIVADO desacoplados con frozen_template que aún referencien template_id
        conn.execute(
            "UPDATE documents SET template_id = ? WHERE template_id = ?",
            (active_fallback, template_id),
        )
        conn.execute("DELETE FROM templates WHERE template_id = ?", (template_id,))
        conn.commit()
        return TemplateDeleteOut(
            deleted_template_id=template_id,
            reassigned_drafts_count=reassigned_count,
            active_fallback_template_id=active_fallback,
        )
    finally:
        conn.close()


# 5. Creación de Documento en Borrador
@app.post("/api/v1/documents", response_model=DocumentCreateOut, status_code=status.HTTP_201_CREATED, tags=["Documentos"], dependencies=[Depends(require_admin_key)])
def create_document(
    body: DocumentCreateIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    conn = get_connection()
    try:
        cached = _check_idempotency(conn, idempotency_key, "POST:/api/v1/documents")
        if cached:
            return cached

        slug_exists = conn.execute("SELECT 1 FROM documents WHERE slug = ?", (body.slug,)).fetchone()
        if slug_exists:
            raise HTTPException(status_code=409, detail="El slug ya está registrado.")

        tpl = conn.execute("SELECT * FROM templates WHERE template_id = ?", (body.template_id,)).fetchone()
        if not tpl:
            raise HTTPException(status_code=422, detail="template_id no existe.")
        if tpl["target_type"] != body.content_type:
            raise HTTPException(
                status_code=422,
                detail="target_type de la plantilla no coincide con content_type del documento.",
            )

        document_id = new_uuid()
        updated_at = utc_now_iso()
        blocks = _normalize_blocks(body.canvas_blocks)

        conn.execute(
            """
            INSERT INTO documents (
                document_id, slug, title, content_type, status, template_id,
                frozen_template, metadata_values, canvas_blocks, latest_review,
                updated_at, published_at
            ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, NULL, ?, NULL)
            """,
            (
                document_id,
                body.slug,
                body.title,
                body.content_type,
                "BORRADOR",
                body.template_id,
                json.dumps(body.metadata_values) if body.metadata_values is not None else None,
                json.dumps(blocks),
                updated_at,
            ),
        )
        out = {
            "document_id": document_id,
            "status": "BORRADOR",
            "slug": body.slug,
            "template_id": body.template_id,
            "updated_at": updated_at,
        }
        _save_idempotency(conn, idempotency_key, "POST:/api/v1/documents", 201, out)
        conn.commit()
        return out
    finally:
        conn.close()


# 6. Obtención de Documento Individual
@app.get("/api/v1/documents/{document_id}", response_model=DocumentGetOut, tags=["Documentos"])
def get_document(document_id: str):
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM documents WHERE document_id = ?", (document_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Documento no encontrado.")
        return _row_to_document_out(row)
    finally:
        conn.close()


# 7. Edición de Lienzo y Metadatos de Documento
@app.put("/api/v1/documents/{document_id}", response_model=DocumentUpdateOut, tags=["Documentos"], dependencies=[Depends(require_admin_key)])
def update_document(document_id: str, body: DocumentUpdateIn, response: Response):
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM documents WHERE document_id = ?", (document_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Documento no encontrado.")

        current_status = row["status"]
        if current_status == "ARCHIVADO":
            raise HTTPException(status_code=409, detail="Un documento ARCHIVADO es inmutable.")

        recompilation_triggered = False
        is_async_202 = False
        next_status = current_status

        if current_status == "PUBLICADO":
            frozen = json.loads(row["frozen_template"]) if row["frozen_template"] else {}
            if not frozen.get("allow_published_edit", False):
                raise HTTPException(
                    status_code=409,
                    detail="La plantilla congelada no permite edición tras publicar.",
                )
            missing = _validate_required_metadata(frozen.get("metadata_contract", []), body.metadata_values)
            if missing:
                raise HTTPException(
                    status_code=422,
                    detail=f"Faltan metadatos obligatorios de frozen_template: {', '.join(missing)}",
                )
            recompilation_triggered, is_async_202 = trigger_static_pipeline(document_id, frozen)

        if body.slug != row["slug"]:
            slug_conflict = conn.execute(
                "SELECT 1 FROM documents WHERE slug = ? AND document_id != ?",
                (body.slug, document_id),
            ).fetchone()
            if slug_conflict:
                raise HTTPException(status_code=409, detail="El slug ya está registrado por otro documento.")

        template_id = body.template_id or row["template_id"]
        if body.template_id and body.template_id != row["template_id"]:
            tpl = conn.execute("SELECT * FROM templates WHERE template_id = ?", (body.template_id,)).fetchone()
            if not tpl:
                raise HTTPException(status_code=422, detail="template_id no existe.")
            if tpl["target_type"] != row["content_type"]:
                raise HTTPException(
                    status_code=422,
                    detail="target_type de la plantilla no coincide con content_type del documento.",
                )

        if current_status == "EN_REVISION":
            next_status = "BORRADOR"

        updated_at = utc_now_iso()
        blocks = _normalize_blocks(body.canvas_blocks)
        conn.execute(
            """
            UPDATE documents
            SET title = ?, slug = ?, template_id = ?, metadata_values = ?,
                canvas_blocks = ?, status = ?, updated_at = ?
            WHERE document_id = ?
            """,
            (
                body.title,
                body.slug,
                template_id,
                json.dumps(body.metadata_values) if body.metadata_values is not None else None,
                json.dumps(blocks),
                next_status,
                updated_at,
                document_id,
            ),
        )
        conn.commit()
        if is_async_202:
            response.status_code = status.HTTP_202_ACCEPTED
        return DocumentUpdateOut(
            document_id=document_id,
            status=next_status,
            updated_at=updated_at,
            recompilation_triggered=recompilation_triggered,
        )
    finally:
        conn.close()


# 8. Canal Único de Edición y Previsualización en Tiempo Real (WebSocket)
@app.websocket("/api/v1/documents/{document_id}/live-preview")
async def live_preview_ws(websocket: WebSocket, document_id: str):
    conn = get_connection()
    try:
        row = conn.execute("SELECT status, frozen_template FROM documents WHERE document_id = ?", (document_id,)).fetchone()
        if not row:
            await websocket.close(code=1008, reason="404: Documento no encontrado")
            return
        if row["status"] == "ARCHIVADO":
            await websocket.close(code=1008, reason="409: Documento ARCHIVADO")
            return
        if row["status"] == "PUBLICADO":
            frozen = json.loads(row["frozen_template"]) if row["frozen_template"] else {}
            if not frozen.get("allow_published_edit", False):
                await websocket.close(code=1008, reason="409: Edición post-publicación bloqueada")
                return
    finally:
        conn.close()

    await websocket.accept()
    try:
        while True:
            data = await websocket.receive_json()
            await websocket.send_json(
                {
                    "session_id": data.get("session_id", new_uuid()),
                    "rendered_preview_payload": {
                        "simulated": True,
                        "document_id": document_id,
                        "blocks_received": len(data.get("delta_canvas_blocks", [])),
                    },
                    "sync_timestamp": utc_now_iso(),
                }
            )
    except WebSocketDisconnect:
        return


# 9. Solicitud de Auditoría al Agente Experto
@app.post("/api/v1/documents/{document_id}/submit-review", response_model=SubmitReviewOut, tags=["Auditoría"], dependencies=[Depends(require_admin_key)])
def submit_review(
    document_id: str,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    conn = get_connection()
    try:
        endpoint_key = f"POST:/api/v1/documents/{document_id}/submit-review"
        cached = _check_idempotency(conn, idempotency_key, endpoint_key)
        if cached:
            return cached

        row = conn.execute("SELECT * FROM documents WHERE document_id = ?", (document_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Documento no encontrado.")
        if row["status"] != "BORRADOR":
            raise HTTPException(status_code=409, detail="Solo documentos en BORRADOR pueden enviarse a revisión.")

        blocks = json.loads(row["canvas_blocks"])
        if not _has_textual_content(blocks):
            raise HTTPException(status_code=422, detail="canvas_blocks carece de contenido textual.")

        try:
            _, is_async_202 = dispatch_to_review_agent(document_id, blocks)
        except ExternalServiceUnavailableError as exc:
            raise HTTPException(status_code=504, detail=str(exc)) from exc

        updated_at = utc_now_iso()
        conn.execute(
            "UPDATE documents SET status = 'EN_REVISION', updated_at = ? WHERE document_id = ?",
            (updated_at, document_id),
        )
        latest_review = json.loads(row["latest_review"]) if row["latest_review"] else None
        out = {
            "document_id": document_id,
            "status": "EN_REVISION",
            "latest_review": latest_review,
        }
        resp_code = status.HTTP_202_ACCEPTED if is_async_202 else status.HTTP_200_OK
        _save_idempotency(conn, idempotency_key, endpoint_key, resp_code, out)
        conn.commit()
        response.status_code = resp_code
        return out
    finally:
        conn.close()


# 10. Recepción de Dictamen del Agente Experto (Callback)
@app.post("/api/v1/documents/{document_id}/review-report", response_model=ReviewReportOut, tags=["Auditoría"], dependencies=[Depends(require_admin_key)])
def receive_review_report(
    document_id: str,
    body: ReviewReportIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    conn = get_connection()
    try:
        endpoint_key = f"POST:/api/v1/documents/{document_id}/review-report"
        cached = _check_idempotency(conn, idempotency_key, endpoint_key)
        if cached:
            return cached

        row = conn.execute("SELECT * FROM documents WHERE document_id = ?", (document_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Documento no encontrado.")
        if row["status"] != "EN_REVISION":
            raise HTTPException(status_code=409, detail="El documento debe estar en EN_REVISION.")

        latest_review = {
            "report_id": body.report_id,
            "findings": body.findings,
            "audited_at": body.audited_at,
        }
        updated_at = utc_now_iso()
        conn.execute(
            "UPDATE documents SET latest_review = ?, updated_at = ? WHERE document_id = ?",
            (json.dumps(latest_review), updated_at, document_id),
        )
        out = {
            "document_id": document_id,
            "status": "EN_REVISION",
            "report_id": body.report_id,
            "updated_at": updated_at,
        }
        _save_idempotency(conn, idempotency_key, endpoint_key, 200, out)
        conn.commit()
        return out
    finally:
        conn.close()


# 11. Publicación de Documento y Disparo a Pipeline Estático
@app.post("/api/v1/documents/{document_id}/publish", response_model=PublishOut, tags=["Documentos"], dependencies=[Depends(require_admin_key)])
def publish_document(
    document_id: str,
    response: Response,
    body: PublishIn | None = None,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    _ = body  # override_review_warnings aceptado según contrato; Invariante 6 permite publicar con o sin observaciones
    conn = get_connection()
    try:
        endpoint_key = f"POST:/api/v1/documents/{document_id}/publish"
        cached = _check_idempotency(conn, idempotency_key, endpoint_key)
        if cached:
            return cached

        row = conn.execute("SELECT * FROM documents WHERE document_id = ?", (document_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Documento no encontrado.")
        if row["status"] not in ("BORRADOR", "EN_REVISION"):
            raise HTTPException(
                status_code=409,
                detail="Solo documentos en BORRADOR o EN_REVISION pueden publicarse.",
            )

        tpl = conn.execute("SELECT * FROM templates WHERE template_id = ?", (row["template_id"],)).fetchone()
        if not tpl:
            raise HTTPException(status_code=422, detail="Plantilla asociada no encontrada.")

        contract = json.loads(tpl["metadata_contract"])
        metadata_values = json.loads(row["metadata_values"]) if row["metadata_values"] else {}
        missing = _validate_required_metadata(contract, metadata_values)
        if missing:
            raise HTTPException(
                status_code=422,
                detail=f"Faltan campos obligatorios del metadata_contract: {', '.join(missing)}",
            )

        frozen_template = {
            "layout_structure": json.loads(tpl["layout_structure"]),
            "metadata_contract": contract,
            "allow_published_edit": bool(tpl["allow_published_edit"]),
        }
        published_at = utc_now_iso()
        _, is_async_202 = trigger_static_pipeline(document_id, frozen_template)

        conn.execute(
            """
            UPDATE documents
            SET status = 'PUBLICADO', frozen_template = ?, published_at = ?, updated_at = ?
            WHERE document_id = ?
            """,
            (json.dumps(frozen_template), published_at, published_at, document_id),
        )
        out = {
            "document_id": document_id,
            "status": "PUBLICADO",
            "frozen_template": frozen_template,
            "published_at": published_at,
        }
        resp_code = status.HTTP_202_ACCEPTED if is_async_202 else status.HTTP_200_OK
        _save_idempotency(conn, idempotency_key, endpoint_key, resp_code, out)
        conn.commit()
        response.status_code = resp_code
        return out
    finally:
        conn.close()


# 12. Archivado Definitivo de Publicación
@app.post("/api/v1/documents/{document_id}/archive", response_model=ArchiveOut, tags=["Documentos"], dependencies=[Depends(require_admin_key)])
def archive_document(
    document_id: str,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    conn = get_connection()
    try:
        endpoint_key = f"POST:/api/v1/documents/{document_id}/archive"
        cached = _check_idempotency(conn, idempotency_key, endpoint_key)
        if cached:
            return cached

        row = conn.execute("SELECT * FROM documents WHERE document_id = ?", (document_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Documento no encontrado.")
        if row["status"] != "PUBLICADO":
            raise HTTPException(status_code=409, detail="Solo documentos en PUBLICADO pueden archivarse.")

        updated_at = utc_now_iso()
        conn.execute(
            "UPDATE documents SET status = 'ARCHIVADO', updated_at = ? WHERE document_id = ?",
            (updated_at, document_id),
        )
        out = {
            "document_id": document_id,
            "status": "ARCHIVADO",
            "updated_at": updated_at,
        }
        _save_idempotency(conn, idempotency_key, endpoint_key, 200, out)
        conn.commit()
        return out
    finally:
        conn.close()


# 13. Eliminación Física de Borrador
@app.delete("/api/v1/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["Documentos"], dependencies=[Depends(require_admin_key)])
def delete_document(document_id: str):
    conn = get_connection()
    try:
        row = conn.execute("SELECT status FROM documents WHERE document_id = ?", (document_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Documento no encontrado.")
        if row["status"] in ("PUBLICADO", "ARCHIVADO"):
            raise HTTPException(
                status_code=409,
                detail="No se pueden eliminar físicamente documentos en PUBLICADO o ARCHIVADO.",
            )
        conn.execute("DELETE FROM documents WHERE document_id = ?", (document_id,))
        conn.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    finally:
        conn.close()


# 14. Pasamanos en Tiempo Real de Métricas Analíticas
@app.get("/api/v1/documents/{document_id}/metrics", response_model=MetricsOut, tags=["Métricas"])
def get_document_metrics(
    document_id: str,
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="date_from no puede ser posterior a date_to.")
    conn = get_connection()
    try:
        row = conn.execute("SELECT status FROM documents WHERE document_id = ?", (document_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Documento no encontrado.")
        if row["status"] in ("BORRADOR", "EN_REVISION"):
            raise HTTPException(
                status_code=409,
                detail="Solo documentos publicados o archivados poseen rastreo analítico.",
            )
        try:
            data = fetch_document_metrics(document_id, date_from=date_from, date_to=date_to)
            return MetricsOut(**data)
        except ExternalServiceUnavailableError as exc:
            raise HTTPException(status_code=504, detail=str(exc)) from exc
    finally:
        conn.close()


# Extensión adicional (fuera de los 14 endpoints del PDF) para consumo del blog público
@app.get(
    "/api/v1/public/documents",
    response_model=PublicDocumentListOut,
    tags=["Público (Extensión Blog)"],
)
def list_public_documents(
    content_type: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
):
    conn = get_connection()
    try:
        params: list[Any] = []
        where = "WHERE status = 'PUBLICADO'"
        if content_type:
            where += " AND content_type = ?"
            params.append(content_type)

        rows = conn.execute(
            f"""
            SELECT * FROM documents
            {where}
            ORDER BY published_at DESC, updated_at DESC
            LIMIT ?
            """,
            (*params, limit),
        ).fetchall()

        items = [
            PublicDocumentItemOut(
                document_id=r["document_id"],
                title=r["title"],
                slug=r["slug"],
                content_type=r["content_type"],
                metadata_values=json.loads(r["metadata_values"]) if r["metadata_values"] else None,
                canvas_blocks=json.loads(r["canvas_blocks"]),
                published_at=r["published_at"],
                updated_at=r["updated_at"],
            )
            for r in rows
        ]
        return PublicDocumentListOut(items=items)
    finally:
        conn.close()
