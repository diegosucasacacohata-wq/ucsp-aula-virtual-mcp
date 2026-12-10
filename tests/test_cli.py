import pytest

from ucsp_mcp import cli, server
from ucsp_mcp.config import load_session

TOKEN = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def isolated_config(monkeypatch, tmp_path):
    monkeypatch.setenv("UCSP_MCP_CONFIG_DIR", str(tmp_path))
    for var in ("UCSP_MOODLE_TOKEN", "UCSP_MOODLE_USERNAME", "UCSP_MOODLE_PASSWORD", "UCSP_MOODLE_URL"):
        monkeypatch.delenv(var, raising=False)
    server.set_client(None)
    yield tmp_path
    server.set_client(None)


@pytest.mark.anyio
async def test_login_google_saves_token_and_server_uses_it(monkeypatch, isolated_config, capsys):
    seen = {}

    def fake_cookie_login(base, cookie):
        seen["base"], seen["cookie"] = base, cookie
        return TOKEN

    async def fake_site_info(base, token):
        assert token == TOKEN
        return {"fullname": "Estudiante Prueba", "username": "e.prueba", "sitename": "Pregrado"}

    monkeypatch.setattr(cli, "token_from_session_cookie", fake_cookie_login)
    monkeypatch.setattr(cli, "_site_info", fake_site_info)
    monkeypatch.setattr(cli, "_ask", lambda prompt: "n")
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: "  abcdef123456  ")

    # cmd_login usa asyncio.run, así que se ejecuta en un hilo aparte del bucle de la prueba.
    import anyio

    code = await anyio.to_thread.run_sync(cli.main, ["login", "--metodo", "google"])
    assert code == 0
    assert seen == {"base": "https://virtual.ucsp.edu.pe", "cookie": "  abcdef123456  "}

    stored = load_session()
    assert stored is not None and stored.token == TOKEN and stored.fullname == "Estudiante Prueba"
    assert (isolated_config / "config.json").stat().st_mode & 0o077 == 0
    out = capsys.readouterr().out
    assert "Conectado como Estudiante Prueba" in out
    assert "claude mcp add ucsp --scope user -- uv run --directory" in out

    client = await server.get_client()
    assert client.base_url == "https://virtual.ucsp.edu.pe"
    assert client._token == TOKEN
    await client.aclose()


def test_logout(isolated_config, capsys):
    (isolated_config / "config.json").write_text('{"token": "%s"}' % TOKEN)
    assert cli.main(["logout"]) == 0
    assert not (isolated_config / "config.json").exists()
