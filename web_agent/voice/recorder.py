"""Microphone capture for push-to-talk via sounddevice.

Records float32 mono audio while the hotkey is held, then returns it as WAV bytes on
release (ready to upload to ElevenLabs Scribe, which accepts any sample rate).

Opening the input stream is made robust: we close any lingering stream first, retry
transient CoreAudio failures, and fall back to the device's default sample rate if our
preferred rate is rejected (a common source of PortAudio -9986 / -10851 errors).
"""

import io
import threading
import time

import numpy as np
import sounddevice as sd
import soundfile as sf

from .. import config


class MicrophoneRecorder:
    """Captures microphone audio between start() and stop()."""

    def __init__(self, sample_rate: int | None = None):
        self.preferred_sample_rate = sample_rate or config.MICROPHONE_SAMPLE_RATE
        self._active_sample_rate = self.preferred_sample_rate
        self._captured_frames: list[np.ndarray] = []
        self._stream: sd.InputStream | None = None
        self._lock = threading.Lock()

    def _audio_callback(self, incoming_audio, frame_count, time_info, status) -> None:
        # Runs on sounddevice's audio thread; just stash a copy of the buffer.
        with self._lock:
            self._captured_frames.append(incoming_audio.copy())

    def _close_stream(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def start(self) -> None:
        """Begin capturing. Robust to a lingering stream and transient CoreAudio errors."""
        # Never open two streams at once — a common cause of PortAudio -9986.
        self._close_stream()
        with self._lock:
            self._captured_frames = []

        last_error: Exception | None = None
        # Try our preferred rate, then let the device pick its own default rate.
        for candidate_sample_rate in (self.preferred_sample_rate, None):
            for _attempt in range(2):
                try:
                    stream = sd.InputStream(
                        samplerate=candidate_sample_rate,
                        channels=1,
                        dtype="float32",
                        callback=self._audio_callback,
                    )
                    stream.start()
                    self._stream = stream
                    self._active_sample_rate = int(stream.samplerate)
                    return
                except Exception as open_error:
                    last_error = open_error
                    self._close_stream()
                    time.sleep(0.2)

        raise RuntimeError(f"could not open microphone: {last_error}")

    def stop(self) -> bytes:
        """Stop capturing and return the recording as 16-bit mono WAV bytes."""
        self._close_stream()

        with self._lock:
            frames = list(self._captured_frames)
            self._captured_frames = []

        if not frames:
            return b""

        audio = np.concatenate(frames, axis=0)
        wav_buffer = io.BytesIO()
        sf.write(wav_buffer, audio, self._active_sample_rate, format="WAV", subtype="PCM_16")
        return wav_buffer.getvalue()
