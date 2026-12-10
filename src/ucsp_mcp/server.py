"""Servidor MCP: herramientas de solo lectura sobre el Aula Virtual Moodle de la UCSP."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any, Iterator, Literal

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import __version__
from .auth import AuthError, token_from_password
from .config import (
    DEFAULT_BASE_URL,
    ENV_PASSWORD,
    ENV_TOKEN,
    ENV_USERNAME,
    base_url_from_env,
    download_dir,
    load_session,
)
from .moodle import MoodleClient, MoodleError
from .textutil import compact, fmt_date, fmt_ts, fold, html_to_text, human_size, relative, safe_filename, truncate

log = logging.getLogger("ucsp_mcp")

INSTRUCTIONS = """\
Acceso de solo lectura al Aula Virtual (Moodle) de la Universidad Católica San Pablo (UCSP), \
sitio virtual.ucsp.edu.pe, con la cuenta del propio estudiante.
- Empieza con `listar_cursos` para obtener los id de curso que piden las demás herramientas.
- Para "¿qué tengo pendiente?" usa `proximas_entregas`; para notas, `ver_calificaciones`.
- Todas las fechas están en hora de Perú (UTC-5).
- Para leer un PDF, documento o página del curso, usa `descargar_archivo` con la URL del archivo \
y después lee el archivo local que devuelve.
- Si una herramienta dice que la sesión expiró, pide al usuario que ejecute `ucsp-mcp login` en su terminal.
"""

mcp: MCPServer = MCPServer(
    name="ucsp-aula-virtual",
    title="Aula Virtual UCSP",
    instructions=INSTRUCTIONS,
    version=__version__,
    log_level="WARNING",
)

# httpx registra cada URL en nivel INFO; las de descarga llevan el token: nunca deben ir al log.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)

NOT_LOGGED_IN = (
    "No hay una sesión del aula virtual configurada. Pide al usuario que, en una terminal y dentro de la "
    "carpeta del proyecto ucsp-aula-virtual-mcp, ejecute `uv run ucsp-mcp login`; después vuelve a intentarlo."
)

TIPOS = {
    "assign": "tarea",
    "resource": "archivo",
    "url": "enlace",
    "page": "página",
    "folder": "carpeta",
    "forum": "foro",
    "quiz": "cuestionario",
    "label": "texto/etiqueta",
    "book": "libro",
    "lti": "herramienta externa",
    "choice": "consulta",
    "feedback": "encuesta",
    "survey": "encuesta",
    "workshop": "taller",
    "glossary": "glosario",
    "wiki": "wiki",
    "lesson": "lección",
    "h5pactivity": "H5P",
    "scorm": "SCORM",
    "data": "base de datos",
    "chat": "chat",
    "bigbluebuttonbn": "videoconferencia",
    "zoom": "Zoom",
    "attendance": "asistencia",
    "subsection": "subsección",
}

ESTADOS_ENTREGA = {
    "new": "sin entregar",
    "draft": "borrador (aún no enviado para calificar)",
    "submitted": "enviada para calificar",
    "reopened": "reabierta",
}

ESTADOS_CALIFICACION = {
    "notgraded": "sin calificar",
    "graded": "calificada",
    "notmarked": "sin calificar",
    "inmarking": "en revisión",
    "readyforreview": "lista para revisión",
    "inreview": "en revisión",
    "readyforrelease": "calificada, pendiente de publicar",
    "released": "calificada",
}

TIPOS_FORO = {
    "news": "avisos",
    "general": "foro general",
    "qanda": "preguntas y respuestas",
    "single": "debate sencillo",
    "eachuser": "cada persona plantea un tema",
    "blog": "foro tipo blog",
    "social": "foro social",
}

# --------------------------------------------------------------------------------------
# Cliente compartido
# --------------------------------------------------------------------------------------

_client: MoodleClient | None = None
_client_lock = asyncio.Lock()


def set_client(client: MoodleClient | None) -> None:
    """Para pruebas: inyecta un cliente ya construido."""
    global _client
    _client = client


async def _create_client() -> MoodleClient:
    env_url = base_url_from_env()
    env_token = os.environ.get(ENV_TOKEN, "").strip()
    if env_token:
        return MoodleClient(env_url or DEFAULT_BASE_URL, env_token)

    stored = load_session()
    if stored and (env_url is None or env_url == stored.base_url):
        return MoodleClient(stored.base_url, stored.token)

    username = os.environ.get(ENV_USERNAME, "").strip()
    password = os.environ.get(ENV_PASSWORD, "")
    if username and password:
        base = env_url or DEFAULT_BASE_URL
        try:
            token = await anyio.to_thread.run_sync(token_from_password, base, username, password)
        except AuthError as exc:
            raise ToolError(str(exc)) from exc
        return MoodleClient(base, token)

    raise ToolError(NOT_LOGGED_IN)


async def get_client() -> MoodleClient:
    global _client
    if _client is None:
        async with _client_lock:
            if _client is None:
                _client = await _create_client()
    return _client


@contextmanager
def _moodle_errors() -> Iterator[None]:
    try:
        yield
    except MoodleError as exc:
        if exc.errorcode == "invalidtoken":
            # Así, tras un nuevo `ucsp-mcp login`, la siguiente llamada lee el token nuevo.
            set_client(None)
        raise ToolError(str(exc)) from exc


async def _call(function: str, **params: Any) -> Any:
    client = await get_client()
    with _moodle_errors():
        return await client.call(function, **params)


async def _user_id() -> int:
    client = await get_client()
    with _moodle_errors():
        return await client.user_id()


async def _enrolled_courses() -> list[dict[str, Any]]:
    return await _call("core_enrol_get_users_courses", userid=await _user_id()) or []


async def _current_course_ids() -> list[int]:
    """Cursos en curso; si Moodle no lo distingue, todos los visibles."""
    try:
        data = await _call(
            "core_course_get_enrolled_courses_by_timeline_classification", classification="inprogress"
        )
        ids = [int(c["id"]) for c in data.get("courses", [])]
        if ids:
            return ids
    except ToolError:
        pass
    return [int(c["id"]) for c in await _enrolled_courses() if not c.get("hidden")]


async def _course_names() -> dict[int, str]:
    return {int(c["id"]): c.get("fullname") or c.get("shortname") or str(c["id"]) for c in await _enrolled_courses()}


async def _gather_limited(coros: list[Any], limit: int = 5) -> list[Any]:
    semaphore = asyncio.Semaphore(limit)

    async def run(coro: Any) -> Any:
        async with semaphore:
            return await coro

    return await asyncio.gather(*(run(c) for c in coros), return_exceptions=True)


def _file_entry(f: dict[str, Any]) -> dict[str, Any]:
    return compact(
        {
            "nombre": f.get("filename"),
            "url": f.get("fileurl") or f.get("url"),
            "tamano": human_size(f.get("filesize")),
            "tipo": f.get("mimetype"),
        }
    )


def _plugin_files(plugin: dict[str, Any]) -> list[dict[str, Any]]:
    return [_file_entry(f) for area in plugin.get("fileareas") or [] for f in area.get("files") or []]


def _plugin_text(plugin: dict[str, Any], limit: int) -> str:
    return "\n\n".join(
        t for t in (html_to_text(field.get("text"), limit) for field in plugin.get("editorfields") or []) if t
    )


def _module_entry(m: dict[str, Any], base_url: str, with_description: bool) -> dict[str, Any]:
    modname = m.get("modname")
    files: list[dict[str, Any]] = []
    link = None
    for c in m.get("contents") or []:
        if c.get("type") == "file":
            files.append(_file_entry(c))
        elif c.get("type") == "url" and c.get("fileurl"):
            link = c["fileurl"]
    completion = (m.get("completiondata") or {}).get("state")
    entry = {
        "id_modulo": m.get("id"),
        "id_instancia": m.get("instance"),
        "nombre": m.get("name"),
        "tipo": TIPOS.get(modname or "", modname),
        "url": m.get("url") or (f"{base_url}/mod/{modname}/view.php?id={m.get('id')}" if modname else None),
        "enlace_externo": link,
        "descripcion": html_to_text(m.get("description"), 1500) if with_description else None,
        "fechas": [
            f"{d.get('label', '').rstrip(':')}: {fmt_ts(d.get('timestamp'))}" for d in m.get("dates") or []
        ],
        "archivos": files,
        "completado": (completion in (1, 2)) if completion is not None else None,
    }
    if m.get("uservisible") is False:
        entry["disponible"] = False
        entry["restriccion"] = html_to_text(m.get("availabilityinfo"), 500) or "no disponible"
    return compact(entry)


# --------------------------------------------------------------------------------------
# Herramientas
# --------------------------------------------------------------------------------------


@mcp.tool(annotations=READ_ONLY)
async def ver_perfil() -> dict[str, Any]:
    """Muestra con qué cuenta está conectado el aula virtual: nombre, usuario, sitio y versión de Moodle."""
    client = await get_client()
    with _moodle_errors():
        info = await client.site_info()
    return compact(
        {
            "nombre": info.get("fullname"),
            "usuario": info.get("username"),
            "id_usuario": info.get("userid"),
            "sitio": info.get("sitename"),
            "url": info.get("siteurl"),
            "version_moodle": info.get("release"),
            "idioma": info.get("lang"),
        }
    )


@mcp.tool(annotations=READ_ONLY)
async def listar_cursos(
    filtro: Annotated[
        Literal["en_curso", "pasados", "futuros", "todos"],
        Field(description="Qué cursos listar. 'en_curso' son los del ciclo actual."),
    ] = "en_curso",
) -> dict[str, Any]:
    """Lista los cursos en los que estás matriculado, con su id (lo necesitan las demás herramientas)."""
    client = await get_client()
    classification = {"en_curso": "inprogress", "pasados": "past", "futuros": "future", "todos": "all"}[filtro]
    try:
        data = await _call(
            "core_course_get_enrolled_courses_by_timeline_classification", classification=classification
        )
        courses = data.get("courses", [])
    except ToolError:
        # Moodle sin esa función en el servicio móvil: se usa la lista simple de matrículas.
        courses = await _enrolled_courses()
    result = []
    for c in courses:
        has_progress = c.get("hasprogress", c.get("progress") is not None)
        result.append(
            compact(
                {
                    "id": c.get("id"),
                    "nombre": c.get("fullname") or c.get("displayname"),
                    "codigo": c.get("shortname"),
                    "categoria": c.get("coursecategory"),
                    "inicio": fmt_date(c.get("startdate")),
                    "fin": fmt_date(c.get("enddate")),
                    "progreso": f"{c['progress']:.0f}%" if has_progress and c.get("progress") is not None else None,
                    "url": c.get("viewurl") or f"{client.base_url}/course/view.php?id={c.get('id')}",
                }
            )
        )
    result.sort(key=lambda c: fold(c.get("nombre") or ""))
    note = None
    if not result and filtro == "en_curso":
        note = "No hay cursos marcados como 'en curso'. Prueba con filtro='todos'."
    return compact({"filtro": filtro, "total": len(result), "cursos": result, "nota": note})


@mcp.tool(annotations=READ_ONLY)
async def ver_contenido_curso(
    curso_id: Annotated[int, Field(description="Id del curso (de listar_cursos).")],
    seccion: Annotated[
        int | None, Field(description="Número de sección/semana para ver solo esa (0 = sección general).")
    ] = None,
    incluir_descripciones: Annotated[
        bool, Field(description="Incluir el texto de descripción de cada actividad.")
    ] = True,
) -> dict[str, Any]:
    """Muestra las secciones/semanas de un curso con sus actividades y materiales (archivos, enlaces,
    tareas, foros, cuestionarios...), incluidas las URLs de los archivos para `descargar_archivo`."""
    client = await get_client()
    sections = await _call("core_course_get_contents", courseid=curso_id)
    out = []
    for s in sections or []:
        if seccion is not None and s.get("section") != seccion:
            continue
        modules = [_module_entry(m, client.base_url, incluir_descripciones) for m in s.get("modules") or []]
        out.append(
            compact(
                {
                    "seccion": s.get("section"),
                    "nombre": s.get("name"),
                    "resumen": html_to_text(s.get("summary"), 1500),
                    "oculta": True if s.get("uservisible") is False else None,
                    "actividades": modules,
                }
            )
        )
    if seccion is not None and not out:
        raise ToolError(f"El curso {curso_id} no tiene la sección {seccion}.")
    return {"curso_id": curso_id, "secciones": out}


@mcp.tool(annotations=READ_ONLY)
async def proximas_entregas(
    dias: Annotated[int, Field(ge=1, le=120, description="Cuántos días hacia adelante mirar.")] = 14,
    curso_id: Annotated[int | None, Field(description="Limitar a un curso (opcional).")] = None,
    incluir_vencidas_dias: Annotated[
        int, Field(ge=0, le=60, description="Incluir también pendientes vencidos de los últimos N días.")
    ] = 0,
) -> dict[str, Any]:
    """Lista lo que tienes pendiente (la 'línea de tiempo' de Moodle): tareas por entregar,
    cuestionarios por rendir, etc., ordenado por fecha límite. Lo ya entregado no aparece."""
    now = int(time.time())
    params = {
        "timesortfrom": now - incluir_vencidas_dias * 86400,
        "timesortto": now + dias * 86400,
        "limitnum": 50,
    }
    if curso_id is not None:
        data = await _call("core_calendar_get_action_events_by_course", courseid=curso_id, **params)
    else:
        data = await _call("core_calendar_get_action_events_by_timesort", limittononsuspendedevents=True, **params)
    events = sorted(data.get("events", []), key=lambda e: e.get("timesort") or 0)
    items = []
    for e in events:
        course = e.get("course") or {}
        action = e.get("action") or {}
        ts = e.get("timesort") or e.get("timestart")
        items.append(
            compact(
                {
                    "nombre": e.get("name"),
                    "curso": course.get("fullname"),
                    "curso_id": course.get("id"),
                    "tipo": TIPOS.get(e.get("modulename") or "", e.get("modulename")),
                    "fecha_limite": fmt_ts(ts),
                    "tiempo": relative(ts, now),
                    "vencida": bool(e.get("overdue")) or (ts is not None and ts < now) or None,
                    "accion": action.get("name"),
                    "url": e.get("url") or action.get("url"),
                    "id_instancia": e.get("instance"),
                }
            )
        )
    return {"desde": fmt_ts(params["timesortfrom"]), "hasta": fmt_ts(params["timesortto"]), "total": len(items), "pendientes": items}


@mcp.tool(annotations=READ_ONLY)
async def ver_calendario(
    dias: Annotated[int, Field(ge=1, le=120, description="Cuántos días hacia adelante mirar.")] = 14,
    curso_id: Annotated[int | None, Field(description="Limitar a un curso (opcional).")] = None,
) -> dict[str, Any]:
    """Muestra los eventos del calendario del aula virtual (exámenes, clases, fechas de cursos,
    eventos personales y del sitio) en los próximos días."""
    now = int(time.time())
    names = await _course_names()
    course_ids = [curso_id] if curso_id is not None else list(names)
    data = await _call(
        "core_calendar_get_calendar_events",
        events={"courseids": course_ids},
        options={"userevents": True, "siteevents": True, "timestart": now, "timeend": now + dias * 86400},
    )
    items = []
    for e in sorted(data.get("events", []), key=lambda e: e.get("timestart") or 0):
        duration = int(e.get("timeduration") or 0)
        items.append(
            compact(
                {
                    "nombre": e.get("name"),
                    "curso": names.get(int(e.get("courseid") or 0)),
                    "tipo_evento": e.get("eventtype"),
                    "actividad": TIPOS.get(e.get("modulename") or "", e.get("modulename")),
                    "inicio": fmt_ts(e.get("timestart")),
                    "tiempo": relative(e.get("timestart"), now),
                    "duracion_min": duration // 60 if duration else None,
                    "lugar": e.get("location"),
                    "descripcion": html_to_text(e.get("description"), 600),
                }
            )
        )
    return {"total": len(items), "eventos": items}


@mcp.tool(annotations=READ_ONLY)
async def listar_tareas(
    curso_id: Annotated[int | None, Field(description="Id del curso. Si se omite, todos los cursos en curso.")] = None,
    con_estado: Annotated[
        bool, Field(description="Consultar además si ya entregaste cada tarea y su nota (más lento).")
    ] = False,
    solo_futuras: Annotated[bool, Field(description="Mostrar solo tareas cuya fecha límite aún no pasó.")] = False,
) -> dict[str, Any]:
    """Lista las tareas (assignments) con su fecha límite, nota máxima, enunciado y archivos adjuntos.
    Con `con_estado=true` indica también si ya entregaste y si está calificada."""
    client = await get_client()
    course_ids = [curso_id] if curso_id is not None else await _current_course_ids()
    if not course_ids:
        return {"total": 0, "tareas": []}
    data = await _call("mod_assign_get_assignments", courseids=course_ids)
    now = int(time.time())
    tasks: list[dict[str, Any]] = []
    for course in data.get("courses", []):
        for a in course.get("assignments", []):
            due = a.get("duedate") or 0
            if solo_futuras and due and due < now:
                continue
            tasks.append(
                compact(
                    {
                        "tarea_id": a.get("id"),
                        "id_modulo": a.get("cmid"),
                        "nombre": a.get("name"),
                        "curso": course.get("fullname"),
                        "curso_id": course.get("id"),
                        "disponible_desde": fmt_ts(a.get("allowsubmissionsfromdate")),
                        "fecha_limite": fmt_ts(due),
                        "tiempo": relative(due, now) if due else None,
                        "fecha_corte": fmt_ts(a.get("cutoffdate")),
                        "nota_maxima": a.get("grade") if (a.get("grade") or 0) > 0 else None,
                        "enunciado": html_to_text(a.get("intro"), 1200),
                        "adjuntos": [_file_entry(f) for f in a.get("introattachments") or []],
                        "url": f"{client.base_url}/mod/assign/view.php?id={a.get('cmid')}",
                    }
                )
            )
    tasks.sort(key=lambda t: (t.get("fecha_limite") is None, t.get("fecha_limite") or ""))

    if con_estado and tasks:
        statuses = await _gather_limited(
            [_call("mod_assign_get_submission_status", assignid=t["tarea_id"]) for t in tasks]
        )
        for task, status in zip(tasks, statuses):
            if isinstance(status, BaseException):
                task["estado_entrega"] = "no disponible"
                continue
            last = status.get("lastattempt") or {}
            sub = last.get("submission") or last.get("teamsubmission") or {}
            task["estado_entrega"] = ESTADOS_ENTREGA.get(sub.get("status"), sub.get("status") or "sin entregar")
            grading = last.get("gradingstatus")
            if grading:
                task["estado_calificacion"] = ESTADOS_CALIFICACION.get(grading, grading)
            grade = html_to_text((status.get("feedback") or {}).get("gradefordisplay"))
            if grade:
                task["calificacion"] = grade
    return {"total": len(tasks), "tareas": tasks}


@mcp.tool(annotations=READ_ONLY)
async def ver_tarea(
    tarea_id: Annotated[int, Field(description="tarea_id de listar_tareas (no el id_modulo).")],
) -> dict[str, Any]:
    """Detalle de una tarea: estado de tu entrega, archivos/texto que entregaste, calificación y
    comentarios del profesor, y archivos de retroalimentación."""
    status = await _call("mod_assign_get_submission_status", assignid=tarea_id)
    last = status.get("lastattempt") or {}
    sub = last.get("submission") or last.get("teamsubmission") or {}
    submitted_files: list[dict[str, Any]] = []
    online_text = ""
    for plugin in sub.get("plugins") or []:
        if plugin.get("type") == "file":
            submitted_files += _plugin_files(plugin)
        elif plugin.get("type") == "onlinetext":
            online_text = _plugin_text(plugin, 4000)

    feedback = status.get("feedback") or {}
    comments, feedback_files = [], []
    for plugin in feedback.get("plugins") or []:
        text = _plugin_text(plugin, 4000)
        if text:
            comments.append(text)
        feedback_files += _plugin_files(plugin)

    assignment = status.get("assignmentdata") or {}
    attachments = assignment.get("attachments") or {}
    intro_files = [_file_entry(f) for key in ("intro", "activity") for f in attachments.get(key) or []]

    return compact(
        {
            "tarea_id": tarea_id,
            "estado_entrega": ESTADOS_ENTREGA.get(sub.get("status"), sub.get("status") or "sin entregar"),
            "ultima_modificacion": fmt_ts(sub.get("timemodified")),
            "estado_calificacion": ESTADOS_CALIFICACION.get(last.get("gradingstatus"), last.get("gradingstatus")),
            "puede_entregar": last.get("cansubmit"),
            "puede_editar": last.get("canedit"),
            "bloqueada": last.get("locked") or None,
            "prorroga_hasta": fmt_ts(last.get("extensionduedate")),
            "archivos_entregados": submitted_files,
            "texto_entregado": online_text,
            "calificacion": html_to_text(feedback.get("gradefordisplay")),
            "calificada_el": fmt_ts(feedback.get("gradeddate")),
            "comentarios_profesor": "\n\n".join(comments),
            "archivos_retroalimentacion": feedback_files,
            "instrucciones_actividad": html_to_text(assignment.get("activity"), 3000),
            "archivos_enunciado": intro_files,
            "intentos_previos": len(status.get("previousattempts") or []) or None,
        }
    )


@mcp.tool(annotations=READ_ONLY)
async def ver_calificaciones(
    curso_id: Annotated[
        int | None, Field(description="Id del curso para ver el detalle. Si se omite, la nota global de cada curso.")
    ] = None,
) -> dict[str, Any]:
    """Muestra tus calificaciones: sin `curso_id`, la nota total de cada curso; con `curso_id`,
    el detalle de cada evaluación (nota, rango, porcentaje, peso y retroalimentación)."""
    if curso_id is None:
        data = await _call("gradereport_overview_get_course_grades")
        names = await _course_names()
        grades = [
            compact(
                {
                    "curso_id": g.get("courseid"),
                    "curso": names.get(int(g.get("courseid") or 0)),
                    "nota": html_to_text(g.get("grade")),
                    "nota_numerica": g.get("rawgrade"),
                }
            )
            for g in data.get("grades", [])
        ]
        grades.sort(key=lambda g: fold(g.get("curso") or ""))
        return {"cursos": grades}

    data = await _call("gradereport_user_get_grade_items", courseid=curso_id, userid=await _user_id())
    user_grades = data.get("usergrades") or []
    if not user_grades:
        return {"curso_id": curso_id, "items": [], "nota": "Sin calificaciones visibles en este curso."}
    items = []
    for it in user_grades[0].get("gradeitems", []):
        kind = it.get("itemtype")
        name = it.get("itemname") or {"course": "TOTAL DEL CURSO", "category": "Total de categoría"}.get(kind, "(sin nombre)")
        items.append(
            compact(
                {
                    "item": name,
                    "tipo": TIPOS.get(it.get("itemmodule") or "", it.get("itemmodule")) or kind,
                    "nota": html_to_text(it.get("gradeformatted")),
                    "rango": html_to_text(it.get("rangeformatted")),
                    "porcentaje": html_to_text(it.get("percentageformatted")),
                    "peso": html_to_text(it.get("weightformatted")),
                    "letra": html_to_text(it.get("lettergradeformatted")),
                    "retroalimentacion": html_to_text(it.get("feedback"), 1500),
                    "calificada_el": fmt_ts(it.get("gradedategraded")),
                }
            )
        )
    return {"curso_id": curso_id, "items": items}


async def _forum_discussions(forum_id: int, limit: int) -> list[dict[str, Any]]:
    data = await _call("mod_forum_get_forum_discussions", forumid=forum_id, page=0, perpage=limit)
    out = []
    for d in data.get("discussions", [])[:limit]:
        out.append(
            compact(
                {
                    "discusion_id": d.get("discussion"),
                    "titulo": d.get("subject") or d.get("name"),
                    "autor": d.get("userfullname"),
                    "fecha": fmt_ts(d.get("created")),
                    "ultima_actividad": fmt_ts(d.get("timemodified")),
                    "mensaje": html_to_text(d.get("message"), 3000),
                    "respuestas": d.get("numreplies") or None,
                    "no_leidos": d.get("numunread") or None,
                    "fijado": d.get("pinned") or None,
                    "adjuntos": [_file_entry(f) for f in d.get("attachments") or []],
                }
            )
        )
    return out


@mcp.tool(annotations=READ_ONLY)
async def listar_foros(
    curso_id: Annotated[int, Field(description="Id del curso.")],
) -> dict[str, Any]:
    """Lista los foros de un curso (incluido el de avisos/anuncios del profesor)."""
    client = await get_client()
    forums = await _call("mod_forum_get_forums_by_courses", courseids=[curso_id])
    return {
        "curso_id": curso_id,
        "foros": [
            compact(
                {
                    "foro_id": f.get("id"),
                    "nombre": f.get("name"),
                    "tipo": TIPOS_FORO.get(f.get("type"), f.get("type")),
                    "discusiones": f.get("numdiscussions"),
                    "descripcion": html_to_text(f.get("intro"), 500),
                    "url": f"{client.base_url}/mod/forum/view.php?id={f.get('cmid')}" if f.get("cmid") else None,
                }
            )
            for f in forums or []
        ],
    }


@mcp.tool(annotations=READ_ONLY)
async def ver_anuncios(
    curso_id: Annotated[
        int | None, Field(description="Id del curso. Si se omite, revisa todos los cursos en curso.")
    ] = None,
    limite: Annotated[int, Field(ge=1, le=30, description="Máximo de anuncios por curso.")] = 5,
) -> dict[str, Any]:
    """Muestra los últimos anuncios/avisos publicados por los profesores (foro de avisos)."""
    course_ids = [curso_id] if curso_id is not None else await _current_course_ids()
    if not course_ids:
        return {"cursos": []}
    forums = await _call("mod_forum_get_forums_by_courses", courseids=course_ids)
    news = [f for f in forums or [] if f.get("type") == "news"]
    without_news = {int(c): None for c in course_ids}
    results = await _gather_limited([_forum_discussions(int(f["id"]), limite) for f in news])
    out = []
    for forum, discussions in zip(news, results):
        if isinstance(discussions, BaseException):
            discussions = [{"error": str(discussions)}]
        out.append(
            compact(
                {
                    "curso_id": forum.get("course"),
                    "foro_id": forum.get("id"),
                    "foro": forum.get("name"),
                    "anuncios": discussions,
                }
            )
        )
        without_news.pop(int(forum.get("course") or 0), None)
    return compact({"cursos": out, "cursos_sin_foro_de_avisos": list(without_news) or None})


@mcp.tool(annotations=READ_ONLY)
async def ver_foro(
    foro_id: Annotated[int, Field(description="foro_id de listar_foros.")],
    limite: Annotated[int, Field(ge=1, le=50, description="Máximo de discusiones.")] = 10,
) -> dict[str, Any]:
    """Lista las discusiones más recientes de un foro, con el primer mensaje de cada una."""
    return {"foro_id": foro_id, "discusiones": await _forum_discussions(foro_id, limite)}


@mcp.tool(annotations=READ_ONLY)
async def ver_discusion(
    discusion_id: Annotated[int, Field(description="discusion_id de ver_foro o ver_anuncios.")],
) -> dict[str, Any]:
    """Muestra todos los mensajes de una discusión de foro, en orden cronológico."""
    data = await _call(
        "mod_forum_get_discussion_posts", discussionid=discusion_id, sortby="created", sortdirection="ASC"
    )
    posts = []
    for p in data.get("posts", []):
        posts.append(
            compact(
                {
                    "mensaje_id": p.get("id"),
                    "responde_a": p.get("parentid") or None,
                    "autor": (p.get("author") or {}).get("fullname"),
                    "fecha": fmt_ts(p.get("timecreated")),
                    "asunto": p.get("subject"),
                    "mensaje": html_to_text(p.get("message"), 4000),
                    "adjuntos": [_file_entry(f) for f in p.get("attachments") or []],
                }
            )
        )
    return {"discusion_id": discusion_id, "mensajes": posts}


@mcp.tool(annotations=READ_ONLY)
async def listar_cuestionarios(
    curso_id: Annotated[int | None, Field(description="Id del curso. Si se omite, todos los cursos en curso.")] = None,
) -> dict[str, Any]:
    """Lista los cuestionarios/exámenes en línea con sus fechas de apertura y cierre, tiempo límite
    e intentos permitidos."""
    client = await get_client()
    course_ids = [curso_id] if curso_id is not None else await _current_course_ids()
    if not course_ids:
        return {"total": 0, "cuestionarios": []}
    data = await _call("mod_quiz_get_quizzes_by_courses", courseids=course_ids)
    names = await _course_names()
    now = int(time.time())
    quizzes = []
    for q in data.get("quizzes", []):
        attempts = q.get("attempts")
        quizzes.append(
            compact(
                {
                    "cuestionario_id": q.get("id"),
                    "nombre": q.get("name"),
                    "curso": names.get(int(q.get("course") or 0)),
                    "curso_id": q.get("course"),
                    "abre": fmt_ts(q.get("timeopen")),
                    "cierra": fmt_ts(q.get("timeclose")),
                    "tiempo": relative(q.get("timeclose"), now) if q.get("timeclose") else None,
                    "tiempo_limite_min": (q.get("timelimit") or 0) // 60 or None,
                    "intentos_permitidos": ("ilimitados" if attempts == 0 else attempts) if attempts is not None else None,
                    "nota_maxima": q.get("grade"),
                    "descripcion": html_to_text(q.get("intro"), 800),
                    "url": f"{client.base_url}/mod/quiz/view.php?id={q.get('coursemodule')}",
                }
            )
        )
    quizzes.sort(key=lambda q: (q.get("cierra") is None, q.get("cierra") or ""))
    return {"total": len(quizzes), "cuestionarios": quizzes}


@mcp.tool(annotations=READ_ONLY)
async def ver_notificaciones(
    limite: Annotated[int, Field(ge=1, le=50, description="Máximo de notificaciones.")] = 20,
    solo_no_leidas: bool = False,
) -> dict[str, Any]:
    """Muestra las notificaciones recientes del aula virtual (calificaciones publicadas, nuevas
    tareas, mensajes de foros, recordatorios...)."""
    data = await _call(
        "message_popup_get_popup_notifications", useridto=await _user_id(), newestfirst=True, limit=limite, offset=0
    )
    items = []
    for n in data.get("notifications", []):
        if solo_no_leidas and n.get("read"):
            continue
        items.append(
            compact(
                {
                    "asunto": n.get("subject"),
                    "mensaje": html_to_text(n.get("fullmessagehtml") or n.get("text") or n.get("fullmessage"), 800)
                    or n.get("smallmessage"),
                    "fecha": fmt_ts(n.get("timecreated")),
                    "leida": bool(n.get("read")),
                    "url": n.get("contexturl"),
                }
            )
        )
    return compact({"no_leidas": data.get("unreadcount"), "notificaciones": items})


@mcp.tool(annotations=READ_ONLY)
async def buscar_material(
    texto: Annotated[str, Field(min_length=2, description="Palabras a buscar (sin importar tildes ni mayúsculas).")],
    curso_id: Annotated[int | None, Field(description="Buscar solo en este curso. Si se omite, en los cursos en curso.")] = None,
) -> dict[str, Any]:
    """Busca en los cursos actividades, archivos, secciones y descripciones que contengan el texto
    (por ejemplo 'sílabo', 'práctica 3', 'examen parcial')."""
    client = await get_client()
    course_ids = [curso_id] if curso_id is not None else await _current_course_ids()
    names = await _course_names()
    needle = fold(texto)
    contents = await _gather_limited([_call("core_course_get_contents", courseid=cid) for cid in course_ids])
    matches: list[dict[str, Any]] = []
    for cid, sections in zip(course_ids, contents):
        if isinstance(sections, BaseException):
            continue
        for s in sections:
            section_name = s.get("name") or ""
            if needle in fold(section_name) or needle in fold(html_to_text(s.get("summary"))):
                matches.append(compact({"curso": names.get(cid), "curso_id": cid, "seccion": section_name, "tipo": "sección"}))
            for m in s.get("modules") or []:
                entry = _module_entry(m, client.base_url, with_description=True)
                files = entry.get("archivos") or []
                hit_files = [f for f in files if needle in fold(f.get("nombre") or "")]
                in_text = needle in fold(entry.get("nombre") or "") or needle in fold(entry.get("descripcion") or "")
                if in_text or hit_files:
                    entry["descripcion"] = truncate(entry.get("descripcion") or "", 300)
                    if hit_files and not in_text:
                        entry["archivos"] = hit_files
                    matches.append(compact({"curso": names.get(cid), "curso_id": cid, "seccion": section_name, **entry}))
                if len(matches) >= 60:
                    break
    return {"texto": texto, "total": len(matches), "resultados": matches[:60]}


TEXT_TYPES = ("text/", "application/json", "application/xml", "application/javascript")


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True)
)
async def descargar_archivo(
    url: Annotated[str, Field(description="URL del archivo tal como la dan las otras herramientas (contiene pluginfile.php).")],
    carpeta: Annotated[
        str | None,
        Field(description="Carpeta local donde guardarlo. Por defecto ~/Descargas/UCSP (o UCSP_DOWNLOAD_DIR)."),
    ] = None,
) -> dict[str, Any]:
    """Descarga un archivo del aula virtual (PDF, Word, PPT, imagen, página...) a tu computadora y
    devuelve la ruta local para abrirlo o leerlo. Si es texto o HTML, devuelve también su contenido."""
    client = await get_client()
    with _moodle_errors():
        body, filename, content_type = await client.download(url)

    folder = Path(carpeta).expanduser() if carpeta else download_dir()
    folder.mkdir(parents=True, exist_ok=True)
    name = safe_filename(filename)
    path = folder / name
    stem, dot, ext = name.rpartition(".")
    counter = 1
    while path.exists() and path.read_bytes() != body:
        path = folder / (f"{stem} ({counter}).{ext}" if dot else f"{name} ({counter})")
        counter += 1
    path.write_bytes(body)

    result: dict[str, Any] = {
        "ruta": str(path.resolve()),
        "nombre": filename,
        "tamano": human_size(len(body)),
        "tipo": content_type.split(";")[0].strip(),
    }
    if content_type.startswith(TEXT_TYPES) and len(body) <= 2_000_000:
        text = body.decode("utf-8", errors="replace")
        if "html" in content_type:
            text = html_to_text(text)
        result["contenido"] = truncate(text, 40_000)
    return result


def run() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    mcp.run("stdio")
