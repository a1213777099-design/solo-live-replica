"""Online neural TTS (Microsoft Edge read-aloud): no local model and no GPU."""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

import soundfile as sf

DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"
VOICE_LIST_TTL = 3600.0
SYNTHESIS_TIMEOUT = 120.0
GENDER_LABELS = {"Female": "在线·女声", "Male": "在线·男声"}


class CloudTtsEngine:
    def __init__(self) -> None:
        self.last_error = ""
        self._voices: list[dict[str, object]] = []
        self._voices_at = 0.0
        self._lock = asyncio.Lock()

    @staticmethod
    def configuration_error() -> str:
        try:
            import edge_tts  # noqa: F401
        except Exception:
            return "未安装在线语音库 edge-tts，请在 .venv 中执行 pip install edge-tts"
        return ""

    @property
    def default_voice(self) -> str:
        return DEFAULT_VOICE

    async def list_voices(self) -> list[dict[str, object]]:
        async with self._lock:
            if self._voices and time.time() - self._voices_at < VOICE_LIST_TTL:
                return list(self._voices)
            import edge_tts

            listing = await edge_tts.list_voices()
            voices = [
                {
                    "id": str(item["ShortName"]),
                    "name": str(item["ShortName"]),
                    "suffix": GENDER_LABELS.get(str(item.get("Gender", "")), "在线"),
                    "path": str(item["ShortName"]),
                    "size": 0,
                }
                for item in listing
                if str(item.get("Locale", "")) == "zh-CN"
            ]
            self._voices = voices
            self._voices_at = time.time()
            return list(voices)

    async def health(self) -> dict[str, object]:
        problem = self.configuration_error()
        if problem:
            return self._state("error", problem)
        try:
            voices = await self.list_voices()
        except Exception as exc:
            return self._state("error", f"无法连接在线语音服务：{exc}")
        if not voices:
            return self._state("error", "在线语音服务未返回中文音色")
        return self._state("ready", f"在线语音就绪，共 {len(voices)} 个中文音色")

    async def ensure_started(self) -> dict[str, object]:
        return await self.health()

    def is_known_voice(self, voice_id: str) -> bool:
        return not self._voices or any(item["id"] == voice_id for item in self._voices)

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
        import edge_tts

        # The queue carries the voice selection in reference_audio; online
        # voices are picked by name and have no reference clip.
        voice = reference_audio or DEFAULT_VOICE
        percent = max(-50, min(100, round((speed - 1.0) * 100)))
        output_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = output_path.with_suffix(".mp3")
        try:
            communicate = edge_tts.Communicate(text, voice, rate=f"{percent:+d}%")
            await asyncio.wait_for(communicate.save(str(temporary)), SYNTHESIS_TIMEOUT)
            samples, samplerate = sf.read(str(temporary), dtype="float32")
            sf.write(str(output_path), samples, samplerate, subtype="PCM_16")
        except Exception as exc:
            self.last_error = str(exc)
            raise RuntimeError(f"在线语音合成失败：{exc}") from exc
        finally:
            temporary.unlink(missing_ok=True)
        self.last_error = ""
        return output_path

    def stop(self) -> None:
        return None

    def _state(self, state: str, message: str) -> dict[str, object]:
        return {
            "state": state,
            "message": message,
            "model_loaded": state == "ready",
            "device": "online",
            "url": "",
            "owned": False,
            "last_error": self.last_error,
        }
