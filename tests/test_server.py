"""Pruebas de las herramientas MCP contra un Moodle simulado (sin red)."""

import time

import httpx
import pytest
from mcp import Client

from ucsp_mcp import server
from ucsp_mcp.moodle import MoodleClient

BASE = "https://virtual.ucsp.edu.pe"
TOKEN = "0123456789abcdef0123456789abcdef"
NOW = int(time.time())

RESPONSES = {
    "core_webservice_get_site_info": {
        "userid": 7, "fullname": "Estudiante Prueba", "username": "e.prueba", "sitename": "Pregrado",
        "siteurl": BASE, "release": "4.5.3+ (Build: 20250301)",
    },
    "core_course_get_enrolled_courses_by_timeline_classification": {
        "courses": [
            {"id": 11, "fullname": "Cálculo II", "shortname": "MAT-2", "coursecategory": "Ingeniería",
             "hasprogress": True, "progress": 40.0, "viewurl": f"{BASE}/course/view.php?id=11"},
            {"id": 12, "fullname": "Antropología", "shortname": "HUM-1", "hasprogress": False},
        ],
    },
    "core_enrol_get_users_courses": [
        {"id": 11, "fullname": "Cálculo II", "shortname": "MAT-2"},
        {"id": 12, "fullname": "Antropología", "shortname": "HUM-1"},
    ],
    "core_calendar_get_action_events_by_timesort": {
        "events": [
            {"name": "Práctica 3 vence", "modulename": "assign", "instance": 99, "timesort": NOW + 3 * 86400,
             "course": {"id": 11, "fullname": "Cálculo II"}, "action": {"name": "Agregar entrega", "url": f"{BASE}/mod/assign/view.php?id=5"},
             "url": f"{BASE}/mod/assign/view.php?id=5"},
        ],
    },
    "mod_assign_get_submission_status": {
        "lastattempt": {
            "submission": {"status": "submitted", "timemodified": NOW - 3600, "plugins": [
                {"type": "file", "fileareas": [{"files": [
                    {"filename": "practica3.pdf", "fileurl": f"{BASE}/webservice/pluginfile.php/1/assignsubmission_file/submission_files/2/practica3.pdf", "filesize": 2048, "mimetype": "application/pdf"},
                ]}]},
            ]},
            "gradingstatus": "graded", "cansubmit": False, "canedit": False,
        },
        "feedback": {"gradefordisplay": "17,00&nbsp;/&nbsp;20,00", "gradeddate": NOW - 600, "plugins": [
            {"type": "comments", "editorfields": [{"text": "<p>Buen trabajo</p>"}]},
        ]},
    },
    "gradereport_user_get_grade_items": {
        "usergrades": [{"gradeitems": [
            {"itemname": "Examen parcial", "itemtype": "mod", "itemmodule": "quiz", "gradeformatted": "15,00", "rangeformatted": "0,00&ndash;20,00", "percentageformatted": "75,00 %"},
            {"itemname": None, "itemtype": "course", "gradeformatted": "15,50"},
        ]}],
    },
    "core_course_get_contents": [
        {"section": 1, "name": "Semana 1", "summary": "", "modules": [
            {"id": 301, "instance": 21, "name": "Sílabo del curso", "modname": "resource", "url": f"{BASE}/mod/resource/view.php?id=301",
             "contents": [{"type": "file", "filename": "silabo.pdf", "fileurl": f"{BASE}/webservice/pluginfile.php/9/mod_resource/content/1/silabo.pdf?forcedownload=1", "filesize": 1000, "mimetype": "application/pdf"}]},
            {"id": 302, "name": "Foro de dudas", "modname": "forum", "uservisible": False, "availabilityinfo": "<p>Disponible desde el lunes</p>"},
        ]},
    ],
}


def moodle_handler(request: httpx.Request) -> httpx.Response:
    if "/webservice/pluginfile.php/" in request.url.path:
        assert request.url.params["token"] == TOKEN
        return httpx.Response(
            200,
            content=b"<html><body><h1>Tema 1</h1><p>Contenido</p></body></html>",
            headers={"content-type": "text/html; charset=utf-8", "content-disposition": 'inline; filename="index.html"'},
        )
    body = dict(httpx.QueryParams(request.content.decode()))
    assert body["wstoken"] == TOKEN
    function = body["wsfunction"]
    if function not in RESPONSES:
        return httpx.Response(200, json={"exception": "x", "errorcode": "invalidrecord", "message": f"no mock {function}"})
    return httpx.Response(200, json=RESPONSES[function])


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def fake_moodle():
    client = MoodleClient(BASE, TOKEN, transport=httpx.MockTransport(moodle_handler))
    server.set_client(client)
    yield client
    server.set_client(None)


async def call(name, args=None):
    async with Client(server.mcp) as client:
        return await client.call_tool(name, args or {})


@pytest.mark.anyio
async def test_lists_all_tools():
    async with Client(server.mcp) as client:
        names = {t.name for t in (await client.list_tools()).tools}
    assert {"listar_cursos", "proximas_entregas", "ver_tarea", "ver_calificaciones", "descargar_archivo"} <= names


@pytest.mark.anyio
async def test_listar_cursos(fake_moodle):
    result = await call("listar_cursos")
    assert not result.is_error
    cursos = result.structured_content["cursos"]
    assert [c["nombre"] for c in cursos] == ["Antropología", "Cálculo II"]
    assert cursos[1]["progreso"] == "40%"


@pytest.mark.anyio
async def test_proximas_entregas(fake_moodle):
    result = await call("proximas_entregas", {"dias": 7})
    item = result.structured_content["pendientes"][0]
    assert item["nombre"] == "Práctica 3 vence"
    assert item["tipo"] == "tarea"
    assert item["tiempo"].startswith("en 2 días") or item["tiempo"].startswith("en 3 días")


@pytest.mark.anyio
async def test_ver_tarea(fake_moodle):
    data = (await call("ver_tarea", {"tarea_id": 99})).structured_content
    assert data["estado_entrega"] == "enviada para calificar"
    assert data["calificacion"] == "17,00 / 20,00"
    assert data["comentarios_profesor"] == "Buen trabajo"
    assert data["archivos_entregados"][0]["nombre"] == "practica3.pdf"


@pytest.mark.anyio
async def test_ver_calificaciones_detalle(fake_moodle):
    items = (await call("ver_calificaciones", {"curso_id": 11})).structured_content["items"]
    assert items[0] == {"item": "Examen parcial", "tipo": "cuestionario", "nota": "15,00", "rango": "0,00–20,00", "porcentaje": "75,00 %"}
    assert items[1]["item"] == "TOTAL DEL CURSO"


@pytest.mark.anyio
async def test_contenido_y_busqueda(fake_moodle):
    data = (await call("ver_contenido_curso", {"curso_id": 11})).structured_content
    acts = data["secciones"][0]["actividades"]
    assert acts[0]["archivos"][0]["nombre"] == "silabo.pdf"
    assert acts[1]["disponible"] is False and "lunes" in acts[1]["restriccion"]

    found = (await call("buscar_material", {"texto": "silabo"})).structured_content
    assert found["total"] >= 1 and found["resultados"][0]["nombre"] == "Sílabo del curso"


@pytest.mark.anyio
async def test_descargar_archivo(fake_moodle, tmp_path):
    url = f"{BASE}/pluginfile.php/9/mod_page/content/3/index.html"
    data = (await call("descargar_archivo", {"url": url, "carpeta": str(tmp_path)})).structured_content
    assert data["ruta"].endswith("index.html")
    assert "Tema 1" in data["contenido"]
    assert (tmp_path / "index.html").exists()


@pytest.mark.anyio
async def test_descargar_archivo_rechaza_otro_host(fake_moodle, tmp_path):
    result = await call("descargar_archivo", {"url": "https://example.com/pluginfile.php/1/a.pdf", "carpeta": str(tmp_path)})
    assert result.is_error
    assert "Solo se pueden descargar" in result.content[0].text


@pytest.mark.anyio
async def test_sin_sesion(monkeypatch, tmp_path):
    server.set_client(None)
    monkeypatch.setenv("UCSP_MCP_CONFIG_DIR", str(tmp_path))
    for var in ("UCSP_MOODLE_TOKEN", "UCSP_MOODLE_USERNAME", "UCSP_MOODLE_PASSWORD", "UCSP_MOODLE_URL"):
        monkeypatch.delenv(var, raising=False)
    result = await call("ver_perfil")
    assert result.is_error
    assert "ucsp-mcp login" in result.content[0].text
