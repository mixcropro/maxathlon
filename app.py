"""Vercel entrypoint (and `uvicorn app:app` locally)."""

from enduranceos.web.app import create_app

app = create_app()
