"""Configuración técnica de cms-core-api."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("CMS_DB_PATH", str(BASE_DIR / "cms_core.db")))

# Si se define DATABASE_URL (postgres:// o postgresql://), se usa Postgres persistente.
# Si queda vacío, se usa SQLite local (DB_PATH) para desarrollo y pruebas.
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

# Protección básica de escrituras para demostración (no sustituye un sistema completo de usuarios).
# Si está definido, las rutas POST/PUT/DELETE exigen la cabecera X-API-Key coincidente.
CMS_ADMIN_TOKEN = os.getenv("CMS_ADMIN_TOKEN", "").strip()

_DEFAULT_CORS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
    "https://karenlizhelloworld.vercel.app",
]

_EXTRA_CORS = [
    origin.strip().rstrip("/")
    for origin in os.getenv("CORS_ORIGINS", "").split(",")
    if origin.strip()
]

CORS_ORIGINS = list(dict.fromkeys([*_DEFAULT_CORS, *_EXTRA_CORS]))

# Modo de integración con servicios externos vecinos:
# "simulated" responde con adaptadores locales desacoplados;
# si se configura una URL real en el futuro, puede conectarse sin cambiar los endpoints.
EXTERNAL_SERVICES_MODE = os.getenv("CMS_EXTERNAL_MODE", "simulated")
SIMULATE_ASYNC_202 = os.getenv("CMS_SIMULATE_ASYNC_202", "false").lower() == "true"
REVIEW_AGENT_URL = os.getenv("CMS_REVIEW_AGENT_URL", "")
STATIC_PIPELINE_URL = os.getenv("CMS_STATIC_PIPELINE_URL", "")
ANALYTICS_SERVICE_URL = os.getenv("CMS_ANALYTICS_SERVICE_URL", "")
