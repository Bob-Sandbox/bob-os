"""Setup and distribution (docs/DISTRIBUTION.md): settings, the version guard, migrations,
`bobos-admin`, and the platform routes of /v1."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select, text

from bobos_server import __version__, db, engine as eng, migrations, vault
from bobos_server.admin import main as admin
from bobos_server.config import ConfigError, Settings
from bobos_server.runner import FakeRunner
from bobos_server.versioncheck import ImageGuard, mismatch
from conftest import make_settings, migrate, running_app
from test_api import setup_agent, wait_idle

ROOT = Path(__file__).resolve().parents[2]
KEY = Fernet.generate_key().decode()
BASE = {"BOBOS_DATABASE_URL": "postgresql://u:p@h/d", "BOBOS_API_TOKEN": "t", "BOBOS_VAULT_KEY": KEY}


# -- the version -------------------------------------------------------------------


def test_the_version_comes_from_the_version_file():
    assert __version__ == (ROOT / "VERSION").read_text().strip()
    for package in ("server", "runtime", "sandbox"):
        text_ = (ROOT / package / "pyproject.toml").read_text()
        assert 'dynamic = ["version"]' in text_ and 'path = "../VERSION"' in text_, package


# -- settings ----------------------------------------------------------------------


def test_missing_settings_are_named_together():
    with pytest.raises(ConfigError) as error:
        Settings.from_env({})
    message = str(error.value)
    for name in ("BOBOS_DATABASE_URL", "BOBOS_API_TOKEN", "BOBOS_VAULT_KEY", "bobos-admin token create"):
        assert name in message


def test_defaults_and_stack_name():
    s = Settings.from_env(BASE)
    assert s.database_url == "postgresql+psycopg://u:p@h/d"
    assert s.sandbox_image == f"ghcr.io/bob-sandbox/bobos-sandbox:{__version__}"
    assert (s.project, s.bind, s.port, s.allow_version_mismatch) == ("bobos", "127.0.0.1", 7700, False)
    assert Settings.from_env({**BASE, "COMPOSE_PROJECT_NAME": "team-a"}).sandbox_prefix == "team-a-sbx"
    assert Settings.from_env({**BASE, "COMPOSE_PROJECT_NAME": "a", "BOBOS_PROJECT": "b"}).project == "b"
    s = Settings.from_env({**BASE, "BOBOS_BIND": "0.0.0.0", "BOBOS_PORT": "7740",
                           "BOBOS_ALLOW_VERSION_MISMATCH": "1", "BOBOS_SANDBOX_IMAGE": "mirror/sbx:1"})
    assert (s.bind, s.port, s.allow_version_mismatch, s.sandbox_image) == ("0.0.0.0", 7740, True, "mirror/sbx:1")
    with pytest.raises(ConfigError, match="BOBOS_PORT"):
        Settings.from_env({**BASE, "BOBOS_PORT": "x"})


def test_secrets_from_files(tmp_path):
    token, key = tmp_path / "token", tmp_path / "key"
    token.write_text("file-token\n")
    key.write_text(KEY + "\n")
    env = {"BOBOS_DATABASE_URL": "postgresql://u@h/d", "BOBOS_API_TOKEN_FILE": str(token), "BOBOS_VAULT_KEY_FILE": str(key)}
    s = Settings.from_env(env)
    assert (s.api_token, s.vault_key) == ("file-token", KEY)
    with pytest.raises(ConfigError, match="both set"):
        Settings.from_env({**env, "BOBOS_API_TOKEN": "x"})
    with pytest.raises(ConfigError, match="cannot read"):
        Settings.from_env({**env, "BOBOS_VAULT_KEY_FILE": str(tmp_path / "nope")})


def test_database_url_from_the_bundle_settings():
    env = {"BOBOS_API_TOKEN": "t", "BOBOS_VAULT_KEY": KEY, "BOBOS_DB_HOST": "postgres", "POSTGRES_PASSWORD": "p@ss/w:rd"}
    url = Settings.from_env(env).database_url
    assert url == "postgresql+psycopg://bobos:p%40ss%2Fw%3Ard@postgres:5432/bobos"
    with pytest.raises(ConfigError, match="POSTGRES_PASSWORD"):
        Settings.from_env({**env, "POSTGRES_PASSWORD": ""})


def test_a_bad_vault_key_is_refused_and_admin_commands_need_no_secrets():
    with pytest.raises(ConfigError, match="not a valid key"):
        Settings.from_env({**BASE, "BOBOS_VAULT_KEY": "short"})
    s = Settings.from_env({"BOBOS_DATABASE_URL": "postgresql://u@h/d"}, need_secrets=False)
    assert s.api_token == "" and s.vault_key == ""


# -- the version guard ----------------------------------------------------------------


def test_version_guard(monkeypatch):
    assert mismatch({eng.VERSION_LABEL: "0.1.0"}, "0.2.0") == "0.1.0"
    assert mismatch({eng.VERSION_LABEL: "0.2.0"}, "0.2.0") is None
    assert mismatch({}, "0.2.0") is None and mismatch(None, "0.2.0") is None
    assert mismatch({"io.bobos.version": "0.1.0"}, "0.2.0") == "0.1.0"  # images before 0.2
    labels = {"old:1": {eng.VERSION_LABEL: "0.1.0"}, "new:1": {eng.VERSION_LABEL: "0.2.0"}, "own:1": {}}

    async def fake_labels(binary, image):
        return labels.get(image)

    monkeypatch.setattr(eng, "image_labels", fake_labels)
    guard = ImageGuard("podman", "0.2.0", allow=False)

    async def go():
        await guard.startup("new:1")
        await guard.startup("absent:1")  # checked before the first turn instead
        await guard.check("own:1")  # no label: an operator's own image
        with pytest.raises(RuntimeError, match="BOBOS_ALLOW_VERSION_MISMATCH"):
            await guard.startup("old:1")
        from bobos_server.errors import ApiError
        with pytest.raises(ApiError) as error:
            await guard.check("old:1")
        assert error.value.status == 409 and error.value.code == "sandbox_version_mismatch"
        await ImageGuard("podman", "0.2.0", allow=True).check("old:1")

    asyncio.run(go())


def test_parse_ps_of_podman_and_docker():
    podman = json.dumps([{"Names": ["s-1"], "State": "running", "Labels": {"io.bobos.session": "sesn_a"}}])
    docker = json.dumps({"Names": "s-2", "State": "exited", "Labels": "io.bobos.session=sesn_b,io.bobos.turn=2"})
    assert eng.parse_ps(podman) == [{"name": "s-1", "state": "running", "labels": {"io.bobos.session": "sesn_a"}}]
    assert eng.parse_ps(docker) == [{"name": "s-2", "state": "exited",
                                     "labels": {"io.bobos.session": "sesn_b", "io.bobos.turn": "2"}}]
    assert eng.parse_ps("") == [] and eng.parse_ps("garbage") == []


# -- migrations ---------------------------------------------------------------------


def _versions(url: str) -> list[int]:
    engine = create_engine(url)
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT version FROM bobos.schema_version ORDER BY version")).scalars().all()
    engine.dispose()
    return list(rows)


def test_migrate_a_fresh_database_and_again(database_url):
    engine = create_engine(database_url)
    assert migrations.status(engine) is None
    with pytest.raises(migrations.SchemaError, match="no Bob OS schema"):
        migrations.require_latest(engine)
    done = migrations.migrate(engine)
    assert [line.split(":")[0] for line in done] == [str(s.version) for s in migrations.STEPS]
    assert migrations.status(engine) == migrations.LATEST
    migrations.require_latest(engine)
    assert migrations.migrate(engine) == []  # safe to run again
    assert _versions(database_url) == [s.version for s in migrations.STEPS]
    engine.dispose()


def test_migrate_adopts_a_database_of_a_server_before_0_2(database_url):
    engine = create_engine(database_url)
    with engine.begin() as conn:  # what the 0.1 server made at start
        conn.execute(text("CREATE SCHEMA bobos"))
    migrations.V1.create_all(engine)
    with engine.begin() as conn:
        conn.execute(migrations.V1.tables["bobos.secrets"].insert().values(name="KEEP", ciphertext=b"x",
                                                                         updated_at=db.now()))
    assert migrations.status(engine) == 0
    with pytest.raises(migrations.SchemaError, match="before 0.2"):
        migrations.require_latest(engine)
    done = migrations.migrate(engine)
    assert done[0].startswith("1: adopted") and len(done) == len(migrations.STEPS)
    migrations.require_latest(engine)
    with engine.connect() as conn:
        assert conn.execute(select(db.secrets.c.name)).scalars().all() == ["KEEP"]
    assert migrations.migrate(engine) == []
    engine.dispose()


def test_an_older_schema_is_refused_and_updated(database_url):
    engine = create_engine(database_url)
    migrations.migrate(engine)
    with engine.begin() as conn:  # back to version 1
        conn.execute(text(f"DELETE FROM bobos.schema_version WHERE version > 1"))
        conn.execute(text("DROP INDEX bobos.events_type_created"))
    with pytest.raises(migrations.SchemaError, match="version 1; this server needs"):
        migrations.require_latest(engine)
    assert [d.split(":")[0] for d in migrations.migrate(engine)] == [str(s.version) for s in migrations.STEPS[1:]]
    migrations.require_latest(engine)
    engine.dispose()


def test_an_unknown_old_database_is_not_adopted(database_url):
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(text("CREATE SCHEMA bobos"))
        conn.execute(text("CREATE TABLE bobos.secrets (name varchar(128) PRIMARY KEY)"))
    with pytest.raises(migrations.SchemaError, match="lacks columns ciphertext, updated_at"):
        migrations.migrate(engine)
    assert migrations.status(engine) == 0  # nothing was recorded
    engine.dispose()


def test_the_server_refuses_an_unmigrated_database(database_url):
    from bobos_server.app import create_app

    with pytest.raises(migrations.SchemaError, match="bobos-admin migrate"):
        create_app(make_settings(database_url))


# -- bobos-admin --------------------------------------------------------------------


@pytest.fixture
def admin_env(database_url, monkeypatch):
    for name in ("BOBOS_API_TOKEN", "BOBOS_API_TOKEN_FILE", "BOBOS_VAULT_KEY_FILE", "BOBOS_DB_HOST"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BOBOS_DATABASE_URL", database_url)
    monkeypatch.setenv("BOBOS_VAULT_KEY", KEY)
    monkeypatch.setenv("BOBOS_API_TOKEN", "t")
    monkeypatch.setenv("BOBOS_RUNNER", "fake")
    return database_url


def test_admin_creates_a_token_and_a_key(capsys):
    assert admin(["token", "create"]) == 0
    token = capsys.readouterr().out.strip()
    assert token.startswith("bobos_") and len(token) > 40
    assert admin(["vault", "create-key"]) == 0
    Fernet(capsys.readouterr().out.strip().encode())


def test_admin_migrate_and_version(admin_env, capsys):
    assert admin(["version"]) == 0
    assert "schema in database: none" in capsys.readouterr().out
    assert admin(["migrate"]) == 0
    assert f"schema version {migrations.LATEST}" in capsys.readouterr().out
    assert admin(["migrate"]) == 0
    assert "already up to date" in capsys.readouterr().out
    assert admin(["version"]) == 0
    out = capsys.readouterr().out
    assert f"server {__version__}" in out and f"schema in database: {migrations.LATEST}" in out


def test_health_checks_have_no_argument_with_a_space():
    """Podman with the docker-compose provider splits a health check command at spaces: a
    `python -c "<script>"` check then fails with a SyntaxError and the server is never healthy."""
    import re

    import yaml

    for compose in (ROOT / "deploy" / "compose.yaml", ROOT / "cli" / "tests" / "fixtures" / "deploy" / "compose.yaml"):
        services = yaml.safe_load(compose.read_text())["services"]
        for name in ("postgres", "server"):
            test = services[name]["healthcheck"]["test"]
            assert isinstance(test, list) and test[0] == "CMD", (compose, name, test)
            assert not any(re.search(r"\s", part) for part in test), (compose, name, test)
        assert services["server"]["healthcheck"]["test"] == ["CMD", "bobos-admin", "health"]
    containerfile = (ROOT / "images" / "server" / "Containerfile").read_text()
    assert re.search(r'^\s*CMD \["bobos-admin", "health"\]\s*$', containerfile, re.M)


def test_admin_health(monkeypatch, capsys):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    answers = {"body": b'{"status": "ok"}'}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == "/v1/health"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(answers["body"])

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("BOBOS_PORT", str(server.server_port))
        assert admin(["health"]) == 0 and capsys.readouterr().out.strip() == "ok"
        answers["body"] = b'{"status": "starting"}'
        assert admin(["health"]) == 1 and "status 'starting'" in capsys.readouterr().err
    finally:
        server.shutdown()
    monkeypatch.setenv("BOBOS_PORT", "1")
    assert admin(["health", "--timeout", "1"]) == 1 and "does not answer" in capsys.readouterr().err


def test_admin_migrate_with_an_unreachable_database(monkeypatch, capsys):
    monkeypatch.setenv("BOBOS_DATABASE_URL", "postgresql://bobos:x@127.0.0.1:1/bobos")
    assert admin(["migrate"]) == 1
    assert "does not answer" in capsys.readouterr().err
    assert admin(["migrate", "--wait", "3"]) == 1
    assert "waiting for the database" in capsys.readouterr().err


def _store(url: str, key: str, values: dict[str, str]) -> None:
    engine = create_engine(url)
    v = vault.Vault(engine, key)
    for name, value in values.items():
        v.set("default", "", name, value)
    engine.dispose()


def _open(url: str, key: str) -> dict[str, str]:
    engine = create_engine(url)
    try:
        return vault.Vault(engine, key).values("default", None)
    finally:
        engine.dispose()


def test_rotate_key(admin_env, tmp_path, capsys):
    migrate(admin_env)
    _store(admin_env, KEY, {"BOB_API_KEY": "bob-secret-1", "GIT_TOKEN": "git-secret-2"})
    new = Fernet.generate_key().decode()
    path = tmp_path / "new.key"
    path.write_text(new + "\n")
    assert admin(["vault", "rotate-key", "--new-key-file", str(path)]) == 0
    out = capsys.readouterr().out
    assert "re-encrypted 2 secrets" in out and new not in out and KEY not in out
    assert _open(admin_env, new) == {"BOB_API_KEY": "bob-secret-1", "GIT_TOKEN": "git-secret-2"}
    # Run again before the setting changed: nothing to do, nothing broken.
    assert admin(["vault", "rotate-key", "--new-key-file", str(path)]) == 0
    assert "2 were already under the new key" in capsys.readouterr().out
    assert _open(admin_env, new)["GIT_TOKEN"] == "git-secret-2"


def test_rotate_key_is_all_or_nothing(admin_env, tmp_path, capsys):
    migrate(admin_env)
    _store(admin_env, KEY, {"AAA": "value-aaa", "ZZZ": "value-zzz"})
    _store(admin_env, Fernet.generate_key().decode(), {"MMM": "under-a-lost-key"})
    engine = create_engine(admin_env)
    with engine.connect() as conn:
        before = dict(conn.execute(select(db.secrets.c.name, db.secrets.c.ciphertext)).all())
    path = tmp_path / "new.key"
    path.write_text(Fernet.generate_key().decode())
    assert admin(["vault", "rotate-key", "--new-key-file", str(path)]) == 1
    assert "MMM opens with neither" in capsys.readouterr().err
    with engine.connect() as conn:  # AAA came before MMM and was re-encrypted in the transaction: rolled back
        assert dict(conn.execute(select(db.secrets.c.name, db.secrets.c.ciphertext)).all()) == before
    engine.dispose()
    path.write_text("not a key")
    assert admin(["vault", "rotate-key", "--new-key-file", str(path)]) == 1
    assert "valid vault key" in capsys.readouterr().err


def test_doctor(admin_env, monkeypatch, capsys):
    assert admin(["doctor"]) == 1  # not migrated
    assert "FAIL  database" in capsys.readouterr().out
    migrate(admin_env)
    _store(admin_env, KEY, {"BOB_API_KEY": "bob-secret-1"})
    assert admin(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "ok    configuration" in out and "1 secrets open" in out and "bob-secret-1" not in out
    monkeypatch.setenv("BOBOS_VAULT_KEY", Fernet.generate_key().decode())
    assert admin(["doctor"]) == 1
    assert "FAIL  vault" in capsys.readouterr().out
    monkeypatch.delenv("BOBOS_API_TOKEN")
    assert admin(["doctor"]) == 1
    assert "FAIL  configuration" in capsys.readouterr().out


# -- the platform routes -----------------------------------------------------------------


async def test_status_usage_and_sandboxes(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner(slow_seconds=20)) as client:
        await setup_agent(client)
        first = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        await wait_idle(client, first["id"])
        slow = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW"})).json()
        await asyncio.sleep(0.2)
        status = (await client.get("/v1/status")).json()
        assert status["version"] == __version__ and status["stack"] == "bobos-dev-test"
        assert status["sandbox_backend"] == "native" and status["database"] == "ok" and status["engine"] == "ok"
        assert status["sessions"] == {"running": 1, "idle": 1, "awaiting_approval": 0}
        assert status["sandboxes"] == {"running": 1}
        listed = (await client.get("/v1/sandboxes")).json()["sandboxes"]
        assert [(s["session_id"], s["agent"], s["state"]) for s in listed] == [(slow["id"], "pr-reviewer", "running")]
        assert listed[0]["started_at"] and listed[0]["containers"] == []

        stopped = await client.post(f"/v1/sandboxes/{slow['id']}/stop")
        assert stopped.status_code == 200
        assert (stopped.json()["state"], stopped.json()["reason"]) == ("idle", "interrupted")
        again = await client.post(f"/v1/sandboxes/{slow['id']}/stop")
        assert again.status_code == 409 and again.json()["error"]["code"] == "no_sandbox"
        assert (await client.post("/v1/sandboxes/sesn_nope/stop")).status_code == 404
        assert (await client.get("/v1/sandboxes")).json() == {"sandboxes": []}

        usage = (await client.get("/v1/usage?days=7")).json()
        assert usage["totals"]["sessions"] == 2 and usage["totals"]["turns"] == 2
        assert usage["totals"]["cost"] == pytest.approx(0.02)  # the fake prices each turn at 0.01
        assert [a["agent"] for a in usage["by_agent"]] == ["pr-reviewer"]
        assert len(usage["by_day"]) == 7 and usage["by_day"][-1]["sessions"] == 2
        assert (await client.get("/v1/usage?agent=other")).json()["totals"] == {"sessions": 0, "turns": 0, "cost": 0}
        assert (await client.get("/v1/usage?days=0")).status_code == 422
        anon = (await client.get("/v1/status", headers={"Authorization": ""})).status_code
        assert anon == 401


async def test_platform_routes_redact_secrets(database_url):
    """The new routes carry no secret value: an agent's name and a session title are the only free text."""
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)  # BOB_API_KEY = bob-key-123456
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "use bob-key-123456 ECHO_ENV"})).json()
        await wait_idle(client, s["id"])
        for path in ("/v1/status", "/v1/usage", "/v1/sandboxes"):
            assert "bob-key-123456" not in (await client.get(path)).text, path


async def test_environment_rebuild(database_url, monkeypatch):
    from bobos_server import environments as envmod

    calls = []

    async def fake_run(binary, *args, **kwargs):
        calls.append(args)
        return 0, "built"

    async def missing(*args, **kwargs):
        return False

    monkeypatch.setattr(envmod.eng, "run", fake_run)
    monkeypatch.setattr(envmod.eng, "image_exists", missing)
    async with running_app(make_settings(database_url)) as client:
        r = await client.post("/v1/environments/default/rebuild")
        assert r.status_code == 409 and r.json()["error"]["code"] == "nothing_to_build"
        assert (await client.post("/v1/environments/nope/rebuild")).status_code == 404
        await client.post("/v1/environments/apply", json={"name": "pkg", "packages": {"pip": ["requests"]}})
        await client.app.state.bobos.environments.wait_builds()
        assert "--no-cache" not in calls[-1]
        r = (await client.post("/v1/environments/pkg/rebuild")).json()
        assert r["name"] == "pkg" and r["status"] == "building"
        await client.app.state.bobos.environments.wait_builds()
        assert calls[-1][0] == "build" and "--no-cache" in calls[-1]
        # The build has memory and CPU limits.
        assert calls[-1][1:7] == envmod.BUILD_LIMITS
        assert (await client.get("/v1/environments/pkg")).json()["status"] == "ready"


# -- redaction does not touch the ids the runner needs ------------------------------------


@pytest.mark.parametrize("decision", ["allow", "deny"])
async def test_an_approval_whose_tool_call_id_contains_a_secret_is_delivered(database_url, decision):
    """The runner's tool call id contains a vault value. Events and the API show it redacted; the
    decision still reaches the runner with the raw id."""
    runner = FakeRunner(approval_call_id="call_contains-secret-value-1")
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        assert (await client.put("/v1/secrets/EXTRA_SECRET", json={"value": "secret-value"})).status_code == 200
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "APPROVAL"})).json()
        s = await wait_idle(client, s["id"], reason="awaiting_approval")
        pending = s["pending_approvals"][0]
        assert pending["id"].startswith("apr_")
        assert pending["tool_call_id"] == "call_contains-[secret:EXTRA_SECRET]-1"
        r = await client.post(f"/v1/sessions/{s['id']}/approvals/{pending['id']}", json={"decision": decision})
        assert r.status_code == 200
        s = await wait_idle(client, s["id"])
        assert (s["reason"], s["pending_approvals"]) == ("end_turn", [])
        events = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
        assert "session.error" not in [e["type"] for e in events]
        requested = [e for e in events if e["type"] == "approval.requested"][0]
        assert requested["data"]["approval_id"] == pending["id"]
        assert "secret-value" not in json.dumps(events)
        text = " ".join(e["data"].get("text", "") for e in events)
        assert ("denied" in text) == (decision == "deny")


async def test_short_secret_values_are_refused(database_url):
    async with running_app(make_settings(database_url)) as client:
        r = await client.put("/v1/secrets/BOB_API_KEY", json={"value": "fake"})
        assert r.status_code == 422 and "at least 8 characters" in r.json()["error"]["message"]
        assert (await client.put("/v1/secrets/BOB_API_KEY", json={"value": "8-chars!"})).status_code == 200
