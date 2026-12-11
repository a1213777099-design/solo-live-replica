"""System voice discovery and reference-audio resolution."""
from __future__ import annotations

import hashlib
from pathlib import Path

AUDIO_SUFFIXES = {".wav", ".mp3", ".flac", ".m4a", ".ogg"}
CUSTOM_VOICE_ID = "custom"


def voice_id_for(name: str) -> str:
    return hashlib.sha1(name.casefold().encode("utf-8")).hexdigest()[:16]


def list_system_voices(directory: str) -> list[dict[str, object]]:
    root = Path(directory) if directory else None
    if root is None or not root.is_dir():
        return []
    voices: list[dict[str, object]] = []
    for path in sorted(root.iterdir(), key=lambda item: item.name.casefold()):
        if not path.is_file() or path.suffix.lower() not in AUDIO_SUFFIXES:
            continue
        voices.append(
            {
                "id": voice_id_for(path.name),
                "name": path.stem,
                "path": str(path),
                "suffix": path.suffix.lower().lstrip("."),
                "size": path.stat().st_size,
            }
        )
    return voices


def resolve_reference(voice_id: str, directory: str, custom_path: str = "") -> str:
    if voice_id == CUSTOM_VOICE_ID:
        candidate = Path(custom_path)
        if not candidate.is_file():
            raise RuntimeError("自定义参考音频不存在，请先在音色设置里选择文件")
        return str(candidate)
    for voice in list_system_voices(directory):
        if voice["id"] == voice_id:
            return str(voice["path"])
    raise RuntimeError("未找到所选音色，请重新选择音色")
