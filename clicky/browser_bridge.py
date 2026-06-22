"""The local bridge between Clicky and the browser extension.

Runs a WebSocket server on localhost that the Clicky Bridge extension connects to. Exposes
simple synchronous methods (scan / click / type / scroll / navigate) that send a command to
the ACTIVE browser tab and wait for its reply. The asyncio server runs on its own thread so
it doesn't interfere with Clicky's menu-bar run loop or its worker thread.
"""

import asyncio
import concurrent.futures
import json
import logging
import threading
from typing import Optional

import websockets

# Quiet the noisy tracebacks websockets logs when a tab connection drops abruptly
# (harmless — the extension reconnects automatically).
logging.getLogger("websockets").setLevel(logging.CRITICAL)

_DEFAULT_PORT = 8765


class BrowserBridge:
    """Talks to the browser extension over a local WebSocket."""

    def __init__(self, port: int = _DEFAULT_PORT):
        self.port = port
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        # connection -> {"url": str, "visible": bool}
        self._connections: dict = {}
        self._pending: dict = {}  # request_id -> concurrent.futures.Future
        self._request_counter = 0

    # --- lifecycle ---

    def start(self) -> None:
        """Start the WebSocket server on a background thread."""
        self._thread = threading.Thread(target=self._run_event_loop, daemon=True)
        self._thread.start()

    def _run_event_loop(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._start_server())
        except Exception as bind_error:
            print(f"browser bridge could not start: {bind_error}")
            return
        self._loop.run_forever()

    async def _start_server(self) -> None:
        # Retry binding briefly — right after a restart the OS may still hold the port.
        last_error: Optional[Exception] = None
        for _attempt in range(12):
            try:
                await websockets.serve(self._handle_connection, "localhost", self.port)
                return
            except OSError as bind_error:
                last_error = bind_error
                await asyncio.sleep(0.5)
        raise RuntimeError(f"could not bind port {self.port}: {last_error}")

    async def _handle_connection(self, connection) -> None:
        self._connections[connection] = {"url": "", "visible": False}
        try:
            async for raw_message in connection:
                message = json.loads(raw_message)
                message_type = message.get("type")
                if message_type in ("register", "visibility"):
                    self._connections[connection]["url"] = message.get("url", "")
                    self._connections[connection]["visible"] = bool(message.get("visible"))
                elif message_type == "response":
                    future = self._pending.pop(message.get("request_id"), None)
                    if future is not None and not future.done():
                        future.set_result(message.get("result"))
        except Exception:
            pass
        finally:
            self._connections.pop(connection, None)

    # --- choosing the active tab ---

    def _active_connection(self):
        # Prefer a visible (foreground) tab; fall back to any connection.
        for connection, info in self._connections.items():
            if info.get("visible"):
                return connection
        return next(iter(self._connections), None)

    def has_active_tab(self) -> bool:
        return self._active_connection() is not None

    def active_url(self) -> str:
        connection = self._active_connection()
        return self._connections.get(connection, {}).get("url", "") if connection else ""

    # --- synchronous command API (called from Clicky's worker thread) ---

    def _call(self, command: str, timeout: float = 12.0, **params):
        connection = self._active_connection()
        if connection is None or self._loop is None:
            return None

        self._request_counter += 1
        request_id = self._request_counter
        future: concurrent.futures.Future = concurrent.futures.Future()

        async def send_command() -> None:
            self._pending[request_id] = future
            await connection.send(
                json.dumps({"type": "command", "request_id": request_id, "command": command, **params})
            )

        asyncio.run_coroutine_threadsafe(send_command(), self._loop)
        try:
            return future.result(timeout=timeout)
        except Exception:
            self._pending.pop(request_id, None)
            return None

    def scan(self) -> Optional[dict]:
        """Return the current page snapshot (url, title, elements, visible text)."""
        return self._call("scan")

    def click(self, element_id: str) -> Optional[dict]:
        return self._call("click", id=element_id)

    def type_text(self, element_id: str, text: str) -> Optional[dict]:
        return self._call("type", id=element_id, text=text)

    def scroll(self, direction: str) -> Optional[dict]:
        return self._call("scroll", direction=direction)

    def navigate(self, url: str) -> Optional[dict]:
        return self._call("navigate", url=url)
