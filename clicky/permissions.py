"""Step 2: macOS permission checks + requests.

Clicky needs three permissions:
  * Microphone        — to hear you
  * Screen Recording  — to see your screen
  * Input Monitoring  — for the ctrl+option push-to-talk hotkey

Each has a silent status check and a request that triggers the system prompt. While running
from a terminal in dev, the prompt targets the terminal app; once packaged as a .app
(Step 11), it targets Clicky itself and is granted once like any normal app.
"""

import ApplicationServices
import AVFoundation
import Quartz

# AVCaptureDevice authorization status: 3 == authorized.
_AV_AUTHORIZED = 3


# --- Microphone ---

def microphone_granted() -> bool:
    status = AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(
        AVFoundation.AVMediaTypeAudio
    )
    return status == _AV_AUTHORIZED


def request_microphone() -> None:
    AVFoundation.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
        AVFoundation.AVMediaTypeAudio, lambda _granted: None
    )


# --- Screen Recording ---

def screen_recording_granted() -> bool:
    return bool(Quartz.CGPreflightScreenCaptureAccess())


def request_screen_recording() -> None:
    Quartz.CGRequestScreenCaptureAccess()


# --- Input Monitoring (for the keyboard event tap) ---

def input_monitoring_granted() -> bool:
    return bool(Quartz.CGPreflightListenEventAccess())


def request_input_monitoring() -> None:
    Quartz.CGRequestListenEventAccess()


# --- Accessibility (to post synthetic clicks/keys into other apps) ---

def accessibility_granted() -> bool:
    return bool(ApplicationServices.AXIsProcessTrusted())


def request_accessibility() -> None:
    # Prompts the user and reveals the entry in System Settings → Accessibility.
    options = {ApplicationServices.kAXTrustedCheckOptionPrompt: True}
    ApplicationServices.AXIsProcessTrustedWithOptions(options)


# --- Aggregate ---

def all_permission_statuses() -> dict[str, bool]:
    """Return {permission_label: is_granted} for every permission Clicky uses."""
    return {
        "Microphone": microphone_granted(),
        "Screen Recording": screen_recording_granted(),
        "Input Monitoring": input_monitoring_granted(),
        "Accessibility": accessibility_granted(),
    }


def request_all_missing() -> None:
    """Trigger the system prompt for any permission not yet granted."""
    if not microphone_granted():
        request_microphone()
    if not screen_recording_granted():
        request_screen_recording()
    if not input_monitoring_granted():
        request_input_monitoring()
    if not accessibility_granted():
        request_accessibility()
