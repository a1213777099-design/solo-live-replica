"""Local IndexTTS adapter: process supervision plus its HTTP contract."""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import httpx

from .settings import Settings

CREATE_NO_WINDOW = 0x08000000
SYNTHESIS_TIMEOUT_SECONDS = 900.0


class IndexTtsEngine:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.process: subprocess.Popen | None = None
        self.last_error = ""
        self._start_lock = asyncio.Lock()

    @property
    def owns_process(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def configuration_error(self) -> str:
        settings = self.settings
        if not settings.indextts_python or not Path(settings.indextts_python).is_file():
            return "未找到 Python 运行环境（config.json 的 indextts_python）"
        if not settings.indextts_entry or not Path(settings.indextts_entry).is_file():
            return "未找到 IndexTTS 适配器脚本（config.json 的 indextts_entry）"
        if not settings.indextts_model_dir or not Path(settings.indextts_model_dir).is_dir():
            return "未找到 IndexTTS 模型目录（config.json 的 indextts_model_dir）"
        return ""

    async def health(self) -> dict[str, object]:
        try:
            async with httpx.AsyncClient(timeout=4.0, trust_env=False) as client:
                response = await client.get(f"{self.settings.indextts_base_url}/health")
            if response.status_code != 200:
                return self._state("error", f"语音引擎返回 HTTP {response.status_code}")
            payload = response.json()
        except Exception:
            return self._state("stopped", "本地语音引擎未启动")

        missing = [str(item) for item in payload.get("missing") or []]
        if missing:
            return self._state("error", "模型权重不完整：" + "、".join(missing))
        if payload.get("model_loaded"):
            return self._state("ready", "语音引擎就绪", payload)
        if self.last_error:
            # The adapter answers /health even when the model can never load;
            # surface the last synthesis failure instead of "loading" forever.
            return self._state("error", "模型加载或合成失败", payload)
        return self._state("loading", "模型加载中，首次合成需要等待", payload)

    def _state(self, state: str, message: str, payload: dict | None = None) -> dict[str, object]:
        payload = payload or {}
        return {
            "state": state,
            "message": message,
            "model_loaded": bool(payload.get("model_loaded")),
            "device": str(payload.get("device") or ""),
            "url": self.settings.indextts_base_url,
            "owned": self.owns_process,
            "last_error": self.last_error,
        }

    async def ensure_started(self) -> dict[str, object]:
        state = await self.health()
        if state["state"] != "stopped":
            return state
        problem = self.configuration_error()
        if problem:
            return self._state("error", problem)

        async with self._start_lock:
            state = await self.health()
            if state["state"] != "stopped":
                return state
            try:
                self._spawn()
            except Exception as exc:  # pragma: no cover - environment specific
                self.last_error = str(exc)
                return self._state("error", f"启动语音引擎失败：{exc}")

        for _ in range(60):
            await asyncio.sleep(1.0)
            state = await self.health()
            if state["state"] != "stopped":
                return state
        return self._state("error", "语音引擎启动超时")

    def _spawn(self) -> None:
        settings = self.settings
        python_root = Path(settings.indextts_python).resolve().parent
        model_dir = Path(settings.indextts_model_dir).resolve()
        index_root = model_dir.parent
        site_packages = python_root / "Lib" / "site-packages"

        env = os.environ.copy()
        env["PYTHONHOME"] = str(python_root)
        env["PYTHONPATH"] = os.pathsep.join([str(index_root), str(site_packages)])
        env["PATH"] = os.pathsep.join(
            [
                str(python_root / "Library" / "bin"),
                str(site_packages / "torch" / "lib"),
                env.get("PATH", ""),
            ]
        )

        self.process = subprocess.Popen(
            [
                settings.indextts_python,
                settings.indextts_entry,
                "--host",
                "127.0.0.1",
                "--port",
                str(settings.indextts_port),
                "--model-dir",
                str(model_dir),
            ],
            cwd=str(index_root),
            env=env,
            creationflags=CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )

    async def synthesize(
        self,
        *,
        text: str,
        reference_audio: str,
        output_path: Path,
        speed: float = 1.0,
        stability: str = "natural",
        quality_steps: int = 12,
        language: str = "zh",
        seed: int = 0,
    ) -> Path:
        payload = {
            "text": text,
            "reference_audio": reference_audio,
            "output_path": str(output_path),
            "emotion": "",
            "language": language,
            "use_emo_text": False,
            "use_random": stability == "expressive",
            "emotion_strength": 0.35,
            "stability": stability,
            "speed": speed,
            "seed": seed,
            "quality_steps": quality_steps,
        }
        timeout = httpx.Timeout(SYNTHESIS_TIMEOUT_SECONDS, connect=10.0)
        try:
            async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
                response = await client.post(f"{self.settings.indextts_base_url}/tts", json=payload)
        except Exception as exc:
            self.last_error = str(exc)
            raise RuntimeError(f"语音引擎无响应：{exc}") from exc

        if response.status_code >= 400:
            detail = response.text.strip() or f"HTTP {response.status_code}"
            self.last_error = detail[:500]
            raise RuntimeError(f"语音合成失败：{detail[:300]}")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        if not output_path.is_file() or output_path.stat().st_size == 0:
            output_path.write_bytes(response.content)
        with output_path.open("rb") as handle:
            header = handle.read(12)
        if len(header) < 12 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
            self.last_error = "语音引擎返回的音频无效"
            raise RuntimeError("语音引擎返回的音频无效")
        self.last_error = ""
        return output_path

    def stop(self) -> None:
        if self.owns_process and self.process is not None:
            self.process.terminate()
        self.process = None
