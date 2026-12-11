"""Narration languages: the single place that lists what a video can be spoken/subtitled in.

Add a language here and it shows up in the brief, the dubbing dialog and the preview switcher.
Voices come from ElevenLabs' multilingual model; subtitles use the same code for word alignment (faster-whisper).
"""
from __future__ import annotations

LANGUAGES: dict[str, str] = {
    "en": "English",
    "tr": "Turkish",
    "de": "German",
    "fr": "French",
    "es": "Spanish",
    "it": "Italian",
    "pt": "Portuguese",
    "nl": "Dutch",
    "pl": "Polish",
    "ru": "Russian",
    "ar": "Arabic",
    "hi": "Hindi",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese",
}
DEFAULT = "en"   # new projects


class LanguageError(ValueError):
    """Unknown language code (message is user-facing)."""


def validate(code: str) -> str:
    """The code itself when supported; raises LanguageError otherwise."""
    if code not in LANGUAGES:
        raise LanguageError(f"Unsupported language '{code}'. Choose one of: " + ", ".join(LANGUAGES.values()) + ".")
    return code


def name(code: str) -> str:
    return LANGUAGES.get(code, code)
