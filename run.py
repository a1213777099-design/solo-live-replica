"""Entry point: serve the backend and open the UI in a chromeless browser window."""
from __future__ import annotations

import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uvicorn

from app.settings import Settings, load_settings


def _open_when_ready(settings: Settings) -> None:
    url = f"http://{settings.host}:{settings.port}"
    for _ in range(120):
        try:
            with urllib.request.urlopen(f"{url}/api/status", timeout=1) as response:
                if response.status == 200:
                    break
        except Exception:
            time.sleep(0.5)
    else:
        return

    browser = settings.browser_path
    if browser and Path(browser).is_file():
        subprocess.Popen([browser, f"--app={url}", "--window-size=1440,900"])
    else:
        import webbrowser

        webbrowser.open(url)


def main() -> None:
    settings = load_settings()
    if "--no-browser" not in sys.argv:
        threading.Thread(target=_open_when_ready, args=(settings,), daemon=True).start()
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
