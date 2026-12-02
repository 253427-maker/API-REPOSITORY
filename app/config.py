"""Configuración técnica provisional de cms-core-api."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("CMS_DB_PATH", str(BASE_DIR / "cms_core.db")))

# Orígenes permitidos para el frontend local (Vite)
CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
]

# Modo de integración con servicios externos vecinos:
# "simulated" responde con adaptadores locales desacoplados;
# si se configura una URL real en el futuro, puede conectarse sin cambiar los endpoints.
EXTERNAL_SERVICES_MODE = os.getenv("CMS_EXTERNAL_MODE", "simulated")
SIMULATE_ASYNC_202 = os.getenv("CMS_SIMULATE_ASYNC_202", "false").lower() == "true"
REVIEW_AGENT_URL = os.getenv("CMS_REVIEW_AGENT_URL", "")
STATIC_PIPELINE_URL = os.getenv("CMS_STATIC_PIPELINE_URL", "")
ANALYTICS_SERVICE_URL = os.getenv("CMS_ANALYTICS_SERVICE_URL", "")
