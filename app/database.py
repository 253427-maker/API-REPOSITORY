"""Capa de persistencia dual: Postgres (DATABASE_URL) o SQLite local."""

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

from .config import DATABASE_URL, DB_PATH

_DB_INITIALIZED = False


def utc_now_iso() -> str:
    """Devuelve estampa de tiempo UTC en formato ISO-8601 con sufijo Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_uuid() -> str:
    """Genera un identificador UUID estándar de 36 caracteres."""
    return str(uuid.uuid4())


def _is_postgres() -> bool:
    return DATABASE_URL.startswith("postgres://") or DATABASE_URL.startswith("postgresql://")


class _PgConnectionWrapper:
    """Adapta placeholders '?' de SQLite a '%s' de psycopg para mantener un solo SQL."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
        pg_sql = sql.replace("?", "%s")
        if "INSERT OR IGNORE INTO idempotency_keys" in pg_sql:
            pg_sql = pg_sql.replace("INSERT OR IGNORE INTO idempotency_keys", "INSERT INTO idempotency_keys")
            pg_sql = f"{pg_sql.rstrip()} ON CONFLICT (idem_key, endpoint) DO NOTHING"
        return self._conn.execute(pg_sql, params)

    def executescript(self, script: str) -> None:
        for stmt in script.split(";"):
            cleaned = stmt.strip()
            if cleaned:
                self._conn.execute(cleaned)

    def commit(self) -> None:
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()


def _raw_connection() -> Any:
    if _is_postgres():
        import psycopg
        from psycopg.rows import dict_row

        conn = psycopg.connect(DATABASE_URL, row_factory=dict_row)
        return _PgConnectionWrapper(conn)

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def get_connection() -> Any:
    """Abre una conexión a Postgres o SQLite asegurando que el esquema exista."""
    if not _DB_INITIALIZED:
        init_db()
    return _raw_connection()


def init_db() -> None:
    """Crea las tablas iniciales e inserta plantillas semilla si no existen."""
    global _DB_INITIALIZED
    conn = _raw_connection()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS templates (
                template_id TEXT PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                target_type TEXT NOT NULL,
                is_default INTEGER NOT NULL DEFAULT 0,
                allow_published_edit INTEGER NOT NULL DEFAULT 0,
                metadata_contract TEXT NOT NULL,
                layout_structure TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS documents (
                document_id TEXT PRIMARY KEY,
                slug TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                content_type TEXT NOT NULL,
                status TEXT NOT NULL,
                template_id TEXT NOT NULL,
                frozen_template TEXT,
                metadata_values TEXT,
                canvas_blocks TEXT NOT NULL,
                latest_review TEXT,
                updated_at TEXT NOT NULL,
                published_at TEXT,
                FOREIGN KEY (template_id) REFERENCES templates(template_id)
            );

            CREATE TABLE IF NOT EXISTS idempotency_keys (
                idem_key TEXT NOT NULL,
                endpoint TEXT NOT NULL,
                status_code INTEGER NOT NULL,
                response_body TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (idem_key, endpoint)
            );
            """
        )
        count = conn.execute("SELECT COUNT(*) AS total FROM templates").fetchone()["total"]
        if count == 0:
            _seed_templates(conn)
        conn.commit()
        _DB_INITIALIZED = True
    finally:
        conn.close()


def _seed_templates(conn: Any) -> None:
    """Inserta dos plantillas base usando únicamente ejemplos confirmados del PDF."""
    now = utc_now_iso()
    seeds: list[dict[str, Any]] = [
        {
            "template_id": "0192a3b4-0000-7000-8000-000000000001",
            "name": "Bitacora Tecnica Base",
            "target_type": "DEV_BLOG",
            "is_default": 1,
            "allow_published_edit": 0,
            "metadata_contract": [
                {"field_key": "reading_time", "expected_type": "INT", "is_required": True},
                {"field_key": "canonical_tag", "expected_type": "STRING", "is_required": False},
            ],
            "layout_structure": {"regions": ["header", "main_canvas", "footer"]},
            "created_at": now,
        },
        {
            "template_id": "0192a3b4-0000-7000-8000-000000000002",
            "name": "Plantilla CV Ejecutivo Modular",
            "target_type": "LANDING_CV",
            "is_default": 0,
            "allow_published_edit": 1,
            "metadata_contract": [
                {"field_key": "headline", "expected_type": "STRING", "is_required": True},
            ],
            "layout_structure": {"regions": ["header", "main_canvas", "footer"]},
            "created_at": now,
        },
    ]
    for item in seeds:
        conn.execute(
            """
            INSERT INTO templates (
                template_id, name, target_type, is_default,
                allow_published_edit, metadata_contract, layout_structure, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item["template_id"],
                item["name"],
                item["target_type"],
                item["is_default"],
                item["allow_published_edit"],
                json.dumps(item["metadata_contract"]),
                json.dumps(item["layout_structure"]),
                item["created_at"],
            ),
        )
