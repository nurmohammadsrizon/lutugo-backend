"""Backward-compatible ASGI entry point."""

from app.main import app, create_app

server = app

__all__ = ["app", "server", "create_app"]
