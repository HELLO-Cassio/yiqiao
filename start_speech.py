"""Start the optional local Chinese speech service (no browser window)."""

from pathlib import Path

from backend.config import load_env
from speech_service.server import main


if __name__ == '__main__':
    load_env(Path(__file__).resolve().parent / '.env')
    main()
