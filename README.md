# cms-core-api

Implementación académica de la API de Gestión de Contenido y Orquestación Editorial (`cms-core-api`) basada en `API/Especificacion_API_CMS_Core_v1.pdf`.

## Decisiones técnicas vs. contrato de la especificación

- **Definido por el contrato (`Especificacion_API_CMS_Core_v1.pdf`)**:
  - Los 14 endpoints, códigos HTTP (`200`, `201`, `202`, `204`, `404`, `409`, `422`, `504`), uso de `Idempotency-Key`, ciclo de estados (`BORRADOR → EN_REVISION → PUBLICADO → ARCHIVADO`, con retorno `EN_REVISION → BORRADOR`), `frozen_template` y `allow_published_edit`.
- **Decisiones técnicas de implementación (no son requisitos del profesor)**:
  - Lenguaje y framework: **Python + FastAPI + Uvicorn**, siguiendo el material del curso (`API/fastapi_material.pdf`).
  - Persistencia dual: **Postgres** cuando se define `DATABASE_URL` (para producción en Vercel/Neon) y **SQLite** (`cms_core.db`) por defecto para desarrollo local sin servidores externos.
  - Datos semilla iniciales: 2 plantillas base (`DEV_BLOG` y `LANDING_CV`) creadas automáticamente al iniciar si la tabla `templates` está vacía.
  - Protección básica de escrituras: si se configura `CMS_ADMIN_TOKEN` en el servidor, las rutas `POST`, `PUT` y `DELETE` exigen la cabecera `X-API-Key` (`401` si falta o no coincide). **Nota**: es una protección básica para la demostración académica, **no** un sistema completo de autenticación ni gestión de usuarios.

## Datos pendientes / decisiones provisionales

En `Especificacion_API_CMS_Core_v1.pdf` (Paso 4) existen campos truncados o sin enumeración cerrada. Para no inventar restricciones falsas:
1. `target_type`, `content_type`, `block_type` y `expected_type`: se validan como cadenas no vacías (`min_length=1`) en lugar de enums cerrados. En las semillas se usan únicamente valores visibles en el PDF (`DEV_BLOG`, `LANDING_CV`, `INT`).
2. `title`: se aplica `min_length=5` (visible en el PDF); no se impone máximo porque el límite superior está truncado (`5...`).
3. `slug`: se aplica el patrón provisional `^[a-z0-9]+(?:-[a-z0-9]+)*$` completando el fragmento visible `^[a-z0-9]+(?:-[a-z0-...`.
4. `block_id` en `canvas_blocks`: en Paso 3 aparece como `#` (generado por sistema); en `POST` y `PUT` se acepta opcionalmente y se genera en el servidor cuando un bloque nuevo no lo trae.
5. `content_payload` y `style_config`: se aceptan como objetos JSON libres mientras no exista un esquema cerrado por `block_type`.

## Servicios externos e integraciones desacopladas

| Servicio vecino | Estado en esta implementación | Comportamiento |
| --- | --- | --- |
| Agente Experto de Revisión | **Simulado (desacoplado)** | `POST .../submit-review` cambia el estado a `EN_REVISION` mediante `app/integrations.py` sin llamar a un agente externo real (responde `200`, o `202` si `CMS_SIMULATE_ASYNC_202=true`). `POST .../review-report` queda listo para recibir callbacks. |
| Pipeline de Compilación Estática | **Simulado (desacoplado)** | `POST .../publish` y `PUT` sobre `PUBLICADO` editable invocan `trigger_static_pipeline` de forma local (`recompilation_triggered=True`; responde `200`, o `202` si `CMS_SIMULATE_ASYNC_202=true`). |
| Servicio de Consultas Analíticas | **Simulado (desacoplado)** | `GET .../metrics` acepta `?date_from` y `?date_to`, valida `date_from <= date_to` (`422` si se invierte) y devuelve una estructura válida con `"simulated": true` si `CMS_EXTERNAL_MODE=simulated`, o `504` si `CMS_EXTERNAL_MODE=live` sin URL configurada. |
| Servidor de Previsualización | **Stub WebSocket local** | `/api/v1/documents/{document_id}/live-preview` valida reglas `404`/`409` al conectar y devuelve un payload simulado por mensaje. |

## Instalación y ejecución local

```powershell
cd cms-core-api
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8000
```

- Documentación interactiva Swagger UI: `http://localhost:8000/docs`
- Verificación de salud: `GET http://localhost:8000/health`

## Pruebas automatizadas

```powershell
python -m pytest -v
```

## Endpoints incluidos (14 del contrato)

1. `POST /api/v1/templates` (`201`, `409`, `422`, `Idempotency-Key`)
2. `GET /api/v1/templates` (`200`, `?target_type`, `?cursor`, `?limit`)
3. `PUT /api/v1/templates/{template_id}` (`200`, `404`, `409`, `422`)
4. `DELETE /api/v1/templates/{template_id}` (`200`, `404`, `409`, `422`)
5. `POST /api/v1/documents` (`201`, `409`, `422`, `Idempotency-Key`)
6. `GET /api/v1/documents/{document_id}` (`200`, `404`)
7. `PUT /api/v1/documents/{document_id}` (`200`, `404`, `409`, `422`)
8. `WS /api/v1/documents/{document_id}/live-preview`
9. `POST /api/v1/documents/{document_id}/submit-review` (`200`, `404`, `409`, `422`, `Idempotency-Key`)
10. `POST /api/v1/documents/{document_id}/review-report` (`200`, `404`, `409`, `Idempotency-Key`)
11. `POST /api/v1/documents/{document_id}/publish` (`200`, `404`, `409`, `422`, `Idempotency-Key`)
12. `POST /api/v1/documents/{document_id}/archive` (`200`, `404`, `409`, `Idempotency-Key`)
13. `DELETE /api/v1/documents/{document_id}` (`204`, `404`, `409`)
14. `GET /api/v1/documents/{document_id}/metrics` (`200`, `404`, `409`, `504`)

### Extensión adicional para el blog público (fuera de los 14 endpoints del PDF)

- `GET /api/v1/public/documents` (`200`, `?content_type`, `?limit`): ruta de solo lectura agregada como extensión para que el blog (`karenlizhelloworld.vercel.app`) pueda listar automáticamente artículos en estado `PUBLICADO` sin exponer borradores ni requerir clave de administrador.

### Ejemplo rápido con HTTPie / curl

```bash
curl -s http://localhost:8000/api/v1/templates
```

### Limitaciones conocidas

- No incluye `GET /api/v1/documents` porque no existe en la especificación original.
- Las integraciones externas están desacopladas y simuladas localmente cuando no se configuran URLs reales (`CMS_REVIEW_AGENT_URL`, `CMS_STATIC_PIPELINE_URL`, `CMS_ANALYTICS_SERVICE_URL`).
- En `GET /api/v1/documents/{document_id}/metrics`, el PDF declara `?date_from` y `?date_to` pero no define su formato exacto ni sus reglas de agregación; en modo simulado solo se valida consistencia básica (`date_from <= date_to`) sin filtrar métricas reales.
- La protección con `CMS_ADMIN_TOKEN` / `X-API-Key` es una medida básica de demostración para evitar escrituras públicas abiertas; no sustituye un sistema de autenticación completo (OAuth/JWT/roles).
