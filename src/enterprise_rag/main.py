"""ASGI entry point."""

from enterprise_rag.bootstrap import create_app

app = create_app()
