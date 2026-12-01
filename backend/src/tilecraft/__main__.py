"""Run the tile server with uvicorn: ``python -m tilecraft``.

Settings come from the ``TILECRAFT_*`` environment variables (see
:mod:`tilecraft.config`). Without ``TILECRAFT_DATA`` the generated sample is
served, so the command works out of the box.
"""

import uvicorn

from tilecraft.config import Settings
from tilecraft.server import create_app

KEEP_ALIVE_SECONDS = 5
"""Idle time after which an HTTP keep-alive connection is closed."""

MAX_CONNECTIONS = 64
"""Maximum number of simultaneous connections; further ones are refused."""


def main() -> None:
    """Load the settings and the dataset, then serve until interrupted."""
    settings = Settings.from_env()
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        timeout_keep_alive=KEEP_ALIVE_SECONDS,
        limit_concurrency=MAX_CONNECTIONS,
    )


if __name__ == "__main__":
    main()
