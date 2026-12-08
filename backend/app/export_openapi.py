"""Write the API's OpenAPI schema to a file (the frontend generates its types from it).

Usage (from ``backend/``): ``python -m app.export_openapi ../frontend/openapi.json``

Nothing is contacted: the schema depends only on the routes, not on the environment.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from app.core.config import Environment, Settings
from app.main import create_app


def main(argv: list[str]) -> None:
    if len(argv) != 1:
        raise SystemExit("usage: python -m app.export_openapi <output.json>")
    settings = Settings(_env_file=None, env=Environment.TEST)  # type: ignore[call-arg]
    schema = create_app(settings).openapi()
    Path(argv[0]).write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main(sys.argv[1:])
