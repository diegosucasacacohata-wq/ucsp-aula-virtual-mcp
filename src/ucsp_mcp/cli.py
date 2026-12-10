"""Línea de comandos: `ucsp-mcp` (servidor MCP), `ucsp-mcp login`, `ucsp-mcp estado`, `ucsp-mcp logout`."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys
import textwrap
import webbrowser
from pathlib import Path

from . import __version__
from .auth import (
    AuthError,
    decode_launch_token,
    is_valid_token,
    launch_url,
    new_passport,
    token_from_password,
    token_from_session_cookie,
)
from .config import (
    DEFAULT_BASE_URL,
    ENV_TOKEN,
    StoredSession,
    base_url_from_env,
    config_file,
    delete_session,
    load_session,
    normalize_base_url,
    save_session,
)
from .moodle import MoodleClient, MoodleError

REPO = "git+https://github.com/diegosucasacacohata-wq/ucsp-aula-virtual-mcp"


def claude_add_command() -> str:
    """Comando para registrar el servidor en Claude Code según cómo esté instalado."""
    root = Path(__file__).resolve().parents[2]
    if (root / "pyproject.toml").is_file():
        return f'claude mcp add ucsp --scope user -- uv run --directory "{root}" ucsp-mcp'
    return f"claude mcp add ucsp --scope user -- uvx --from {REPO} ucsp-mcp"


def _print(text: str = "") -> None:
    print(textwrap.dedent(text).strip("\n"))


def _ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def _yes(prompt: str, default: bool = True) -> bool:
    answer = _ask(prompt).lower()
    if not answer:
        return default
    return answer[0] in ("s", "y")


async def _site_info(base_url: str, token: str) -> dict:
    client = MoodleClient(base_url, token)
    try:
        return await client.site_info()
    finally:
        await client.aclose()


def _login_google(base: str) -> str:
    _print(
        f"""
        Inicio de sesión con tu cuenta SanPabloMail (Google)
        ----------------------------------------------------
        1. Abre {base} en tu navegador e inicia sesión con el botón "SanPabloMail".
        2. Ya dentro del aula virtual, abre las herramientas de desarrollador (tecla F12):
             - Chrome / Edge: pestaña "Application" (Aplicación) > Cookies > {base}
             - Firefox: pestaña "Storage" (Almacenamiento) > Cookies > {base}
        3. Copia el valor ("Value") de la cookie llamada  MoodleSession  y pégalo aquí.
           Es como una contraseña temporal: no la compartas con nadie.
        """
    )
    if _yes("\n¿Abrir el aula virtual en tu navegador ahora? [S/n] "):
        webbrowser.open(f"{base}/login/index.php")
    print("\n(Al pegar no se verá nada. En Windows, si Ctrl+V no funciona, usa clic derecho.)")
    cookie = getpass.getpass("Pega el valor de MoodleSession y pulsa Enter: ")
    if not cookie.strip():
        raise AuthError("No se pegó ningún valor.")
    print(f"Recibido ({len(cookie.strip())} caracteres). Pidiendo el token a Moodle...")
    return token_from_session_cookie(base, cookie)


def _login_link(base: str) -> str:
    passport = new_passport()
    url = launch_url(base, passport)
    _print(
        f"""
        Inicio de sesión copiando el enlace de la app
        ---------------------------------------------
        1. Inicia sesión en {base} en tu navegador (con SanPabloMail o tu usuario).
        2. En esa pestaña abre las herramientas de desarrollador (F12) > pestaña "Network" (Red).
        3. En la MISMA pestaña, abre esta dirección:

           {url}

        4. En la lista de "Network" aparecerá "launch.php" con estado 303. Haz clic en ella y, en
           "Response Headers", copia el valor de "location" (empieza con moodlemobile://token=).
        """
    )
    value = _ask("\nPega aquí el enlace moodlemobile://token=... : ")
    return decode_launch_token(value, base, passport)


def _login_password(base: str) -> str:
    _print(
        """
        Inicio de sesión con usuario y contraseña de Moodle
        ---------------------------------------------------
        Solo funciona si tu cuenta tiene contraseña propia del aula virtual.
        Si entras con el botón SanPabloMail (Google), usa el método 'google'.
        """
    )
    username = _ask("Usuario: ")
    password = getpass.getpass("Contraseña (no se verá): ")
    return token_from_password(base, username, password)


def _login_token(base: str) -> str:
    token = getpass.getpass("Pega tu token del servicio móvil de Moodle (no se verá): ").strip()
    if not is_valid_token(token):
        raise AuthError("Ese texto no parece un token de Moodle.")
    return token


METHODS = {
    "google": ("Cuenta SanPabloMail / Google (recomendado)", _login_google),
    "enlace": ("Copiando el enlace moodlemobile:// desde el navegador", _login_link),
    "contrasena": ("Usuario y contraseña de Moodle (solo cuentas manuales)", _login_password),
    "token": ("Ya tengo un token", _login_token),
}


def cmd_login(args: argparse.Namespace) -> int:
    base = normalize_base_url(args.url or base_url_from_env() or DEFAULT_BASE_URL)
    method = args.metodo
    if not method:
        print(f"Conectar Claude Code con el aula virtual: {base}\n")
        keys = list(METHODS)
        for i, key in enumerate(keys, 1):
            print(f"  {i}. {METHODS[key][0]}")
        choice = _ask("\nElige un método [1]: ") or "1"
        if not choice.isdigit() or not 1 <= int(choice) <= len(keys):
            print("Opción no válida.", file=sys.stderr)
            return 2
        method = keys[int(choice) - 1]
    print()
    try:
        token = METHODS[method][1](base)
        info = asyncio.run(_site_info(base, token))
    except AuthError as exc:
        print(f"\nNo se pudo iniciar sesión: {exc}", file=sys.stderr)
        return 1
    except MoodleError as exc:
        print(f"\nSe obtuvo un token pero Moodle no lo aceptó: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCancelado.", file=sys.stderr)
        return 130

    path = save_session(
        StoredSession(base_url=base, token=token, fullname=info.get("fullname"), username=info.get("username"))
    )
    _print(
        f"""

        Listo. Conectado como {info.get('fullname')} ({info.get('username')}) en "{info.get('sitename')}".
        Token guardado en: {path}

        Si aún no agregaste el servidor a Claude Code, ejecuta:
        """
    )
    print(f"  {claude_add_command()}")
    return 0


def cmd_estado(_: argparse.Namespace) -> int:
    env_token = os.environ.get(ENV_TOKEN, "").strip()
    stored = load_session()
    if env_token:
        base, token, origin = base_url_from_env() or DEFAULT_BASE_URL, env_token, f"variable {ENV_TOKEN}"
    elif stored:
        base, token, origin = stored.base_url, stored.token, str(config_file())
    else:
        print("No hay sesión guardada. Ejecuta: ucsp-mcp login")
        return 1
    print(f"Sitio: {base}\nToken: {origin}")
    try:
        info = asyncio.run(_site_info(base, token))
    except MoodleError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"Conectado como {info.get('fullname')} ({info.get('username')}) - Moodle {info.get('release')}")
    return 0


def cmd_logout(_: argparse.Namespace) -> int:
    if delete_session():
        print(f"Token borrado de {config_file()}.")
    else:
        print("No había ningún token guardado.")
    return 0


def main(argv: list[str] | None = None) -> int:
    # En Windows algunas consolas no usan UTF-8: que las tildes no rompan la salida.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(
        prog="ucsp-mcp",
        description="Servidor MCP (no oficial) del Aula Virtual UCSP para Claude Code.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="cmd", metavar="{serve,login,estado,logout}")
    sub.add_parser("serve", help="Inicia el servidor MCP por stdio (es lo que ejecuta Claude Code).")
    p_login = sub.add_parser("login", help="Conecta tu cuenta del aula virtual y guarda el token.")
    p_login.add_argument("--metodo", choices=list(METHODS), help="Método de inicio de sesión.")
    p_login.add_argument("--url", help=f"URL del Moodle (por defecto {DEFAULT_BASE_URL}).")
    sub.add_parser("estado", help="Comprueba que el token guardado funciona.")
    sub.add_parser("logout", help="Borra el token guardado en esta computadora.")
    args = parser.parse_args(argv)

    if args.cmd in (None, "serve"):
        from .server import run

        run()
        return 0
    return {"login": cmd_login, "estado": cmd_estado, "logout": cmd_logout}[args.cmd](args)
