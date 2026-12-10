import base64
import hashlib
import json

import httpx
import pytest

from ucsp_mcp.auth import AuthError, decode_launch_token, token_from_password, token_from_session_cookie
from ucsp_mcp.moodle import MoodleClient, MoodleError, flatten_params
from ucsp_mcp.textutil import fmt_ts, html_to_text, relative, safe_filename

BASE = "https://virtual.ucsp.edu.pe"
TOKEN = "0123456789abcdef0123456789abcdef"


def launch_value(passport: str, token: str = TOKEN, base: str = BASE) -> str:
    site_id = hashlib.md5((base + passport).encode()).hexdigest()
    return "moodlemobile://token=" + base64.b64encode(f"{site_id}:::{token}:::private".encode()).decode()


def test_decode_launch_token_ok_and_checks_site():
    assert decode_launch_token(launch_value("abc"), BASE, "abc") == TOKEN
    # Sin passport conocido no se verifica el sitio.
    assert decode_launch_token(launch_value("abc")) == TOKEN
    with pytest.raises(AuthError):
        decode_launch_token(launch_value("abc"), BASE, "otro-passport")
    with pytest.raises(AuthError):
        decode_launch_token("moodlemobile://token=esto-no-es-base64!!")


def test_token_from_session_cookie_follows_launch_redirect():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["cookie"] = request.headers.get("cookie")
        passport = request.url.params["passport"]
        assert request.url.path == "/admin/tool/mobile/launch.php"
        assert request.url.params["service"] == "moodle_mobile_app"
        return httpx.Response(303, headers={"Location": launch_value(passport)})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        token = token_from_session_cookie(BASE, "MoodleSession=abcdefghij1234567890;", client=client)
    assert token == TOKEN
    assert seen["cookie"] == "MoodleSession=abcdefghij1234567890"


def test_token_from_session_cookie_expired_session():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(303, headers={"Location": f"{BASE}/login/index.php"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(AuthError, match="no reconoció la sesión"):
            token_from_session_cookie(BASE, "abcdefghij1234567890", client=client)


def test_token_from_password_invalid_login():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": "Invalid login", "errorcode": "invalidlogin"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(AuthError, match="SanPabloMail"):
            token_from_password(BASE, "u", "p", client=client)


def test_flatten_params():
    assert flatten_params({"courseids": [5, 7], "options": {"userevents": True, "x": None}, "n": 3}) == {
        "courseids[0]": "5",
        "courseids[1]": "7",
        "options[userevents]": "1",
        "n": "3",
    }


@pytest.mark.anyio
async def test_client_call_maps_moodle_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        body = dict(httpx.QueryParams(request.content.decode()))
        assert body["wstoken"] == TOKEN
        if body["wsfunction"] == "core_webservice_get_site_info":
            return httpx.Response(200, json={"userid": 42, "fullname": "Ana"})
        return httpx.Response(
            200, json={"exception": "moodle_exception", "errorcode": "invalidtoken", "message": "Invalid token"}
        )

    client = MoodleClient(BASE, TOKEN, transport=httpx.MockTransport(handler))
    assert await client.user_id() == 42
    with pytest.raises(MoodleError) as info:
        await client.call("core_course_get_contents", courseid=1)
    assert info.value.errorcode == "invalidtoken"
    assert "ucsp-mcp login" in str(info.value)
    await client.aclose()


def test_authenticated_file_url():
    client = MoodleClient(BASE, TOKEN)
    url = client.authenticated_file_url(f"{BASE}/pluginfile.php/12/mod_resource/content/1/s%C3%ADlabo.pdf?forcedownload=1")
    assert url == (
        f"{BASE}/webservice/pluginfile.php/12/mod_resource/content/1/s%C3%ADlabo.pdf?forcedownload=1&token={TOKEN}"
    )
    with pytest.raises(MoodleError):
        client.authenticated_file_url("https://otro-sitio.com/pluginfile.php/1/a.pdf")
    with pytest.raises(MoodleError):
        client.authenticated_file_url(f"{BASE}/mod/assign/view.php?id=3")


def test_text_helpers():
    html = '<p>Hola&nbsp;<b>mundo</b></p><ul><li>uno</li><li>dos</li></ul><a href="https://meet.google.com/x">Clase</a><script>x()</script>'
    assert html_to_text(html) == "Hola mundo\n\n- uno\n- dos\nClase <https://meet.google.com/x>"
    assert fmt_ts(1765774740) == "2025-12-14 23:59 (domingo)"
    assert relative(1000 + 2 * 86400 + 3 * 3600, now=1000) == "en 2 días 3 h"
    assert relative(1000 - 5 * 60, now=1000) == "hace 5 min"
    assert safe_filename("../../etc/pa:ss?wd") == "pa_ss_wd"


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_json_roundtrip_of_launch_value_is_ascii():
    # El enlace debe poder pegarse en una terminal sin problemas de codificación.
    json.dumps(launch_value("p")).encode("ascii")
