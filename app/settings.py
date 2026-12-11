from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_BROWSERS = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)


def _config_file() -> Path:
    return Path(os.getenv("SOLOCLONE_CONFIG", ROOT / "config.json"))


def _read_config() -> dict:
    path = _config_file()
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _first_existing(paths: tuple[str, ...]) -> str:
    for candidate in paths:
        if Path(candidate).is_file():
            return candidate
    return ""


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    browser_path: str
    browser_debug_port: int
    tts_engine: str
    indextts_python: str
    indextts_entry: str
    indextts_model_dir: str
    indextts_port: int
    system_voice_dir: str
    data_dir: Path

    @property
    def indextts_base_url(self) -> str:
        return f"http://127.0.0.1:{self.indextts_port}"

    @property
    def profile_dir(self) -> Path:
        return self.data_dir / "browser-profile"

    @property
    def tts_dir(self) -> Path:
        return self.data_dir / "tts"

    @property
    def settings_file(self) -> Path:
        return self.data_dir / "settings.json"

    @property
    def scripts_file(self) -> Path:
        return self.data_dir / "scripts.json"

    @property
    def reply_file(self) -> Path:
        return self.data_dir / "reply.json"


def load_settings() -> Settings:
    config = _read_config()
    data_dir = Path(os.getenv("SOLOCLONE_DATA_DIR", config.get("data_dir", ROOT / "data")))
    return Settings(
        host=str(config.get("host", "127.0.0.1")),
        port=int(config.get("port", 8765)),
        browser_path=str(config.get("browser_path") or _first_existing(DEFAULT_BROWSERS)),
        browser_debug_port=int(config.get("browser_debug_port", 9333)),
        tts_engine=str(config.get("tts_engine", "indextts")).lower(),
        indextts_python=str(config.get("indextts_python") or sys.executable),
        indextts_entry=str(config.get("indextts_entry", "")),
        indextts_model_dir=str(config.get("indextts_model_dir", "")),
        indextts_port=int(config.get("indextts_port", 5011)),
        system_voice_dir=str(config.get("system_voice_dir", "")),
        data_dir=data_dir,
    )
