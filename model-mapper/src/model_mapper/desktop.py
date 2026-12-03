"""Native Windows desktop window (pywebview / Edge WebView2) hosting the model-mapper UI."""

from __future__ import annotations

import socket
import threading
import time
import webbrowser
from typing import Any

import uvicorn

from model_mapper.api.app import create_app
from model_mapper.config.store import load_settings
from model_mapper.core.bento_bridge import DEFAULT_BENTO_PORT
from model_mapper.core.ntfs import open_in_explorer, open_windows_dev_settings


class DesktopBridge:
    """JavaScript-to-Python bridge exposed as `window.pywebview.api` inside WebView2."""

    def __init__(self) -> None:
        self._window: Any = None

    def attach(self, window: Any) -> None:
        self._window = window

    def pick_folder(self, title: str = "Select Folder", initial_dir: str = "") -> str | None:
        import webview

        if not self._window:
            return None
        dialog_type = getattr(getattr(webview, "FileDialog", None), "FOLDER", None)
        if dialog_type is None:
            dialog_type = getattr(webview, "FOLDER_DIALOG", 20)
        result = self._window.create_file_dialog(
            dialog_type,
            directory=initial_dir or "",
        )
        if result and len(result) > 0:
            return str(result[0])
        return None

    def pick_file(self, title: str = "Select File", initial_dir: str = "") -> str | None:
        import webview

        if not self._window:
            return None
        dialog_type = getattr(getattr(webview, "FileDialog", None), "OPEN", None)
        if dialog_type is None:
            dialog_type = getattr(webview, "OPEN_DIALOG", 10)
        result = self._window.create_file_dialog(
            dialog_type,
            directory=initial_dir or "",
            allow_multiple=False,
        )
        if result and len(result) > 0:
            return str(result[0])
        return None

    def open_explorer(self, path: str) -> bool:
        open_in_explorer(path)
        return True

    def open_dev_settings(self) -> bool:
        open_windows_dev_settings()
        return True


def _pick_free_port(preferred: int | None = None) -> int:
    if preferred:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", preferred))
                return preferred
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_server(port: int, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                return
        except OSError:
            time.sleep(0.05)


def launch_desktop(
    port: int | None = None,
    browser_only: bool = False,
    debug: bool = False,
    dev_url: str | None = None,
) -> None:
    actual_port = port or _pick_free_port(preferred=DEFAULT_BENTO_PORT)
    fastapi_app = create_app(host="127.0.0.1", port=actual_port, register_bento=True)
    config = uvicorn.Config(
        fastapi_app,
        host="127.0.0.1",
        port=actual_port,
        log_level="info" if debug else "warning",
    )
    server = uvicorn.Server(config)

    if browser_only:
        url = f"http://127.0.0.1:{actual_port}"
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
        print(f"model-mapper running at {url}")
        server.run()
        return

    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    _wait_for_server(actual_port)

    import webview

    settings = load_settings()
    bridge = DesktopBridge()
    url = dev_url or f"http://127.0.0.1:{actual_port}"

    window = webview.create_window(
        title="model-mapper — AI Model Vault & NTFS Mapper",
        url=url,
        width=settings.window_width,
        height=settings.window_height,
        min_size=(1024, 680),
        background_color="#0b0f17",
        js_api=bridge,
    )
    bridge.attach(window)

    try:
        webview.start(debug=debug, gui="edgechromium")
    finally:
        server.should_exit = True
