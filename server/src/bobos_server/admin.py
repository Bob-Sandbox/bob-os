"""`bobos-admin`: the operator's tool (docs/DISTRIBUTION.md section 4).

It works on the database and the configuration directly, without the API, so it also works
when the server does not start. Only `token create`, `key create` and `vault create-key` print a
secret, once.

    bobos-admin migrate
    bobos-admin token create
    bobos-admin key create --project <name> --name <name> --role <role>
    bobos-admin vault create-key
    bobos-admin vault rotate-key --new-key-file <file>
    bobos-admin doctor
    bobos-admin backup --out <file|->
    bobos-admin restore --in <file|->
    bobos-admin version
    bobos-admin health
"""

from __future__ import annotations

import argparse
import asyncio
import os
import secrets as pysecrets
import shutil
import subprocess
import sys
from typing import Callable, Sequence

from cryptography.fernet import Fernet
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from bobos_server import __version__, db, engine as eng, migrations, projects, vault
from bobos_server.errors import ApiError
from bobos_server.config import ConfigError, Settings
from bobos_server.versioncheck import image_version

# The schemas whose content Bob OS owns: its own tables and Agno's (agents, sessions, runs).
BACKUP_SCHEMAS = ("bobos", "agno")
ROOTFUL_WARNING = (
    "the engine runs as root (rootful). The server container holds its socket, so a process that takes "
    "over the server container controls the engine, and every container on this host, as root. "
    "Use rootless Podman for production (docs/operate/deploy.md)"
)


class Failure(Exception):
    """An operator error: printed as one message, exit code 1."""


def _settings(need_secrets: bool) -> Settings:
    try:
        return Settings.from_env(need_secrets=need_secrets)
    except ConfigError as error:
        raise Failure(str(error)) from None


def _engine(settings: Settings):
    return db.make_engine(settings.database_url, pool=False)


def _db_error(error: OperationalError) -> Failure:
    return Failure(f"The database does not answer: {str(error.orig).strip()}")


def cmd_migrate(args: argparse.Namespace) -> int:
    import time

    engine = _engine(_settings(need_secrets=False))
    deadline = time.monotonic() + args.wait
    try:
        while True:
            try:
                done = migrations.migrate(engine)
                break
            except OperationalError as error:
                if time.monotonic() >= deadline:
                    raise _db_error(error) from None
                print("waiting for the database ...", file=sys.stderr)
                time.sleep(2)
    except migrations.SchemaError as error:
        raise Failure(str(error)) from None
    finally:
        engine.dispose()
    for line in done:
        print(f"applied {line}")
    print(f"schema version {migrations.LATEST}" + ("" if done else " (already up to date)"))
    return 0


def cmd_token_create(args: argparse.Namespace) -> int:
    print("bobos_" + pysecrets.token_urlsafe(32))
    return 0


def cmd_key_create(args: argparse.Namespace) -> int:
    """The first key of a project, when no installation key is at hand (docs/PROJECTS.md section 5)."""
    engine = _engine(_settings(need_secrets=False))
    try:
        migrations.require_latest(engine)
        store = projects.Projects(engine)
        if not store.is_open(args.project):
            raise Failure(f"Project {args.project!r} does not exist or is archived")
        key = store.create_key(args.project, args.name, args.role)
    except OperationalError as error:
        raise _db_error(error) from None
    except migrations.SchemaError as error:
        raise Failure(str(error)) from None
    except ApiError as error:
        raise Failure(error.message) from None
    finally:
        engine.dispose()
    print(f"created key {key['id']} ({key['role']}) named {key['name']} in project {args.project}; "
          "the token is shown only now:", file=sys.stderr)
    print(key["token"])
    return 0


def cmd_vault_create_key(args: argparse.Namespace) -> int:
    print(Fernet.generate_key().decode())
    return 0


def _read_key(path: str) -> str:
    try:
        text = sys.stdin.read() if path == "-" else open(path, encoding="utf-8").read()
    except OSError as error:
        raise Failure(f"Cannot read {path}: {error.strerror}") from None
    key = text.strip()
    try:
        Fernet(key.encode())
    except (ValueError, TypeError):
        raise Failure(f"{path} does not hold a valid vault key; create one with `bobos-admin vault create-key`") from None
    return key


def cmd_vault_rotate_key(args: argparse.Namespace) -> int:
    settings = _settings(need_secrets=False)
    if not settings.vault_key:
        raise Failure("BOBOS_VAULT_KEY (or BOBOS_VAULT_KEY_FILE) must hold the current key")
    new_key = _read_key(args.new_key_file)
    engine = _engine(settings)
    try:
        migrations.require_latest(engine)
        rotated, already = vault.rotate(engine, settings.vault_key, new_key)
    except OperationalError as error:
        raise _db_error(error) from None
    except (migrations.SchemaError, RuntimeError) as error:
        raise Failure(str(error)) from None
    finally:
        engine.dispose()
    print(f"re-encrypted {rotated} secrets" + (f" ({already} were already under the new key)" if already else ""))
    print("Now put the new key in BOBOS_VAULT_KEY (or its file) and restart the server.")
    return 0


def _check(results: list[tuple[bool, str, str]], name: str, fn: Callable[[], str]) -> bool:
    try:
        results.append((True, name, fn()))
        return True
    except Exception as error:  # every check reports, none stops the others
        results.append((False, name, str(error).strip() or type(error).__name__))
        return False


def cmd_doctor(args: argparse.Namespace) -> int:
    results: list[tuple[bool, str, str]] = []
    holder: dict[str, Settings] = {}

    def config() -> str:
        holder["s"] = Settings.from_env()
        s = holder["s"]
        return f"stack {s.project}, backend {s.sandbox_backend}, sandbox image {s.sandbox_image}"

    if not _check(results, "configuration", config):
        try:
            holder["s"] = Settings.from_env(need_secrets=False)
        except ConfigError:
            pass
    settings = holder.get("s")
    if settings is not None:
        engine = _engine(settings)

        def database() -> str:
            try:
                version = migrations.status(engine)
            except OperationalError as error:
                raise _db_error(error) from None
            migrations.require_latest(engine)
            found = projects.Projects(engine).list()
            keys = sum(p["members"] for p in found)
            return f"reachable, schema version {version}, {len(found)} projects, {keys} active keys"

        def secrets() -> str:
            if not settings.vault_key:
                raise RuntimeError("no vault key")
            count = vault.Vault(engine, settings.vault_key).open_all()
            return f"{count} secrets open with BOBOS_VAULT_KEY"

        if _check(results, "database", database):
            _check(results, "vault", secrets)
        engine.dispose()

        binary = eng.detect(settings.engine)

        def engine_check() -> str:
            code, out = asyncio.run(eng.run(binary, "version", timeout=15))
            if code != 0:
                raise RuntimeError(f"{binary} does not reach the engine socket: {out.strip()[-300:]}")
            return f"{binary} answers"

        def image_check() -> str:
            labels = asyncio.run(eng.image_labels(binary, settings.sandbox_image))
            if labels is None:
                raise RuntimeError(f"{settings.sandbox_image} is not present; pull it (compose.sandboxes.yaml does)")
            found = image_version(labels)
            if found is None:
                return f"{settings.sandbox_image} present, without a version label"
            if found != __version__ and not settings.allow_version_mismatch:
                raise RuntimeError(f"{settings.sandbox_image} is version {found}, the server is {__version__}")
            return f"{settings.sandbox_image} present, version {found}"

        if settings.runner != "fake" and _check(results, "engine", engine_check):
            _check(results, "sandbox image", image_check)
            rootless = asyncio.run(eng.rootless(binary))
            if rootless is False:
                results.append((None, "engine mode", ROOTFUL_WARNING))
    for ok, name, detail in results:
        print(f"{'ok  ' if ok else 'WARN' if ok is None else 'FAIL'}  {name}: {detail}")
    return 0 if results and all(ok is not False for ok, _, _ in results) else 1


def _pg_env(settings: Settings) -> dict[str, str]:
    """libpq settings for pg_dump and pg_restore. The password goes in the environment, never in argv."""
    url = make_url(settings.database_url)
    env = dict(os.environ)
    env.update({"PGHOST": url.host or "localhost", "PGPORT": str(url.port or 5432),
                "PGUSER": url.username or "", "PGDATABASE": url.database or ""})
    if url.password:
        env["PGPASSWORD"] = str(url.password)
    return env


def _tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise Failure(f"{name} is not installed here. Run bobos-admin inside the server image, which has it.")
    return path


def cmd_backup(args: argparse.Namespace) -> int:
    settings = _settings(need_secrets=False)
    command = [_tool("pg_dump"), "--format=custom", "--no-owner"]
    command += [f"--schema={s}" for s in BACKUP_SCHEMAS]
    if args.out != "-":
        command += ["--file", args.out]
    code = subprocess.call(command, env=_pg_env(settings))  # with --out -, the dump goes to stdout
    if code != 0:
        raise Failure(f"pg_dump failed (exit {code})")
    if args.out != "-":
        print(f"wrote {args.out} (schemas {', '.join(BACKUP_SCHEMAS)})", file=sys.stderr)
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    """The backup becomes SQL (pg_restore), and psql runs it after dropping the schemas, all in one
    transaction: a failure leaves the database as it was."""
    settings = _settings(need_secrets=False)
    restore, psql = _tool("pg_restore"), _tool("psql")
    env = _pg_env(settings)
    source = sys.stdin.buffer if args.input == "-" else None
    try:
        dump = subprocess.run([restore, "--no-owner", "--file", "-", *([] if source else [args.input])],
                              stdin=source, capture_output=True, env=env)
    except OSError as error:
        raise Failure(f"Cannot read {args.input}: {error}") from None
    if dump.returncode != 0:
        raise Failure(f"{args.input} is not a Bob OS backup: {dump.stderr.decode(errors='replace').strip()[-300:]}")
    drop = f"DROP SCHEMA IF EXISTS {', '.join(BACKUP_SCHEMAS)} CASCADE;\n".encode()
    run = subprocess.run([psql, "--quiet", "--no-psqlrc", "--single-transaction", "-v", "ON_ERROR_STOP=1",
                          "--file", "-"], input=drop + dump.stdout, capture_output=True, env=env)
    if run.returncode != 0:
        raise Failure("The restore failed and the database is unchanged: "
                      + run.stderr.decode(errors="replace").strip()[-500:])
    engine = _engine(settings)
    try:
        version = migrations.status(engine)
    finally:
        engine.dispose()
    print(f"restored {args.input}; schema version {version}", file=sys.stderr)
    if version != migrations.LATEST:
        print("Run `bobos-admin migrate` before you start the server.", file=sys.stderr)
    return 0


def cmd_version(args: argparse.Namespace) -> int:
    print(f"server {__version__}")
    print(f"schema needed {migrations.LATEST}")
    try:
        settings = Settings.from_env(need_secrets=False)
    except ConfigError:
        print("schema in database: unknown (no database configured)")
        return 0
    engine = _engine(settings)
    try:
        version = migrations.status(engine)
        print("schema in database: " + ("none" if version is None else "pre-0.2" if version == 0 else str(version)))
    except OperationalError:
        print("schema in database: unknown (the database does not answer)")
    finally:
        engine.dispose()
    return 0


def cmd_health(args: argparse.Namespace) -> int:
    """The container health check: exit 0 when the server in this container answers /v1/health.

    The image and the compose file call it as `bobos-admin health`, with no argument that holds a
    space: podman with the docker-compose provider splits a health check command at spaces.
    """
    import json
    import urllib.request

    port = os.environ.get("BOBOS_PORT") or "7700"
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/health", timeout=args.timeout) as response:
            status = json.load(response).get("status")
    except (OSError, ValueError) as error:
        print(f"bobos-admin: the server does not answer: {error}", file=sys.stderr)
        return 1
    if status != "ok":
        print(f"bobos-admin: the server answers with status {status!r}", file=sys.stderr)
        return 1
    print("ok")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bobos-admin", description="Operate a Bob OS installation.")
    sub = p.add_subparsers(dest="command", required=True)
    migrate = sub.add_parser("migrate", help="create or update the database schema (safe to run again)")
    migrate.add_argument("--wait", type=int, default=0, metavar="SECONDS",
                         help="retry while the database does not answer, at most this long")
    migrate.set_defaults(fn=cmd_migrate)
    token = sub.add_parser("token", help="API tokens").add_subparsers(dest="action", required=True)
    token.add_parser("create", help="print a new API token").set_defaults(fn=cmd_token_create)
    key = sub.add_parser("key", help="project keys").add_subparsers(dest="action", required=True)
    key_create = key.add_parser("create", help="create a key of a project and print its token once")
    key_create.add_argument("--project", required=True, help="the project, which must exist")
    key_create.add_argument("--name", required=True, help="the member's name")
    key_create.add_argument("--role", required=True, choices=projects.ROLES)
    key_create.set_defaults(fn=cmd_key_create)
    vault_p = sub.add_parser("vault", help="the vault key").add_subparsers(dest="action", required=True)
    vault_p.add_parser("create-key", help="print a new vault key").set_defaults(fn=cmd_vault_create_key)
    rotate = vault_p.add_parser("rotate-key", help="encrypt every secret again with a new key")
    rotate.add_argument("--new-key-file", required=True, help="file with the new key ('-' for stdin)")
    rotate.set_defaults(fn=cmd_vault_rotate_key)
    sub.add_parser("doctor", help="check the database, the engine, the sandbox image and the configuration"
                   ).set_defaults(fn=cmd_doctor)
    backup = sub.add_parser("backup", help="write the Bob OS database content to one file")
    backup.add_argument("--out", required=True, help="the file ('-' for stdout)")
    backup.set_defaults(fn=cmd_backup)
    restore = sub.add_parser("restore", help="replace the Bob OS database content from a backup (stop the server first)")
    restore.add_argument("--in", dest="input", required=True, help="the file ('-' for stdin)")
    restore.set_defaults(fn=cmd_restore)
    sub.add_parser("version", help="the server version and the schema version").set_defaults(fn=cmd_version)
    health = sub.add_parser("health", help="exit 0 when the server in this container answers /v1/health (the health check)")
    health.add_argument("--timeout", type=float, default=4, metavar="SECONDS", help="how long to wait for the answer")
    health.set_defaults(fn=cmd_health)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.fn(args)
    except Failure as error:
        print(f"bobos-admin: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
