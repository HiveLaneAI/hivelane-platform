"""Serve an operator-owned frontend alongside the standard Platform on one origin."""

from pathlib import Path

from fastapi.staticfiles import StaticFiles

from hivelane.bootstrap import create_app


def create_preview():
    app = create_app()
    assets = Path(__file__).with_name("public")
    app.mount("/desk", StaticFiles(directory=assets, html=True), name="agent-desk")
    return app
