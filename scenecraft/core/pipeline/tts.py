"""Text-to-speech providers. ElevenLabs is the real one; FakeTTS is a silent stand-in for tests/dev."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Protocol

import httpx

from scenecraft.core import secrets, tools
from scenecraft.core.pipeline.storyboard import narration_seconds
from scenecraft.core.registry import Registry

API = "https://api.elevenlabs.io"
KEY_REF = "conn:elevenlabs"
# The multilingual model covers every supported narration language; overridable without code changes.
DEFAULT_MODEL = "eleven_multilingual_v2"
OUTPUT_FORMAT = "mp3_44100_128"


class TTSError(RuntimeError):
    """Voice generation failed. Messages never contain the API key."""


class TTS(Protocol):
    name: str

    def synthesize(self, text: str, out_path: Path) -> int:
        """Write an audio file; return the number of characters billed."""


class ElevenLabsTTS:
    name = "elevenlabs"

    def __init__(self, api_key: str, voice_id: str, model_id: str | None = None):
        self._key = api_key
        self.voice_id = voice_id
        self.model_id = model_id or os.environ.get("SCENECRAFT_TTS_MODEL") or DEFAULT_MODEL

    def synthesize(self, text: str, out_path: Path) -> int:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_suffix(".part")
        try:
            with httpx.stream(
                "POST", f"{API}/v1/text-to-speech/{self.voice_id}",
                params={"output_format": OUTPUT_FORMAT},
                headers={"xi-api-key": self._key},
                json={"text": text, "model_id": self.model_id},
                timeout=httpx.Timeout(120, connect=15),
            ) as r:
                if r.status_code != 200:
                    r.read()
                    raise TTSError(_explain(r.status_code))
                with open(tmp, "wb") as f:
                    for chunk in r.iter_bytes():
                        f.write(chunk)
        except httpx.HTTPError as exc:
            tmp.unlink(missing_ok=True)
            raise TTSError(f"Could not reach ElevenLabs ({type(exc).__name__}).") from None
        except TTSError:
            tmp.unlink(missing_ok=True)
            raise
        if tmp.stat().st_size == 0:
            tmp.unlink(missing_ok=True)
            raise TTSError("ElevenLabs returned empty audio.")
        os.replace(tmp, out_path)
        return len(text)


def _explain(status: int) -> str:
    return {
        401: "The ElevenLabs API key is invalid.",
        402: "ElevenLabs quota or billing problem.",
        422: "ElevenLabs rejected the request (invalid voice id or text).",
        429: "ElevenLabs rate limit reached; try again shortly.",
    }.get(status, f"ElevenLabs returned an error (HTTP {status}).")


class FakeTTS:
    """Silent audio whose length matches the expected speech length. For tests and offline dev only."""
    name = "fake"

    def synthesize(self, text: str, out_path: Path) -> int:
        import subprocess

        out_path.parent.mkdir(parents=True, exist_ok=True)
        dur = max(1.0, narration_seconds(text))
        subprocess.run(
            [tools.require_tool("ffmpeg"), "-y", "-loglevel", "error", "-f", "lavfi", "-i",
             "anullsrc=r=44100:cl=mono", "-t", f"{dur:.2f}", "-q:a", "9", str(out_path)],
            check=True, capture_output=True,
        )
        return len(text)


def list_voices(api_key: str) -> list[dict[str, str]]:
    """[{id, name, gender}] from the account."""
    try:
        r = httpx.get(f"{API}/v1/voices", headers={"xi-api-key": api_key}, timeout=20)
    except httpx.HTTPError as exc:
        raise TTSError(f"Could not reach ElevenLabs ({type(exc).__name__}).") from None
    if r.status_code != 200:
        raise TTSError(_explain(r.status_code))
    out = []
    for v in r.json().get("voices", []):
        labels = v.get("labels") or {}
        langs = {str(x.get("language", "")).lower() for x in v.get("verified_languages") or [] if isinstance(x, dict)}
        if labels.get("language"):
            langs.add(str(labels["language"]).lower())
        out.append({"id": v["voice_id"], "name": v.get("name") or v["voice_id"], "gender": labels.get("gender", ""),
                    "languages": sorted(langs)})
    return out


GENDER = {"female": "female", "male": "male"}


def pick_voice(voices: list[dict], voice: str, language: str | None) -> dict:
    """Best account voice: matching language and gender > matching language > gender > first."""
    def speaks(v: dict) -> bool:
        return bool(language) and language.lower() in (v.get("languages") or [])

    gender = GENDER.get(voice)
    for ok in (lambda v: speaks(v) and v["gender"] == gender, speaks, lambda v: v["gender"] == gender):
        found = next((v for v in voices if ok(v)), None)
        if found:
            return found
    return voices[0]


def resolve_voice_id(reg: Registry, voice: str, api_key: str, language: str | None = None) -> str:
    """Chosen voice id for 'female'/'male' (a per-language choice wins), else the best matching account voice."""
    chosen = (language and reg.get_setting(f"voice_id:{voice}:{language}")) or reg.get_setting(f"voice_id:{voice}")
    if chosen:
        return chosen
    voices = list_voices(api_key)
    if not voices:
        raise TTSError("No voices found in the ElevenLabs account.")
    return pick_voice(voices, voice, language)["id"]


def get_provider(reg: Registry, voice: str, language: str | None = None) -> TTS:
    if os.environ.get("SCENECRAFT_TTS") == "fake":
        return FakeTTS()
    try:
        key = secrets.get_secret(KEY_REF)
    except secrets.SecretError as exc:
        raise TTSError(str(exc)) from None
    if not key:
        raise TTSError("No ElevenLabs API key entered (Skills & connections → Connections).")
    return ElevenLabsTTS(key, resolve_voice_id(reg, voice, key, language))
