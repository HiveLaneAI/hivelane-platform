"""Stable ASGI entry point."""

from hivelane.bootstrap import create_app as create_app

app = create_app()
