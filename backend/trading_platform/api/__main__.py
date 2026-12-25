"""Run the API: `python -m trading_platform.api` (binds to 127.0.0.1 unless TP_HOST says otherwise)."""

import uvicorn

from trading_platform.api.app import create_app
from trading_platform.config import Settings
from trading_platform.logging_setup import setup_logging


def main() -> None:
    settings = Settings()
    setup_logging()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
