"""Pruebas de contrato e invariantes para cms-core-api."""

import importlib
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_cms.db"
    os.environ["CMS_DB_PATH"] = str(db_file)
    os.environ["CMS_SIMULATE_ASYNC_202"] = "false"
    os.environ["CMS_ADMIN_TOKEN"] = ""

    import app.config as config
    import app.database as database
    import app.integrations as integrations
    import app.main as main

    database._DB_INITIALIZED = False
    importlib.reload(config)
    importlib.reload(database)
    importlib.reload(integrations)
    importlib.reload(main)

    with TestClient(main.app) as test_client:
        yield test_client


def test_list_seeded_templates(client: TestClient):
    res = client.get("/api/v1/templates")
    assert res.status_code == 200
    data = res.json()
    assert len(data["items"]) == 2
    assert any(t["target_type"] == "DEV_BLOG" and t["is_default"] for t in data["items"])


def test_templates_opaque_cursor_pagination(client: TestClient):
    page1 = client.get("/api/v1/templates?limit=1")
    assert page1.status_code == 200
    d1 = page1.json()
    assert len(d1["items"]) == 1
    assert d1["next_cursor"] is not None
    assert not d1["next_cursor"].isdigit()

    page2 = client.get(f"/api/v1/templates?limit=1&cursor={d1['next_cursor']}")
    assert page2.status_code == 200
    d2 = page2.json()
    assert len(d2["items"]) == 1
    assert d2["items"][0]["template_id"] != d1["items"][0]["template_id"]
    assert d2["next_cursor"] is None

    bad = client.get("/api/v1/templates?cursor=invalido")
    assert bad.status_code == 422


def test_template_crud_and_invariants(client: TestClient):
    # Crear plantilla nueva
    res = client.post(
        "/api/v1/templates",
        headers={"Idempotency-Key": "tpl-key-1"},
        json={
            "name": "Plantilla Prueba",
            "target_type": "DEV_BLOG",
            "is_default": False,
            "allow_published_edit": True,
            "metadata_contract": [{"field_key": "author", "expected_type": "STRING", "is_required": True}],
            "layout_structure": {"regions": ["header", "main_canvas"]},
        },
    )
    assert res.status_code == 201
    tpl_id = res.json()["template_id"]

    # Idempotencia repite 201 con mismo template_id
    res_dup = client.post(
        "/api/v1/templates",
        headers={"Idempotency-Key": "tpl-key-1"},
        json={
            "name": "Plantilla Prueba",
            "target_type": "DEV_BLOG",
            "is_default": False,
            "allow_published_edit": True,
            "metadata_contract": [{"field_key": "author", "expected_type": "STRING", "is_required": True}],
            "layout_structure": {"regions": ["header", "main_canvas"]},
        },
    )
    assert res_dup.status_code == 201
    assert res_dup.json()["template_id"] == tpl_id

    # Intento de cambiar target_type devuelve 409
    res_409 = client.put(
        f"/api/v1/templates/{tpl_id}",
        json={
            "name": "Plantilla Prueba",
            "is_default": False,
            "target_type": "LANDING_CV",
            "metadata_contract": [{"field_key": "author", "expected_type": "STRING", "is_required": True}],
            "layout_structure": {"regions": ["header"]},
        },
    )
    assert res_409.status_code == 409

    # Eliminar plantilla creada
    res_del = client.delete(f"/api/v1/templates/{tpl_id}")
    assert res_del.status_code == 200


def test_document_lifecycle_publish_archive_and_guards(client: TestClient):
    tpl_blog = "0192a3b4-0000-7000-8000-000000000001"  # allow_published_edit = False, reading_time required

    # Crear borrador
    res = client.post(
        "/api/v1/documents",
        headers={"Idempotency-Key": "doc-key-1"},
        json={
            "title": "Arquitectura de Sistemas",
            "slug": "arquitectura-de-sistemas",
            "content_type": "DEV_BLOG",
            "template_id": tpl_blog,
            "canvas_blocks": [
                {"block_type": "HEADING", "order_index": 1, "content_payload": {"text": "Intro"}}
            ],
        },
    )
    assert res.status_code == 201
    doc_id = res.json()["document_id"]
    assert res.json()["status"] == "BORRADOR"

    # Slug duplicado -> 409
    res_slug = client.post(
        "/api/v1/documents",
        headers={"Idempotency-Key": "doc-key-2"},
        json={
            "title": "Otro Documento Valido",
            "slug": "arquitectura-de-sistemas",
            "content_type": "DEV_BLOG",
            "template_id": tpl_blog,
            "canvas_blocks": [
                {"block_type": "HEADING", "order_index": 1, "content_payload": {"text": "Hola"}}
            ],
        },
    )
    assert res_slug.status_code == 409

    # Publicar sin metadata obligatoria -> 422
    res_pub_422 = client.post(
        f"/api/v1/documents/{doc_id}/publish",
        headers={"Idempotency-Key": "pub-key-1"},
        json={"override_review_warnings": False},
    )
    assert res_pub_422.status_code == 422

    # Enviar a revisión y luego editar lo regresa a BORRADOR
    res_rev = client.post(f"/api/v1/documents/{doc_id}/submit-review", headers={"Idempotency-Key": "rev-1"})
    assert res_rev.status_code == 200
    assert res_rev.json()["status"] == "EN_REVISION"

    res_put = client.put(
        f"/api/v1/documents/{doc_id}",
        json={
            "title": "Arquitectura de Sistemas v2",
            "slug": "arquitectura-de-sistemas",
            "metadata_values": {"reading_time": 8},
            "canvas_blocks": [
                {"block_type": "HEADING", "order_index": 1, "content_payload": {"text": "Intro v2"}}
            ],
        },
    )
    assert res_put.status_code == 200
    assert res_put.json()["status"] == "BORRADOR"

    # Publicar ahora sí funciona -> 200 PUBLICADO
    res_pub = client.post(
        f"/api/v1/documents/{doc_id}/publish",
        headers={"Idempotency-Key": "pub-key-2"},
        json={"override_review_warnings": False},
    )
    assert res_pub.status_code == 200
    assert res_pub.json()["status"] == "PUBLICADO"
    assert res_pub.json()["frozen_template"]["allow_published_edit"] is False

    # Intentar editar documento PUBLICADO con allow_published_edit=False -> 409
    res_edit_pub = client.put(
        f"/api/v1/documents/{doc_id}",
        json={
            "title": "Intento de edicion",
            "slug": "arquitectura-de-sistemas",
            "metadata_values": {"reading_time": 8},
            "canvas_blocks": [
                {"block_type": "HEADING", "order_index": 1, "content_payload": {"text": "Edit"}}
            ],
        },
    )
    assert res_edit_pub.status_code == 409

    # Intentar eliminar borrador ya PUBLICADO -> 409
    assert client.delete(f"/api/v1/documents/{doc_id}").status_code == 409

    # Métricas simuladas en documento PUBLICADO -> 200
    res_metrics = client.get(f"/api/v1/documents/{doc_id}/metrics")
    assert res_metrics.status_code == 200
    assert res_metrics.json()["simulated"] is True

    # Archivar -> 200 ARCHIVADO
    res_arch = client.post(
        f"/api/v1/documents/{doc_id}/archive",
        headers={"Idempotency-Key": "arch-1"},
    )
    assert res_arch.status_code == 200
    assert res_arch.json()["status"] == "ARCHIVADO"


def test_delete_draft_document(client: TestClient):
    res = client.post(
        "/api/v1/documents",
        headers={"Idempotency-Key": "doc-del-1"},
        json={
            "title": "Borrador Descartable",
            "slug": "borrador-descartable",
            "content_type": "LANDING_CV",
            "template_id": "0192a3b4-0000-7000-8000-000000000002",
            "canvas_blocks": [
                {"block_type": "HEADING", "order_index": 1, "content_payload": {"text": "CV"}}
            ],
        },
    )
    assert res.status_code == 201
    doc_id = res.json()["document_id"]

    assert client.delete(f"/api/v1/documents/{doc_id}").status_code == 204
    assert client.get(f"/api/v1/documents/{doc_id}").status_code == 404


def test_async_202_and_metrics_date_filters(tmp_path: Path):
    db_file = tmp_path / "test_async.db"
    os.environ["CMS_DB_PATH"] = str(db_file)
    os.environ["CMS_SIMULATE_ASYNC_202"] = "true"

    import app.config as config
    import app.database as database
    import app.integrations as integrations
    import app.main as main

    importlib.reload(config)
    importlib.reload(database)
    importlib.reload(integrations)
    importlib.reload(main)

    try:
        with TestClient(main.app) as async_client:
            # Plantilla CV permite edición tras publicar (allow_published_edit = true)
            res = async_client.post(
                "/api/v1/documents",
                headers={"Idempotency-Key": "async-doc-1"},
                json={
                    "title": "CV Ejecutivo Asincrono",
                    "slug": "cv-ejecutivo-asincrono",
                    "content_type": "LANDING_CV",
                    "template_id": "0192a3b4-0000-7000-8000-000000000002",
                    "metadata_values": {"headline": "Ingeniera de Software"},
                    "canvas_blocks": [
                        {"block_type": "HEADING", "order_index": 1, "content_payload": {"text": "Perfil"}}
                    ],
                },
            )
            assert res.status_code == 201
            doc_id = res.json()["document_id"]

            # submit-review -> 202
            rev = async_client.post(
                f"/api/v1/documents/{doc_id}/submit-review",
                headers={"Idempotency-Key": "async-rev-1"},
            )
            assert rev.status_code == 202
            assert rev.json()["status"] == "EN_REVISION"

            # publish -> 202
            pub = async_client.post(
                f"/api/v1/documents/{doc_id}/publish",
                headers={"Idempotency-Key": "async-pub-1"},
                json={"override_review_warnings": True},
            )
            assert pub.status_code == 202
            assert pub.json()["status"] == "PUBLICADO"

            # PUT sobre PUBLICADO editable -> 202
            put_pub = async_client.put(
                f"/api/v1/documents/{doc_id}",
                json={
                    "title": "CV Ejecutivo Actualizado",
                    "slug": "cv-ejecutivo-asincrono",
                    "metadata_values": {"headline": "Senior Software Engineer"},
                    "canvas_blocks": [
                        {"block_type": "HEADING", "order_index": 1, "content_payload": {"text": "Perfil v2"}}
                    ],
                },
            )
            assert put_pub.status_code == 202
            assert put_pub.json()["recompilation_triggered"] is True

            # Métricas con rango válido -> 200; rango invertido -> 422
            m_ok = async_client.get(
                f"/api/v1/documents/{doc_id}/metrics?date_from=2026-10-01&date_to=2026-10-31"
            )
            assert m_ok.status_code == 200
            m_bad = async_client.get(
                f"/api/v1/documents/{doc_id}/metrics?date_from=2026-10-31&date_to=2026-10-01"
            )
            assert m_bad.status_code == 422
    finally:
        os.environ["CMS_SIMULATE_ASYNC_202"] = "false"


def test_write_protection_with_x_api_key(client: TestClient):
    os.environ["CMS_ADMIN_TOKEN"] = "clave-prueba-123"
    try:
        # Lectura GET sigue disponible
        assert client.get("/api/v1/templates").status_code == 200

        payload = {
            "title": "Documento Protegido",
            "slug": "documento-protegido",
            "content_type": "DEV_BLOG",
            "template_id": "0192a3b4-0000-7000-8000-000000000001",
            "canvas_blocks": [
                {"block_type": "HEADING", "order_index": 1, "content_payload": {"text": "Hola"}}
            ],
        }

        # Sin X-API-Key -> 401
        res_no_key = client.post("/api/v1/documents", headers={"Idempotency-Key": "k1"}, json=payload)
        assert res_no_key.status_code == 401

        # Con X-API-Key incorrecta -> 401
        res_bad_key = client.post(
            "/api/v1/documents",
            headers={"Idempotency-Key": "k2", "X-API-Key": "incorrecta"},
            json=payload,
        )
        assert res_bad_key.status_code == 401

        # Con X-API-Key válida -> 201
        res_ok = client.post(
            "/api/v1/documents",
            headers={"Idempotency-Key": "k3", "X-API-Key": "clave-prueba-123"},
            json=payload,
        )
        assert res_ok.status_code == 201
        doc_id = res_ok.json()["document_id"]

        # DELETE sin clave -> 401; con clave -> 204
        assert client.delete(f"/api/v1/documents/{doc_id}").status_code == 401
        assert (
            client.delete(
                f"/api/v1/documents/{doc_id}",
                headers={"X-API-Key": "clave-prueba-123"},
            ).status_code
            == 204
        )
    finally:
        os.environ["CMS_ADMIN_TOKEN"] = ""


def test_public_documents_endpoint_returns_only_published(client: TestClient):
    res = client.post(
        "/api/v1/documents",
        headers={"Idempotency-Key": "pub-feed-1"},
        json={
            "title": "Articulo para el Blog",
            "slug": "articulo-para-el-blog",
            "content_type": "DEV_BLOG",
            "template_id": "0192a3b4-0000-7000-8000-000000000001",
            "metadata_values": {"reading_time": 4},
            "canvas_blocks": [
                {"block_type": "HEADING", "order_index": 1, "content_payload": {"text": "Hola Blog"}}
            ],
        },
    )
    assert res.status_code == 201
    doc_id = res.json()["document_id"]

    # En BORRADOR no debe aparecer en el feed público
    feed_draft = client.get("/api/v1/public/documents?content_type=DEV_BLOG")
    assert feed_draft.status_code == 200
    assert feed_draft.json()["items"] == []

    # Al publicar sí aparece
    assert (
        client.post(
            f"/api/v1/documents/{doc_id}/publish",
            headers={"Idempotency-Key": "pub-feed-2"},
            json={"override_review_warnings": True},
        ).status_code
        == 200
    )
    feed_pub = client.get("/api/v1/public/documents?content_type=DEV_BLOG")
    assert feed_pub.status_code == 200
    items = feed_pub.json()["items"]
    assert len(items) == 1
    assert items[0]["document_id"] == doc_id

    # Al archivar deja de aparecer en el feed público
    assert (
        client.post(
            f"/api/v1/documents/{doc_id}/archive",
            headers={"Idempotency-Key": "pub-feed-3"},
        ).status_code
        == 200
    )
    feed_arch = client.get("/api/v1/public/documents?content_type=DEV_BLOG")
    assert feed_arch.status_code == 200
    assert feed_arch.json()["items"] == []
