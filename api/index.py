"""Vercel entry point: serves the FastAPI backend under /api, next to the web app on the same domain.

The web app (frontend/mobile, exported by the build command in vercel.json) calls
`${window.location.origin}/api/...`, so no API URL setting and no cross-origin requests are needed.
Permanent storage comes from TURSO_DATABASE_URL / TURSO_AUTH_TOKEN (see backend/database.py).
"""
import os
import sys

BACKEND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend")
sys.path.insert(0, BACKEND)

from fastapi import FastAPI  # noqa: E402

from main import app as backend_app  # noqa: E402

app = FastAPI(title="LearnVerse (Vercel)", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/api", backend_app)
