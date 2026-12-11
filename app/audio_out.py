"""Audio output: device discovery, name resolution and blocking playback."""
from __future__ import annotations

from pathlib import Path

import numpy as np

SYSTEM_DEFAULT = "system-default"


def _sounddevice():
    import sounddevice as module

    return module


def list_output_devices() -> list[dict[str, object]]:
    try:
        sd = _sounddevice()
        queried = list(sd.query_devices())
        default_index = int(sd.default.device[1])
    except Exception:
        return []

    devices = [
        {
            "id": str(index),
            "name": str(device.get("name", f"设备 {index}")),
            "is_default": index == default_index,
        }
        for index, device in enumerate(queried)
        if int(device.get("max_output_channels", 0)) > 0
    ]
    default_device = next((device for device in devices if device["is_default"]), None)
    if default_device is not None:
        devices.insert(
            0,
            {
                "id": SYSTEM_DEFAULT,
                "name": "系统默认扬声器",
                "is_default": True,
                "device_name": default_device["name"],
            },
        )
    return devices


def resolve_device(requested: str) -> tuple[int, str]:
    devices = [device for device in list_output_devices() if device["id"] != SYSTEM_DEFAULT]
    if not devices:
        raise RuntimeError("未检测到音频输出设备")

    if not requested or requested == SYSTEM_DEFAULT:
        chosen = next((device for device in devices if device["is_default"]), devices[0])
        return int(str(chosen["id"])), str(chosen["name"])

    key = requested.strip().casefold()
    exact = next((device for device in devices if str(device["name"]).casefold() == key), None)
    if exact is not None:
        return int(str(exact["id"])), str(exact["name"])

    # Windows exposes one device through several host APIs; prefer the longest
    # name so a saved short name still reaches the full device entry.
    matches = [device for device in devices if key in str(device["name"]).casefold()]
    if not matches:
        raise RuntimeError(f"未找到输出设备：{requested}")
    chosen = max(matches, key=lambda device: len(str(device["name"])))
    return int(str(chosen["id"])), str(chosen["name"])


def play_file(path: Path, device_name: str, volume: float = 1.0) -> str:
    import soundfile as sf

    data, sample_rate = sf.read(str(path), dtype="float32", always_2d=False)
    if data.size == 0:
        raise RuntimeError("音频文件为空")
    if volume != 1.0:
        data = np.clip(data * float(volume), -1.0, 1.0)
    index, resolved = resolve_device(device_name)
    _sounddevice().play(data, samplerate=int(sample_rate), device=index, blocking=True)
    return resolved


def play_tone(device_name: str, seconds: float = 0.6) -> str:
    sample_rate = 22050
    timeline = np.linspace(0.0, seconds, int(sample_rate * seconds), endpoint=False)
    wave = (0.2 * np.sin(2 * np.pi * 660.0 * timeline)).astype("float32")
    index, resolved = resolve_device(device_name)
    _sounddevice().play(wave, samplerate=sample_rate, device=index, blocking=True)
    return resolved


def stop_playback() -> None:
    try:
        _sounddevice().stop()
    except Exception:
        pass
