"""Persistent locations, credentials and preferences for the schedule GUI.

Downloaded API responses go to the platform's temporary directory so they can
be inspected without cluttering the application data folder:

* Linux:   ``/tmp/louisenlund-schedule``
* macOS:   ``$TMPDIR/LouisenlundSchedule``
* Windows: ``%TEMP%\\LouisenlundSchedule``

The simplified schedule files, grades and the saved settings live in the
platform's regular application-data/config locations so they survive reboots.
Passwords and PINs are encrypted with a locally generated Fernet key; the key
file and the settings file are created with user-only permissions where the
platform supports it.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping

from cryptography.fernet import Fernet, InvalidToken

APP_NAME = "LouisenlundSchedule"
LINUX_CONFIG_NAME = "louisenlund-schedule"
LINUX_DATA_NAME = "louisenlund-schedule"
SETTINGS_FILENAME = "settings.json"
KEY_FILENAME = "settings.key"

DEFAULT_SETTINGS: dict[str, Any] = {
    "username": "",
    "password": "",
    "pin": "",
    "appearance": "System",
    "filter_relevant": True,
    "merge_slots": True,
    "show_password": False,
}

_IS_WINDOWS = sys.platform.startswith("win")
_IS_MACOS = sys.platform == "darwin"


def _root_from_env(variable: str, fallback: Path) -> Path:
    value = os.environ.get(variable)
    return Path(value).expanduser() if value else fallback


def config_dir() -> Path:
    """Directory containing the encrypted credentials and preferences."""
    home = Path.home()
    if _IS_WINDOWS:
        return _root_from_env("APPDATA", home / "AppData" / "Roaming") / APP_NAME
    if _IS_MACOS:
        return home / "Library" / "Application Support" / APP_NAME
    return _root_from_env("XDG_CONFIG_HOME", home / ".config") / LINUX_CONFIG_NAME


def data_dir() -> Path:
    """Directory for the simplified schedule and grade JSON files."""
    home = Path.home()
    if _IS_WINDOWS:
        return _root_from_env("LOCALAPPDATA", home / "AppData" / "Local") / APP_NAME
    if _IS_MACOS:
        return home / "Library" / "Application Support" / APP_NAME
    return _root_from_env("XDG_DATA_HOME", home / ".local" / "share") / LINUX_DATA_NAME


def download_dir() -> Path:
    """Directory for the raw JSON responses downloaded from the API."""
    if _IS_WINDOWS or _IS_MACOS:
        return Path(tempfile.gettempdir()) / APP_NAME
    # On Linux, keep downloads in /tmp as requested. gettempdir() can be
    # affected by environment variables, so use /tmp explicitly.
    return Path("/tmp") / LINUX_DATA_NAME


def settings_path() -> Path:
    return config_dir() / SETTINGS_FILENAME


def _key_path() -> Path:
    return config_dir() / KEY_FILENAME


def _restrict_permissions(path: Path) -> None:
    """Best-effort chmod so other users cannot read stored credentials."""
    try:
        path.chmod(0o600)
    except OSError:
        # Windows ACLs and some filesystems do not support POSIX modes.
        pass


def _fernet(create: bool) -> Fernet | None:
    key_path = _key_path()
    try:
        key = key_path.read_bytes()
    except FileNotFoundError:
        if not create:
            return None
        key_path.parent.mkdir(parents=True, exist_ok=True)
        key = Fernet.generate_key()
        key_path.write_bytes(key)
        _restrict_permissions(key_path)
    except OSError:
        return None
    try:
        return Fernet(key)
    except (TypeError, ValueError):
        return None


def _encrypt(value: str) -> str:
    if not value:
        return ""
    fernet = _fernet(create=True)
    if fernet is None:
        return ""
    return fernet.encrypt(value.encode("utf-8")).decode("ascii")


def _decrypt(value: Any) -> str:
    if not isinstance(value, str) or not value:
        return ""
    fernet = _fernet(create=False)
    if fernet is None:
        return ""
    try:
        return fernet.decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        # The key changed or the stored value is corrupt; ask for the details
        # again instead of failing to start the application.
        return ""


def load_settings() -> dict[str, Any]:
    """Load preferences and decrypt saved credentials.

    Missing or unreadable files simply yield the defaults, so a first run (or
    an old settings file from another version) does not prevent startup.
    """
    settings = dict(DEFAULT_SETTINGS)
    try:
        raw = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return settings
    if not isinstance(raw, dict):
        return settings

    for key, default in DEFAULT_SETTINGS.items():
        if key not in raw:
            continue
        value = raw[key]
        if key in ("password", "pin"):
            settings[key] = _decrypt(value)
        elif isinstance(default, bool):
            if isinstance(value, bool):
                settings[key] = value
        elif isinstance(default, str):
            if isinstance(value, str):
                settings[key] = value
    return settings


def save_settings(settings: Mapping[str, Any]) -> None:
    """Persist preferences and encrypted credentials atomically."""
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    payload = {key: settings.get(key, default) for key, default in DEFAULT_SETTINGS.items()}
    payload["password"] = _encrypt(str(settings.get("password") or ""))
    payload["pin"] = _encrypt(str(settings.get("pin") or ""))

    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    _restrict_permissions(temporary)
    temporary.replace(path)
    _restrict_permissions(path)
