"""Configuración: URL del Moodle, dónde se guarda el token y carpeta de descargas."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

DEFAULT_BASE_URL = "https://virtual.ucsp.edu.pe"
SERVICE = "moodle_mobile_app"
APP_NAME = "ucsp-mcp"

# Variables de entorno reconocidas.
ENV_URL = "UCSP_MOODLE_URL"
ENV_TOKEN = "UCSP_MOODLE_TOKEN"
ENV_USERNAME = "UCSP_MOODLE_USERNAME"
ENV_PASSWORD = "UCSP_MOODLE_PASSWORD"
ENV_DOWNLOAD_DIR = "UCSP_DOWNLOAD_DIR"
ENV_CONFIG_DIR = "UCSP_MCP_CONFIG_DIR"


def normalize_base_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def base_url_from_env() -> str | None:
    value = os.environ.get(ENV_URL, "").strip()
    return normalize_base_url(value) if value else None


def config_dir() -> Path:
    override = os.environ.get(ENV_CONFIG_DIR)
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_NAME
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / APP_NAME


def config_file() -> Path:
    return config_dir() / "config.json"


@dataclass
class StoredSession:
    base_url: str
    token: str
    fullname: str | None = None
    username: str | None = None


def load_session() -> StoredSession | None:
    try:
        data = json.loads(config_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("token"):
        return None
    return StoredSession(
        base_url=normalize_base_url(data.get("base_url") or DEFAULT_BASE_URL),
        token=str(data["token"]),
        fullname=data.get("fullname"),
        username=data.get("username"),
    )


def save_session(session: StoredSession) -> Path:
    """Guarda el token en un archivo que solo tu usuario puede leer."""
    path = config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(asdict(session), indent=2, ensure_ascii=False)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(payload)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def delete_session() -> bool:
    try:
        config_file().unlink()
    except FileNotFoundError:
        return False
    return True


def download_dir() -> Path:
    override = os.environ.get(ENV_DOWNLOAD_DIR)
    if override:
        return Path(override).expanduser()
    home = Path.home()
    for name in ("Descargas", "Downloads"):
        if (home / name).is_dir():
            return home / name / "UCSP"
    return home / "Downloads" / "UCSP"
