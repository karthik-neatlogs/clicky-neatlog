"""Speech-to-text via ElevenLabs Scribe (batch upload).

We record the user's push-to-talk audio, then upload the whole clip on release and get
back a transcript. (Realtime streaming via Scribe v2 is a later upgrade; batch is simpler
and perfectly fine for push-to-talk, where we act only after the user finishes speaking.)
"""

import httpx

from .. import config

_ELEVENLABS_STT_URL = "https://api.elevenlabs.io/v1/speech-to-text"


_MIME_BY_EXTENSION = {
    "wav": "audio/wav",
    "mp3": "audio/mpeg",
    "m4a": "audio/mp4",
    "flac": "audio/flac",
    "ogg": "audio/ogg",
}


# A real spoken clip is at least a few KB of WAV; anything tinier is an accidental
# tap that the STT API would reject with a 400.
_MIN_AUDIO_BYTES = 4000


def transcribe(audio_bytes: bytes, audio_filename: str = "speech.wav") -> str:
    """Upload audio to ElevenLabs Scribe and return the transcript text.

    Returns '' (rather than raising) for empty/too-short clips or any transcription
    error, so a quick mis-tap never crashes the turn — it's just treated as 'no speech'.
    """
    if not config.ELEVENLABS_API_KEY:
        raise RuntimeError("ELEVENLABS_API_KEY is not set. Add it to clicky-neatlogs/.env")
    if not audio_bytes or len(audio_bytes) < _MIN_AUDIO_BYTES:
        return ""

    extension = audio_filename.rsplit(".", 1)[-1].lower()
    mime_type = _MIME_BY_EXTENSION.get(extension, "application/octet-stream")

    form_data = {"model_id": config.ELEVENLABS_STT_MODEL}
    # Force a language so an accent isn't mis-detected (e.g. English heard as Hindi).
    if config.ELEVENLABS_STT_LANGUAGE:
        form_data["language_code"] = config.ELEVENLABS_STT_LANGUAGE

    try:
        response = httpx.post(
            _ELEVENLABS_STT_URL,
            headers={"xi-api-key": config.ELEVENLABS_API_KEY},
            data=form_data,
            files={"file": (audio_filename, audio_bytes, mime_type)},
            timeout=60.0,
        )
        response.raise_for_status()
        payload = response.json()
        return (payload.get("text") or "").strip()
    except Exception as transcription_error:
        print(f"STT error (ignored): {transcription_error}")
        return ""
