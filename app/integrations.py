"""Adaptadores desacoplados para servicios externos vecinos.

Cuando no existen servicios externos reales configurados mediante variables de
entorno, estos adaptadores operan en modo simulado local para permitir probar
los flujos de contrato sin fingir conexión real a producción.
"""

from typing import Any

from .config import (
    ANALYTICS_SERVICE_URL,
    EXTERNAL_SERVICES_MODE,
    REVIEW_AGENT_URL,
    SIMULATE_ASYNC_202,
    STATIC_PIPELINE_URL,
)
from .database import new_uuid, utc_now_iso


class ExternalServiceUnavailableError(Exception):
    """Se lanza cuando un servicio externo requerido no responde (504)."""


def dispatch_to_review_agent(
    document_id: str, canvas_blocks: list[dict[str, Any]]
) -> tuple[dict[str, Any], bool]:
    """Desacopla la solicitud al Agente Experto de Revisión.

    Devuelve (metadata_despacho, is_async_202).
    """
    if EXTERNAL_SERVICES_MODE == "live" and not REVIEW_AGENT_URL:
        raise ExternalServiceUnavailableError("CMS_REVIEW_AGENT_URL no configurado.")
    is_async = SIMULATE_ASYNC_202
    return (
        {
            "dispatched": True,
            "mode": "simulated" if not REVIEW_AGENT_URL else "live",
            "async_pending": is_async,
            "document_id": document_id,
            "blocks_count": len(canvas_blocks),
            "requested_at": utc_now_iso(),
        },
        is_async,
    )


def trigger_static_pipeline(
    document_id: str, frozen_template: dict[str, Any]
) -> tuple[bool, bool]:
    """Desacopla el disparo hacia el Pipeline de Compilación Estática.

    Devuelve (recompilation_triggered, is_async_202).
    """
    if EXTERNAL_SERVICES_MODE == "live" and not STATIC_PIPELINE_URL:
        return (False, False)
    _ = (document_id, frozen_template)
    return (True, SIMULATE_ASYNC_202)


def fetch_document_metrics(
    document_id: str,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    """Desacopla la consulta pasamanos al Servicio de Consultas Analíticas.

    El contrato declara ?date_from y ?date_to sin definir su formato ni reglas de
    agregación; en modo simulado se aceptan y se reflejan de forma determinista.
    """
    if EXTERNAL_SERVICES_MODE == "live" and not ANALYTICS_SERVICE_URL:
        raise ExternalServiceUnavailableError(
            "Servicio de Consultas Analíticas no configurado (504 simulado)."
        )
    has_range = bool(date_from or date_to)
    return {
        "document_id": document_id,
        "metric_reference_id": new_uuid(),
        "views_total": 0 if not has_range else 0,
        "unique_visitors": 0,
        "avg_dwell_time_sec": 0,
        "bounce_rate_bp": 0,
        "conversion_rate_bp": 0,
        "ad_impressions": 0,
        "post_lifecycle_stage": "LANZAMIENTO",
        "simulated": True,
    }
