"""Cross-platform app paths, settings persistence, keyring API key storage, and PID watchdog."""

from __future__ import annotations

import os
import socket
import threading
from collections.abc import Callable
from pathlib import Path

import platformdirs
import psutil
from pydantic import BaseModel, Field

KEYRING_SERVICE = "EthioCaptions"
KEYRING_USERNAME = "gemini_api_key"
DEFAULT_PORT_START = 8765
DEFAULT_PORT_END = 8780


class AppSettings(BaseModel):
    """Persisted user preferences stored in platformdirs config.json."""

    keep_english_loanwords: bool = True
    strip_trailing_ethiopic_period: bool = True
    default_ethiopic_cpl: int = Field(default=36, ge=20, le=60)
    default_qubee_cpl: int = Field(default=42, ge=24, le=70)
    gemini_model: str = "gemini-3.5-flash-lite"
    whisper_model_repo: str = ""
    ctc_model_repo: str = ""
    # Fallback ONLY when OS keyring backend is unavailable (headless CI/Linux)
    api_key_fallback: str | None = None


class ConfigStore:
    """Manages EthioCaptions app-data directories, settings JSON, and Gemini API key."""

    def __init__(self, data_dir: str | Path | None = None, *, use_keyring: bool = True) -> None:
        env_dir = os.environ.get("ETHIO_CAPTIONS_DATA_DIR", "").strip()
        if data_dir is not None:
            self.data_dir = Path(data_dir)
        elif env_dir:
            self.data_dir = Path(env_dir)
        else:
            self.data_dir = Path(platformdirs.user_data_dir("EthioCaptions", appauthor=False))

        self.config_path = self.data_dir / "config.json"
        self.models_dir = self.data_dir / "models"
        self.logs_dir = self.data_dir / "logs"
        self.temp_dir = self.data_dir / "tmp"
        self.use_keyring = use_keyring
        self.ensure_dirs()

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.models_dir, self.logs_dir, self.temp_dir):
            path.mkdir(parents=True, exist_ok=True)

    def load_settings(self) -> AppSettings:
        if not self.config_path.exists():
            return AppSettings()
        try:
            return AppSettings.model_validate_json(self.config_path.read_text(encoding="utf-8"))
        except Exception:
            return AppSettings()

    def save_settings(self, settings: AppSettings) -> AppSettings:
        self.ensure_dirs()
        self.config_path.write_text(
            settings.model_dump_json(indent=2),
            encoding="utf-8",
            newline="\n",
        )
        return settings

    def get_gemini_api_key(self) -> str:
        if self.use_keyring:
            try:
                import keyring

                secret = keyring.get_password(KEYRING_SERVICE, KEYRING_USERNAME)
                if secret and secret.strip():
                    return secret.strip()
            except Exception:
                pass

        settings = self.load_settings()
        if settings.api_key_fallback and settings.api_key_fallback.strip():
            return settings.api_key_fallback.strip()

        return os.environ.get("GEMINI_API_KEY", "").strip()

    def has_gemini_api_key(self) -> bool:
        return bool(self.get_gemini_api_key())

    def set_gemini_api_key(self, api_key: str) -> str:
        cleaned = api_key.strip()
        settings = self.load_settings()
        if not cleaned:
            self.clear_gemini_api_key()
            return "cleared"

        if self.use_keyring:
            try:
                import keyring

                keyring.set_password(KEYRING_SERVICE, KEYRING_USERNAME, cleaned)
                if settings.api_key_fallback is not None:
                    settings.api_key_fallback = None
                    self.save_settings(settings)
                return "keyring"
            except Exception:
                pass

        settings.api_key_fallback = cleaned
        self.save_settings(settings)
        return "config_fallback"

    def clear_gemini_api_key(self) -> None:
        if self.use_keyring:
            try:
                import keyring

                keyring.delete_password(KEYRING_SERVICE, KEYRING_USERNAME)
            except Exception:
                pass
        settings = self.load_settings()
        if settings.api_key_fallback is not None:
            settings.api_key_fallback = None
            self.save_settings(settings)


def find_free_port(
    start: int = DEFAULT_PORT_START,
    end: int = DEFAULT_PORT_END,
    host: str = "127.0.0.1",
) -> int:
    """Return the first bindable localhost port in [start, end], else an OS-assigned port."""
    for port in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((host, port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def is_pid_alive(pid: int) -> bool:
    """Return True if process with pid is currently running."""
    if pid <= 0:
        return False
    return psutil.pid_exists(pid)


class ParentPidWatchdog:
    """Polls Premiere Pro parent PID and triggers shutdown callback if it exits."""

    def __init__(
        self,
        parent_pid: int,
        on_parent_exit: Callable[[], None],
        *,
        poll_interval_s: float = 5.0,
    ) -> None:
        self.parent_pid = parent_pid
        self.on_parent_exit = on_parent_exit
        self.poll_interval_s = poll_interval_s
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self.parent_pid <= 0 or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="parent-pid-watchdog")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _loop(self) -> None:
        while not self._stop_event.wait(self.poll_interval_s):
            if not is_pid_alive(self.parent_pid):
                self.on_parent_exit()
                return
