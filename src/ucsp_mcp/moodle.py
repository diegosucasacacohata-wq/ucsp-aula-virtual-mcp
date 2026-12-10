"""Cliente asíncrono mínimo para la API REST de servicios web de Moodle."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

import httpx

from .auth import USER_AGENT
from .config import normalize_base_url

MAX_DOWNLOAD_BYTES = 150 * 1024 * 1024

_RELOGIN = "Ejecuta `ucsp-mcp login` en una terminal para volver a conectarte."
_FRIENDLY_ERRORS = {
    "invalidtoken": "La sesión del aula virtual expiró o el token no es válido. " + _RELOGIN,
    "accessexception": "El aula virtual no permite esta consulta con tu cuenta (accessexception).",
    "servicenotavailable": "El servicio web de la app móvil no está disponible en este Moodle.",
    "usernotfullysetup": "Tu perfil de Moodle está incompleto: entra al aula virtual en el navegador y complétalo.",
    "sitepolicynotagreed": "Debes aceptar la política del sitio en el aula virtual (entra con el navegador) y reintentar.",
    "requireloginerror": "Moodle pide volver a iniciar sesión. " + _RELOGIN,
}


class MoodleError(Exception):
    def __init__(self, message: str, errorcode: str | None = None) -> None:
        super().__init__(message)
        self.errorcode = errorcode


def flatten_params(params: dict[str, Any], prefix: str = "") -> dict[str, str]:
    """Convierte dicts/listas anidados a la sintaxis de Moodle: ``courseids[0]=5``."""
    out: dict[str, str] = {}
    items = params.items() if isinstance(params, dict) else enumerate(params)
    for key, value in items:
        name = f"{prefix}[{key}]" if prefix else str(key)
        if value is None:
            continue
        if isinstance(value, (dict, list, tuple)):
            out.update(flatten_params(value, name))  # type: ignore[arg-type]
        elif isinstance(value, bool):
            out[name] = "1" if value else "0"
        else:
            out[name] = str(value)
    return out


def _filename_from_headers(headers: httpx.Headers, url: str) -> str:
    disposition = headers.get("content-disposition", "")
    match = re.search(r"filename\*\s*=\s*[^']*''([^;]+)", disposition, re.IGNORECASE)
    if match:
        return unquote(match.group(1).strip().strip('"'))
    match = re.search(r'filename\s*=\s*"?([^";]+)"?', disposition, re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return unquote(urlsplit(url).path.rstrip("/").split("/")[-1])


class MoodleClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = normalize_base_url(base_url)
        self._token = token
        self._http = httpx.AsyncClient(
            timeout=timeout,
            headers={"User-Agent": USER_AGENT},
            transport=transport,
            follow_redirects=True,
        )
        self._site_info: dict[str, Any] | None = None

    async def aclose(self) -> None:
        await self._http.aclose()

    async def call(self, function: str, **params: Any) -> Any:
        data = {
            "wstoken": self._token,
            "wsfunction": function,
            "moodlewsrestformat": "json",
            **flatten_params(params),
        }
        try:
            resp = await self._http.post(f"{self.base_url}/webservice/rest/server.php", data=data)
        except httpx.TimeoutException as exc:
            raise MoodleError("El aula virtual tardó demasiado en responder. Inténtalo de nuevo.") from exc
        except httpx.HTTPError as exc:
            raise MoodleError(
                f"No se pudo conectar con el aula virtual ({self.base_url}): {exc.__class__.__name__}."
            ) from exc
        if resp.status_code >= 400:
            raise MoodleError(f"El aula virtual respondió con un error HTTP {resp.status_code}.")
        try:
            result = resp.json()
        except ValueError as exc:
            raise MoodleError("El aula virtual devolvió una respuesta que no es JSON.") from exc
        if isinstance(result, dict) and "exception" in result:
            code = result.get("errorcode")
            message = result.get("message") or "error desconocido"
            friendly = _FRIENDLY_ERRORS.get(code or "")
            if not friendly:
                friendly = f"Moodle devolvió un error en {function}: {message}" + (f" ({code})" if code else "")
            raise MoodleError(friendly, code)
        return result

    async def site_info(self) -> dict[str, Any]:
        if self._site_info is None:
            self._site_info = await self.call("core_webservice_get_site_info")
        return self._site_info

    async def user_id(self) -> int:
        return int((await self.site_info())["userid"])

    def authenticated_file_url(self, url: str) -> str:
        """Devuelve la URL de descarga con el token, solo si apunta a este Moodle."""
        parts = urlsplit(url.strip())
        base = urlsplit(self.base_url)
        if parts.scheme not in ("http", "https") or parts.netloc.lower() != base.netloc.lower():
            raise MoodleError(
                f"Solo se pueden descargar archivos de {self.base_url} (la URL indicada es de otro sitio)."
            )
        path = parts.path
        if "/webservice/pluginfile.php/" not in path:
            if "/pluginfile.php/" not in path:
                raise MoodleError(
                    "Esa URL no es un archivo del aula virtual (debe contener pluginfile.php). "
                    "Usa las URLs de archivo que devuelven las otras herramientas."
                )
            path = path.replace("/pluginfile.php/", "/webservice/pluginfile.php/", 1)
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "token"]
        query.append(("token", self._token))
        return urlunsplit((base.scheme, base.netloc, path, urlencode(query), ""))

    async def download(self, url: str) -> tuple[bytes, str, str]:
        """Descarga un archivo. Devuelve (contenido, nombre_de_archivo, content_type)."""
        file_url = self.authenticated_file_url(url)
        chunks: list[bytes] = []
        total = 0
        try:
            async with self._http.stream("GET", file_url) as resp:
                if resp.status_code >= 400:
                    raise MoodleError(f"No se pudo descargar el archivo (HTTP {resp.status_code}).")
                content_type = resp.headers.get("content-type", "application/octet-stream")
                filename = _filename_from_headers(resp.headers, url)
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_DOWNLOAD_BYTES:
                        raise MoodleError("El archivo es demasiado grande (más de 150 MB).")
                    chunks.append(chunk)
        except httpx.TimeoutException as exc:
            raise MoodleError("La descarga tardó demasiado. Inténtalo de nuevo.") from exc
        except httpx.HTTPError as exc:
            # Sin incluir la URL: lleva el token.
            raise MoodleError(f"No se pudo descargar el archivo ({exc.__class__.__name__}).") from exc

        body = b"".join(chunks)
        if "json" in content_type and body[:1] == b"{":
            try:
                err = json.loads(body)
            except ValueError:
                err = None
            if isinstance(err, dict) and ("errorcode" in err or "exception" in err):
                code = err.get("errorcode")
                friendly = _FRIENDLY_ERRORS.get(code or "")
                detail = err.get("error") or err.get("message")
                raise MoodleError(friendly or f"Moodle no entregó el archivo: {detail} ({code}).", code)
        return body, filename, content_type
