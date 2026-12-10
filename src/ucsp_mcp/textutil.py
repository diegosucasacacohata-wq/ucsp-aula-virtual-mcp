"""Utilidades de formato: HTML a texto, fechas en hora de Perú, tamaños, nombres de archivo."""

from __future__ import annotations

import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Any

# Perú no usa horario de verano: UTC-5 todo el año.
PERU_TZ = timezone(timedelta(hours=-5), "PET")
_DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

_BLOCK_TAGS = {
    "p", "div", "section", "article", "header", "footer", "blockquote", "pre", "table",
    "tr", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "dl", "dt", "dd",
}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0
        self._links: list[tuple[str | None, int]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "br":
            self.parts.append("\n")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in ("td", "th"):
            self.parts.append(" | ")
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")
        elif tag == "a":
            self._links.append((dict(attrs).get("href"), len(self.parts)))
        elif tag == "img":
            alt = dict(attrs).get("alt")
            if alt:
                self.parts.append(f"[imagen: {alt}]")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag == "a" and self._links:
            href, start = self._links.pop()
            label = "".join(self.parts[start:]).strip()
            if href and href.startswith(("http://", "https://", "mailto:")) and href != label:
                self.parts.append(f" <{href}>")
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str | None, limit: int | None = None) -> str:
    if html is None or html == "":
        return ""
    if not isinstance(html, str):
        html = str(html)
    parser = _TextExtractor()
    try:
        parser.feed(html)
        parser.close()
        text = "".join(parser.parts)
    except Exception:  # HTML muy roto: mejor devolver algo que fallar.
        text = re.sub(r"<[^>]+>", " ", html)
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return truncate(text, limit)


def truncate(text: str, limit: int | None) -> str:
    if limit and len(text) > limit:
        return text[:limit].rstrip() + " […]"
    return text


def fmt_ts(ts: Any) -> str | None:
    """Timestamp Unix -> '2026-12-14 23:59 (lunes)' en hora de Perú."""
    try:
        value = int(ts)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    dt = datetime.fromtimestamp(value, PERU_TZ)
    return f"{dt:%Y-%m-%d %H:%M} ({_DIAS[dt.weekday()]})"


def fmt_date(ts: Any) -> str | None:
    try:
        value = int(ts)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    return f"{datetime.fromtimestamp(value, PERU_TZ):%Y-%m-%d}"


def relative(ts: Any, now: float | None = None) -> str | None:
    """'en 2 días 3 h' / 'hace 5 h' respecto de ahora."""
    try:
        value = int(ts)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    delta = value - int(now if now is not None else time.time())
    future = delta >= 0
    seconds = abs(delta)
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days:
        text = f"{days} día{'s' if days != 1 else ''}" + (f" {hours} h" if hours else "")
    elif hours:
        text = f"{hours} h" + (f" {minutes} min" if minutes else "")
    else:
        text = f"{minutes} min"
    return f"en {text}" if future else f"hace {text}"


def human_size(size: Any) -> str | None:
    try:
        value = float(size)
    except (TypeError, ValueError):
        return None
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return None


def compact(data: dict[str, Any]) -> dict[str, Any]:
    """Quita claves vacías (None, '', [], {}) para no gastar contexto."""
    return {k: v for k, v in data.items() if v not in (None, "", [], {})}


def fold(text: str) -> str:
    """Minúsculas y sin tildes, para búsquedas."""
    normalized = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in normalized if not unicodedata.combining(c)).casefold()


_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_filename(name: str, default: str = "archivo") -> str:
    name = (name or "").replace("\\", "/").split("/")[-1]
    name = _FORBIDDEN.sub("_", name).strip(" .")
    if not name or name in (".", ".."):
        name = default
    if len(name) > 180:
        stem, dot, ext = name.rpartition(".")
        name = (stem[:170] + dot + ext) if dot and len(ext) <= 8 else name[:180]
    return name
