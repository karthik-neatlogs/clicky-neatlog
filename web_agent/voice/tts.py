"""Text-to-speech via ElevenLabs. Speaks the agent's narration aloud.

Personal-use build: we call ElevenLabs directly with the key from .env. (If this were
ever shipped to other users, these calls would go through a key-holding proxy instead.)
"""

import subprocess
import tempfile

import httpx

from .. import config

_ELEVENLABS_TTS_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"


def synthesize(text: str) -> bytes:
    """Synthesize `text` with ElevenLabs and return raw MP3 bytes. b'' on empty/error."""
    cleaned_text = (text or "").strip()
    if not cleaned_text:
        return b""
    if not config.ELEVENLABS_API_KEY:
        raise RuntimeError("ELEVENLABS_API_KEY is not set. Add it to clicky-neatlogs/.env")

    url = _ELEVENLABS_TTS_URL.format(voice_id=config.ELEVENLABS_VOICE_ID)
    try:
        response = httpx.post(
            url,
            headers={
                "xi-api-key": config.ELEVENLABS_API_KEY,
                "content-type": "application/json",
                "accept": "audio/mpeg",
            },
            json={
                "text": cleaned_text,
                "model_id": config.ELEVENLABS_TTS_MODEL,
                "voice_settings": {"stability": 0.5, "similarity_boost": 0.75},
            },
            timeout=30.0,
        )
        response.raise_for_status()
        return response.content
    except Exception as synth_error:
        print(f"TTS error (will fall back to system voice): {synth_error}")
        return b""


# The currently-playing afplay process, so we can interrupt it (barge-in).
_current_player: subprocess.Popen | None = None


def stop_speaking() -> None:
    """Immediately stop any in-progress speech (so Clicky doesn't talk over the user)."""
    global _current_player
    player = _current_player
    if player is not None and player.poll() is None:
        try:
            player.terminate()
        except Exception:
            pass


def speak(text: str) -> None:
    """Synthesize `text` and play it (blocking). Falls back to the macOS voice on error."""
    global _current_player
    cleaned_text = (text or "").strip()
    if not cleaned_text:
        return
    audio_bytes = synthesize(cleaned_text)
    if not audio_bytes:
        # ElevenLabs unavailable (e.g. network blip) — speak with the built-in macOS voice.
        try:
            subprocess.run(["say", cleaned_text], check=False)
        except Exception:
            pass
        return
    # Write the MP3 to a temp file and play it. afplay is built into macOS.
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as audio_file:
        audio_file.write(audio_bytes)
        audio_file_path = audio_file.name
    player = subprocess.Popen(["afplay", audio_file_path])
    _current_player = player
    player.wait()
