"""Obtención del token del servicio web de Moodle (el mismo que usa la app móvil).

Tres caminos:

* Cuenta Google institucional (SanPabloMail): con la cookie ``MoodleSession`` de una
  sesión ya iniciada en el navegador se llama a ``admin/tool/mobile/launch.php``, que
  responde con una redirección ``moodlemobile://token=<base64>``.
* Enlace ``moodlemobile://token=...`` copiado a mano desde el navegador.
* Usuario y contraseña de Moodle (solo cuentas manuales) vía ``login/token.php``.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
import secrets
from urllib.parse import urlencode

import httpx

from . import __version__
from .config import SERVICE, normalize_base_url

USER_AGENT = f"ucsp-aula-virtual-mcp/{__version__}"
_TOKEN_RE = re.compile(r"^[A-Za-z0-9]{16,128}$")
_SESSION_RE = re.compile(r"^[A-Za-z0-9,\-]{8,256}$")
_REDIRECT_CODES = {301, 302, 303, 307, 308}


class AuthError(Exception):
    """Error al iniciar sesión; el mensaje está pensado para mostrarse al usuario."""


def new_passport() -> str:
    return secrets.token_hex(16)


def launch_url(base_url: str, passport: str) -> str:
    query = urlencode({"service": SERVICE, "passport": passport, "urlscheme": "moodlemobile"})
    return f"{normalize_base_url(base_url)}/admin/tool/mobile/launch.php?{query}"


def is_valid_token(token: str) -> bool:
    return bool(_TOKEN_RE.match(token or ""))


def decode_launch_token(value: str, base_url: str | None = None, passport: str | None = None) -> str:
    """Extrae el token de ``moodlemobile://token=<base64>`` (o del base64 suelto).

    El base64 contiene ``md5(wwwroot + passport):::token[:::privatetoken]``. Si se conocen
    la URL del sitio y el passport, se comprueba que el token venga de esa solicitud.
    """
    raw = (value or "").strip().strip("\"'")
    if "token=" in raw:
        raw = raw.split("token=", 1)[1]
    raw = re.split(r"[\s&#]", raw, maxsplit=1)[0]
    raw += "=" * (-len(raw) % 4)
    try:
        decoded = base64.b64decode(raw).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise AuthError("El enlace no contiene un token válido de Moodle.") from exc

    parts = decoded.split(":::")
    if len(parts) < 2 or not is_valid_token(parts[1]):
        raise AuthError("El enlace no contiene un token válido de Moodle.")
    site_id, token = parts[0], parts[1]

    if base_url and passport is not None:
        expected = hashlib.md5((normalize_base_url(base_url) + passport).encode("utf-8")).hexdigest()
        if site_id != expected:
            raise AuthError(
                "El token no corresponde a esta solicitud o a este sitio "
                f"({normalize_base_url(base_url)}). Vuelve a intentarlo desde el principio."
            )
    return token


def _clean_session_cookie(value: str) -> str:
    value = (value or "").strip().strip("\"'")
    # Acepta también "MoodleSession=abc" o una cabecera Cookie completa.
    match = re.search(r"MoodleSession=([^;\s]+)", value)
    if match:
        value = match.group(1)
    value = value.strip().strip(";").strip()
    if not _SESSION_RE.match(value):
        raise AuthError("Ese valor no parece una cookie MoodleSession válida.")
    return value


def _http_client(client: httpx.Client | None) -> tuple[httpx.Client, bool]:
    if client is not None:
        return client, False
    return httpx.Client(timeout=30.0, headers={"User-Agent": USER_AGENT}), True


def token_from_session_cookie(
    base_url: str, moodle_session: str, *, client: httpx.Client | None = None
) -> str:
    """Pide a Moodle un token usando una sesión ya abierta en el navegador."""
    base = normalize_base_url(base_url)
    cookie = _clean_session_cookie(moodle_session)
    passport = new_passport()
    http, owned = _http_client(client)
    try:
        resp = http.get(
            launch_url(base, passport),
            headers={"Cookie": f"MoodleSession={cookie}", "User-Agent": USER_AGENT},
            follow_redirects=False,
        )
    except httpx.HTTPError as exc:
        raise AuthError(f"No se pudo conectar con {base} ({exc.__class__.__name__}).") from exc
    finally:
        if owned:
            http.close()

    location = resp.headers.get("location", "")
    if "://token=" in location:
        return decode_launch_token(location, base, passport)
    if resp.status_code in _REDIRECT_CODES and "/login/" in location:
        raise AuthError(
            "Moodle no reconoció la sesión: la cookie expiró, se copió incompleta o no es la de "
            f"{base}. Entra de nuevo al aula virtual en el navegador y copia otra vez la cookie."
        )
    # Algunos navegadores/configuraciones reciben una página con el enlace en vez de una redirección.
    match = re.search(r"moodlemobile://token=[A-Za-z0-9+/=]+", resp.text or "")
    if match:
        return decode_launch_token(match.group(0), base, passport)
    raise AuthError(
        f"Respuesta inesperada de Moodle (HTTP {resp.status_code}). Prueba con otro método de login."
    )


def token_from_password(
    base_url: str, username: str, password: str, *, client: httpx.Client | None = None
) -> str:
    """Login con usuario y contraseña de Moodle (no sirve para cuentas que entran con Google)."""
    base = normalize_base_url(base_url)
    http, owned = _http_client(client)
    try:
        resp = http.post(
            f"{base}/login/token.php",
            data={"username": username, "password": password, "service": SERVICE},
        )
    except httpx.HTTPError as exc:
        raise AuthError(f"No se pudo conectar con {base} ({exc.__class__.__name__}).") from exc
    finally:
        if owned:
            http.close()

    try:
        data = resp.json()
    except ValueError as exc:
        raise AuthError(f"Respuesta inesperada de Moodle (HTTP {resp.status_code}).") from exc

    token = data.get("token") if isinstance(data, dict) else None
    if token and is_valid_token(token):
        return token
    code = data.get("errorcode") if isinstance(data, dict) else None
    if code == "invalidlogin":
        raise AuthError(
            "Usuario o contraseña incorrectos. Si entras al aula virtual con el botón "
            "SanPabloMail (Google), tu cuenta no tiene contraseña de Moodle: usa el método 'google'."
        )
    message = data.get("error") if isinstance(data, dict) else None
    raise AuthError(f"Moodle rechazó el inicio de sesión: {message or 'error desconocido'} ({code}).")
