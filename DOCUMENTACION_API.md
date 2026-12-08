# Documentación Técnica de la API: `cms-core-api`

**Servicio**: API de Gestión de Contenido y Orquestación Editorial (`cms-core-api`)  
**Versión**: `1.0.0`  
**Base contractual**: `Especificacion_API_CMS_Core_v1.pdf`  

---

## 1. Descripción general y límites del servicio

`cms-core-api` administra el ciclo de vida de **plantillas** (`Template`) y **documentos estructurados por bloques** (`Document`), aplicando reglas de integridad, idempotencia en mutaciones `POST` y congelamiento de plantillas al publicar (`frozen_template`).

### Qué hace y qué no hace (alcance del contrato)
- **Sí hace**: gestiona plantillas, borradores, edición de bloques y metadatos, transiciones de estado (`BORRADOR → EN_REVISION → PUBLICADO → ARCHIVADO`), recepción de dictámenes de revisión y orquestación hacia servicios vecinos.
- **No hace**: no sirve vistas HTML públicas, no ejecuta compilación estática internamente, no renderiza previsualizaciones ni almacena métricas analíticas propias.

### Decisiones técnicas de implementación (propias del proyecto)
- **Framework**: Python + FastAPI + Uvicorn (siguiendo el material del curso).
- **Persistencia**: dual — **Postgres** mediante `DATABASE_URL` en producción o **SQLite** (`cms_core.db`) por defecto en local, con inicialización automática de tablas y 2 plantillas semilla (`DEV_BLOG` y `LANDING_CV`).
- **Protección básica de escrituras**: si `CMS_ADMIN_TOKEN` está configurada en el servidor, las rutas `POST`, `PUT` y `DELETE` exigen la cabecera `X-API-Key` (`401 Unauthorized` si falta o es inválida). Es una protección básica para demostración, no un sistema de autenticación completo.
- **Documentación interactiva automática**: OpenAPI / Swagger UI disponible en `http://localhost:8000/docs` y esquema JSON en `http://localhost:8000/openapi.json`.

---

## 2. Instalación y ejecución local

```powershell
cd cms-core-api
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8000
```

### Verificación rápida
- Salud del servicio: `GET http://localhost:8000/health` → `{"status": "ok"}`
- Pruebas automatizadas (`pytest`):

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

---

## 3. Modelo de datos, estados e invariantes

### Entidad `Template` (Estado: `ACTIVA`)
- `template_id` (UUID, solo lectura generado por el sistema)
- `name` (string único obligatorio)
- `target_type` (string obligatorio, inmutable tras crearse; ejemplos del contrato: `DEV_BLOG`, `LANDING_CV`)
- `is_default` (boolean)
- `allow_published_edit` (boolean, inmutable tras crearse)
- `metadata_contract` (lista no vacía de `{ field_key, expected_type, is_required }`)
- `layout_structure` (objeto JSON)
- `created_at` (timestamp UTC ISO-8601)

**Invariantes de `Template`**:
1. Siempre debe existir al menos una plantilla registrada (si hay 1, `DELETE` devuelve `409`).
2. Exactamente una plantilla mantiene `is_default == true`.

### Entidad `Document`
**Flujo de estados**: `BORRADOR → EN_REVISION → PUBLICADO → ARCHIVADO` (con retorno permitido `EN_REVISION → BORRADOR` al editar).

**Invariantes de `Document`**:
1. Un documento `PUBLICADO` nunca regresa a `BORRADOR` ni `EN_REVISION`.
2. En estado `ARCHIVADO` ningún atributo es editable (estado terminal).
3. Ningún documento `PUBLICADO` o `ARCHIVADO` puede eliminarse físicamente (`DELETE` devuelve `409`).
4. Al publicar (`PUBLICADO`), se copia `layout_structure`, `metadata_contract` y `allow_published_edit` en `frozen_template`.
5. En `PUBLICADO`, solo se permite editar (`PUT`) si `frozen_template.allow_published_edit == true`.
6. En `EN_REVISION`, editar regresa el estado a `BORRADOR`; publicar exige el 100 % de los campos con `is_required == true` en `metadata_contract`.

---

## 4. Especificación de Endpoints (14 endpoints)

### 4.1 Plantillas (`/api/v1/templates`)

#### 1. Crear plantilla — `POST /api/v1/templates`
- **Cabeceras**: `Idempotency-Key` (recomendado/soportado, 24 h).
- **Body**:
  ```json
  {
    "name": "Bitacora Tecnica Base",
    "target_type": "DEV_BLOG",
    "is_default": true,
    "allow_published_edit": false,
    "metadata_contract": [
      { "field_key": "reading_time", "expected_type": "INT", "is_required": true }
    ],
    "layout_structure": { "regions": ["header", "main_canvas", "footer"] }
  }
  ```
- **Respuestas**:
  - `201 Created`: `{ template_id, name, target_type, is_default, allow_published_edit, created_at }`
  - `409 Conflict`: si `name` ya existe.
  - `422 Unprocessable Entity`: si `metadata_contract` está vacío.

#### 2. Listar plantillas — `GET /api/v1/templates`
- **Query params**: `?target_type=...`, `?cursor=...` (cursor opaco `base64url`), `?limit=20` (`1..100`).
- **Respuestas**:
  - `200 OK`: `{ "items": [...], "next_cursor": "..." | null }`
  - `422 Unprocessable Entity`: si `cursor` es inválido.

#### 3. Actualizar plantilla — `PUT /api/v1/templates/{template_id}`
- **Body**: `{ name, is_default, metadata_contract[], layout_structure{}, target_type?, allow_published_edit? }`
- **Respuestas**:
  - `200 OK`: `{ template_id, name, is_default, metadata_contract[], layout_structure{} }`
  - `404 Not Found`: si `template_id` no existe.
  - `409 Conflict`: si se intenta cambiar `target_type` o `allow_published_edit`.
  - `422 Unprocessable Entity`: si `is_default == false` siendo la única plantilla por defecto activa, o `metadata_contract` vacío.

#### 4. Eliminar plantilla con reasignación — `DELETE /api/v1/templates/{template_id}`
- **Query param opcional**: `?fallback_template_id=...`
- **Respuestas**:
  - `200 OK`: `{ deleted_template_id, reassigned_drafts_count, active_fallback_template_id }`
  - `404 Not Found`: si `template_id` no existe.
  - `409 Conflict`: si es la última plantilla en el sistema.
  - `422 Unprocessable Entity`: si `fallback_template_id` no existe.

---

### 4.2 Documentos (`/api/v1/documents`)

#### 5. Crear documento en borrador — `POST /api/v1/documents`
- **Cabeceras**: `Idempotency-Key`.
- **Body**:
  ```json
  {
    "title": "Arquitectura de Sistemas",
    "slug": "arquitectura-de-sistemas",
    "content_type": "DEV_BLOG",
    "template_id": "0192a3b4-0000-7000-8000-000000000001",
    "metadata_values": { "reading_time": 8 },
    "canvas_blocks": [
      {
        "block_type": "HEADING",
        "order_index": 1,
        "content_payload": { "text": "Introducción" }
      }
    ]
  }
  ```
- **Respuestas**:
  - `201 Created`: `{ document_id, status: "BORRADOR", slug, template_id, updated_at }`
  - `409 Conflict`: si `slug` ya está registrado.
  - `422 Unprocessable Entity`: si `template_id` no existe, `target_type != content_type`, `title` < 5 caracteres o `canvas_blocks` vacío.

#### 6. Obtener documento individual — `GET /api/v1/documents/{document_id}`
- **Respuestas**:
  - `200 OK`: `{ document_id, title, slug, content_type, status, template_id, frozen_template?, metadata_values?, canvas_blocks[], latest_review?, updated_at, published_at? }`
  - `404 Not Found`: si `document_id` no existe.

#### 7. Editar lienzo y metadatos — `PUT /api/v1/documents/{document_id}`
- **Body**: `{ title, slug, template_id?, metadata_values?, canvas_blocks[] }`
- **Respuestas**:
  - `200 OK` / `202 Accepted` (si está en `PUBLICADO` editable y `CMS_SIMULATE_ASYNC_202=true`): `{ document_id, status, updated_at, recompilation_triggered }`
  - `404 Not Found`: si no existe.
  - `409 Conflict`: si está `ARCHIVADO`, si está `PUBLICADO` con `allow_published_edit == false`, o si el nuevo `slug` ya existe.
  - `422 Unprocessable Entity`: si está `PUBLICADO` e incumple `frozen_template.metadata_contract`.

#### 8. Previsualización en tiempo real — `WS /api/v1/documents/{document_id}/live-preview`
- **Comportamiento**: WebSocket que valida `404`/`409` antes de aceptar la conexión y responde un payload simulado por mensaje recibido.

#### 9. Solicitar auditoría — `POST /api/v1/documents/{document_id}/submit-review`
- **Cabeceras**: `Idempotency-Key`.
- **Respuestas**:
  - `200 OK` / `202 Accepted`: `{ document_id, status: "EN_REVISION", latest_review? }`
  - `404 Not Found`: si no existe.
  - `409 Conflict`: si `status != BORRADOR`.
  - `422 Unprocessable Entity`: si `canvas_blocks` carece de contenido textual.
  - `504 Gateway Timeout`: si `CMS_EXTERNAL_MODE=live` sin URL configurada.

#### 10. Recibir dictamen del agente experto (Callback) — `POST /api/v1/documents/{document_id}/review-report`
- **Cabeceras**: `Idempotency-Key`.
- **Body**: `{ report_id, findings[], audited_at }`
- **Respuestas**:
  - `200 OK`: `{ document_id, status: "EN_REVISION", report_id, updated_at }`
  - `404 Not Found`: si no existe.
  - `409 Conflict`: si `status != EN_REVISION`.

#### 11. Publicar documento — `POST /api/v1/documents/{document_id}/publish`
- **Cabeceras**: `Idempotency-Key`.
- **Body**: `{ "override_review_warnings": false }`
- **Respuestas**:
  - `200 OK` / `202 Accepted`: `{ document_id, status: "PUBLICADO", frozen_template{}, published_at }`
  - `404 Not Found`: si no existe.
  - `409 Conflict`: si `status` no es `BORRADOR` ni `EN_REVISION`.
  - `422 Unprocessable Entity`: si `metadata_values` no satisface el 100 % de campos con `is_required == true`.

#### 12. Archivar publicación — `POST /api/v1/documents/{document_id}/archive`
- **Cabeceras**: `Idempotency-Key`.
- **Respuestas**:
  - `200 OK`: `{ document_id, status: "ARCHIVADO", updated_at }`
  - `404 Not Found`: si no existe.
  - `409 Conflict`: si `status != PUBLICADO`.

#### 13. Eliminar borrador — `DELETE /api/v1/documents/{document_id}`
- **Respuestas**:
  - `204 No Content`: eliminado físicamente.
  - `404 Not Found`: si no existe.
  - `409 Conflict`: si `status` es `PUBLICADO` o `ARCHIVADO`.

#### 14. Consultar métricas analíticas — `GET /api/v1/documents/{document_id}/metrics`
- **Query params opcionales**: `?date_from`, `?date_to`.
- **Respuestas**:
  - `200 OK`: `{ document_id, metric_reference_id, views_total, unique_visitors, avg_dwell_time_sec, bounce_rate_bp, conversion_rate_bp, ad_impressions, post_lifecycle_stage, simulated }`
  - `404 Not Found`: si no existe.
  - `409 Conflict`: si `status` es `BORRADOR` o `EN_REVISION`.
  - `422 Unprocessable Entity`: si `date_from > date_to`.
  - `504 Gateway Timeout`: si `CMS_EXTERNAL_MODE=live` sin URL configurada.

### 4.3 Extensión pública para el blog (fuera de los 14 endpoints del PDF)

#### 15. Listar documentos publicados — `GET /api/v1/public/documents`
- **Propósito**: permitir que el blog público (`karenlizhelloworld.vercel.app`) consulte entradas ya publicadas sin listar borradores ni exigir `X-API-Key`. Se documenta explícitamente como extensión adicional fuera del contrato original.
- **Query params opcionales**: `?content_type=DEV_BLOG`, `?limit=20` (`1..100`).
- **Respuestas**:
  - `200 OK`: `{ "items": [{ document_id, title, slug, content_type, metadata_values, canvas_blocks, published_at, updated_at }] }` (solo registros con `status == "PUBLICADO"`).

---

## 5. Formato de errores

FastAPI devuelve errores estructurados en JSON con el campo `detail`:
- **`404` / `409` / `504`**: `{"detail": "Descripción legible del error"}`
- **`422`** (validación de esquema Pydantic): `{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}` o `{"detail": "..."}` en reglas de negocio.

---

## 6. Decisiones provisionales y limitaciones documentadas

1. **Campos truncados en `Especificacion_API_CMS_Core_v1.pdf`**:
   - No se cerraron los enums de `target_type`, `content_type`, `block_type` ni `expected_type` (se aceptan cadenas no vacías y se usan los ejemplos visibles en el PDF como semillas).
   - `title` valida mínimo 5 caracteres sin imponer límite superior arbitrario.
   - `slug` usa la expresión provisional `^[a-z0-9]+(?:-[a-z0-9]+)*$`.
   - `block_id` en `canvas_blocks` es opcional al crear/editar y se genera automáticamente en el servidor cuando se omite.
   - `content_payload` y `style_config` aceptan objetos JSON abiertos.
   - `?date_from` y `?date_to` en métricas no tienen formato ni reglas de agregación definidas en el PDF; se valida únicamente `date_from <= date_to`.
2. **Integraciones externas simuladas (`app/integrations.py`)**:
   - El Agente Experto de Revisión, el Pipeline de Compilación Estática, el Servidor de Previsualización WebSocket y el Servicio Analítico operan mediante adaptadores desacoplados en modo simulado local (`CMS_EXTERNAL_MODE=simulated`), con soporte opcional para simular respuestas `202` mediante `CMS_SIMULATE_ASYNC_202=true`.
3. **Ausencia de listado global de documentos**:
   - No existe `GET /api/v1/documents` porque no forma parte de la especificación original.
