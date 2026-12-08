"""Esquemas Pydantic de entrada y salida para cms-core-api.

Nota sobre decisiones provisionales:
- En Especificacion_API_CMS_Core_v1.pdf (Paso 4) algunos enums y reglas
  aparecen truncados (target_type, content_type, block_type, expected_type,
  longitud maxima de title y regex completa de slug).
- Para no inventar restricciones cerradas no verificables, los enums abiertos se
  modelan como cadenas no vacias y se documenta cada regla provisional.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

DocumentStatus = Literal["BORRADOR", "EN_REVISION", "PUBLICADO", "ARCHIVADO"]

# Patrón provisional para slug basado en el fragmento visible del PDF: ^[a-z0-9]+(?:-[a-z0-...
SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"


class MetadataContractItem(BaseModel):
    field_key: str = Field(..., min_length=1)
    expected_type: str = Field(..., min_length=1)
    is_required: bool


class TemplateCreateIn(BaseModel):
    name: str = Field(..., min_length=1)
    target_type: str = Field(..., min_length=1)
    is_default: bool = False
    allow_published_edit: bool = False
    metadata_contract: list[MetadataContractItem]
    layout_structure: dict[str, Any]


class TemplateCreateOut(BaseModel):
    template_id: str
    name: str
    target_type: str
    is_default: bool
    allow_published_edit: bool
    created_at: str


class TemplateItemOut(BaseModel):
    template_id: str
    name: str
    target_type: str
    is_default: bool
    allow_published_edit: bool
    metadata_contract: list[MetadataContractItem]
    layout_structure: dict[str, Any]


class TemplateListOut(BaseModel):
    items: list[TemplateItemOut]
    next_cursor: str | None = None


class TemplateUpdateIn(BaseModel):
    name: str = Field(..., min_length=1)
    is_default: bool
    metadata_contract: list[MetadataContractItem]
    layout_structure: dict[str, Any]
    # Opcionales para detectar intento de mutacion prohibida (409)
    target_type: str | None = None
    allow_published_edit: bool | None = None


class TemplateUpdateOut(BaseModel):
    template_id: str
    name: str
    is_default: bool
    metadata_contract: list[MetadataContractItem]
    layout_structure: dict[str, Any]


class TemplateDeleteOut(BaseModel):
    deleted_template_id: str
    reassigned_drafts_count: int
    active_fallback_template_id: str


class CanvasBlockIn(BaseModel):
    # En Paso 3 block_id es generado por sistema (!#); se permite omitirlo al crear bloques nuevos
    block_id: str | None = None
    block_type: str = Field(..., min_length=1)
    order_index: int = Field(..., ge=1)
    content_payload: dict[str, Any]
    style_config: dict[str, Any] | None = None


class CanvasBlockOut(BaseModel):
    block_id: str
    block_type: str
    order_index: int
    content_payload: dict[str, Any]
    style_config: dict[str, Any] | None = None


class DocumentCreateIn(BaseModel):
    title: str = Field(..., min_length=5)
    slug: str = Field(..., pattern=SLUG_PATTERN)
    content_type: str = Field(..., min_length=1)
    template_id: str = Field(..., min_length=1)
    metadata_values: dict[str, Any] | None = None
    canvas_blocks: list[CanvasBlockIn] = Field(..., min_length=1)


class DocumentCreateOut(BaseModel):
    document_id: str
    status: DocumentStatus
    slug: str
    template_id: str
    updated_at: str


class DocumentGetOut(BaseModel):
    document_id: str
    title: str
    slug: str
    content_type: str
    status: DocumentStatus
    template_id: str
    frozen_template: dict[str, Any] | None = None
    metadata_values: dict[str, Any] | None = None
    canvas_blocks: list[CanvasBlockOut]
    latest_review: dict[str, Any] | None = None
    updated_at: str
    published_at: str | None = None


class DocumentUpdateIn(BaseModel):
    title: str = Field(..., min_length=5)
    slug: str = Field(..., pattern=SLUG_PATTERN)
    template_id: str | None = None
    metadata_values: dict[str, Any] | None = None
    canvas_blocks: list[CanvasBlockIn] = Field(..., min_length=1)


class DocumentUpdateOut(BaseModel):
    document_id: str
    status: DocumentStatus
    updated_at: str
    recompilation_triggered: bool


class SubmitReviewOut(BaseModel):
    document_id: str
    status: DocumentStatus
    latest_review: dict[str, Any] | None = None


class ReviewReportIn(BaseModel):
    report_id: str = Field(..., min_length=1)
    findings: list[dict[str, Any]]
    audited_at: str = Field(..., min_length=1)


class ReviewReportOut(BaseModel):
    document_id: str
    status: DocumentStatus
    report_id: str
    updated_at: str


class PublishIn(BaseModel):
    override_review_warnings: bool = False


class PublishOut(BaseModel):
    document_id: str
    status: DocumentStatus
    frozen_template: dict[str, Any]
    published_at: str


class ArchiveOut(BaseModel):
    document_id: str
    status: DocumentStatus
    updated_at: str


class MetricsOut(BaseModel):
    document_id: str
    metric_reference_id: str
    views_total: int
    unique_visitors: int
    avg_dwell_time_sec: int
    bounce_rate_bp: int
    conversion_rate_bp: int
    ad_impressions: int
    post_lifecycle_stage: str
    simulated: bool = True


class PublicDocumentItemOut(BaseModel):
    document_id: str
    title: str
    slug: str
    content_type: str
    metadata_values: dict[str, Any] | None = None
    canvas_blocks: list[CanvasBlockOut]
    published_at: str | None = None
    updated_at: str


class PublicDocumentListOut(BaseModel):
    items: list[PublicDocumentItemOut]
