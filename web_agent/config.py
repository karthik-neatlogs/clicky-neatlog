"""Central configuration. Loads secrets from the project-root .env into the process.

Personal-use build: keeping API keys in a local .env is acceptable because the app
never leaves this machine. Nothing here is shipped to other users.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# The project root is one level above this package directory (clicky-neatlogs/).
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Load environment variables from clicky-neatlogs/.env if it exists.
load_dotenv(PROJECT_ROOT / ".env")


def _first_env_value(*candidate_names: str, default: str | None = None) -> str | None:
    """Return the first non-empty environment variable among the given names.

    We accept several spellings because the .env file may use different casing
    (e.g. the ElevenLabs key was added as ``Elevenlabs_API_Key``).
    """
    for candidate_name in candidate_names:
        value = os.environ.get(candidate_name)
        if value and value.strip():
            return value.strip()
    return default


# --- Model (Gemini is the brain; NOT Anthropic) ---
GEMINI_API_KEY = _first_env_value("GEMINI_API_KEY", "GOOGLE_API_KEY")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

# --- Voice (ElevenLabs covers both speech-to-text and text-to-speech) ---
ELEVENLABS_API_KEY = _first_env_value(
    "ELEVENLABS_API_KEY", "Elevenlabs_API_Key", "ELEVEN_API_KEY"
)
# Default voice is "Rachel" (a stock ElevenLabs voice). Override via .env if you like.
ELEVENLABS_VOICE_ID = os.environ.get("ELEVENLABS_VOICE_ID", "21m00Tcm4TlvDq8ikWAM")
ELEVENLABS_TTS_MODEL = os.environ.get("ELEVENLABS_TTS_MODEL", "eleven_flash_v2_5")
# Batch speech-to-text model (Scribe). Realtime streaming is a later upgrade.
ELEVENLABS_STT_MODEL = os.environ.get("ELEVENLABS_STT_MODEL", "scribe_v1")
# Force the transcription language so an accent isn't mis-detected as another language.
# Set to empty string in .env to let Scribe auto-detect instead.
ELEVENLABS_STT_LANGUAGE = os.environ.get("ELEVENLABS_STT_LANGUAGE", "en")

# Push-to-talk: microphone sample rate (16 kHz mono is ideal for speech recognition).
MICROPHONE_SAMPLE_RATE = int(os.environ.get("MICROPHONE_SAMPLE_RATE", "16000"))
# When the agent asks you a question by voice, how long it listens for your spoken answer.
VOICE_ANSWER_WINDOW_SECONDS = float(os.environ.get("VOICE_ANSWER_WINDOW_SECONDS", "7"))

# --- Browser ---
# A dedicated persistent profile directory used when launching Playwright's own Chromium
# (the fallback "--own-browser" mode). Logins persist across runs.
BROWSER_PROFILE_DIR = os.environ.get(
    "BROWSER_PROFILE_DIR", str(Path.home() / ".web-agent-profile")
)

# --- Real Chrome via the Chrome DevTools Protocol (CDP) ---
# Default web mode drives your REAL Google Chrome instead of a bundled Chromium.
CHROME_EXECUTABLE_PATH = os.environ.get(
    "CHROME_EXECUTABLE_PATH",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)
BROWSER_CDP_PORT = int(os.environ.get("BROWSER_CDP_PORT", "9222"))
BROWSER_CDP_ENDPOINT = os.environ.get(
    "BROWSER_CDP_ENDPOINT", f"http://localhost:{BROWSER_CDP_PORT}"
)
# Dedicated real-Chrome profile the agent launches with remote debugging enabled.
# Log into your sites once here and they persist. To reuse your EVERYDAY logins instead,
# fully quit Chrome and point this at your real profile dir
# (~/Library/Application Support/Google/Chrome) — but note Chrome 136+ refuses remote
# debugging on the *default* profile, so a dedicated dir is the reliable default.
CHROME_USER_DATA_DIR = os.environ.get(
    "CHROME_USER_DATA_DIR", str(Path.home() / ".web-agent-chrome")
)

# --- Agent loop ---
MAX_STEPS = int(os.environ.get("MAX_STEPS", "20"))
