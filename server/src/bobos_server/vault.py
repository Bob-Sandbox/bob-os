"""The vault: secrets encrypted with Fernet under BOBOS_VAULT_KEY. Values are never returned."""

from __future__ import annotations

import re
from typing import Any, Iterable

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine

from bobos_server import db
from bobos_server.errors import ApiError

NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")
MAX_VALUE = 64 * 1024
# Shorter values would redact ordinary words and digits all over the log.
MIN_REDACT = 4
# The shortest value `set` accepts: a short value would be replaced inside ordinary words and ids.
MIN_VALUE = 8


def check_name(name: str) -> None:
    if not NAME.fullmatch(name) or len(name) > 128:
        raise ApiError(422, "invalid_name", f"Secret name {name!r} must match [A-Z][A-Z0-9_]*")


class Vault:
    def __init__(self, engine: Engine, key: str) -> None:
        try:
            self._fernet = Fernet(key.encode() if isinstance(key, str) else key)
        except (ValueError, TypeError) as error:
            raise RuntimeError("BOBOS_VAULT_KEY is not a valid Fernet key") from error
        self.engine = engine

    def set(self, name: str, value: str) -> dict:
        check_name(name)
        if not isinstance(value, str) or not value:
            raise ApiError(422, "invalid_value", "Secret value must be a nonempty string")
        if len(value) < MIN_VALUE:
            raise ApiError(422, "invalid_value",
                           f"Secret value must be at least {MIN_VALUE} characters: every stored value is replaced "
                           "with [secret:NAME] wherever it appears, and a short one would also hit ordinary words")
        if len(value.encode()) > MAX_VALUE:
            raise ApiError(422, "invalid_value", "Secret value is larger than 64 KB")
        updated = db.now()
        stmt = insert(db.secrets).values(name=name, ciphertext=self._fernet.encrypt(value.encode()), updated_at=updated)
        stmt = stmt.on_conflict_do_update(
            index_elements=["name"], set_={"ciphertext": stmt.excluded.ciphertext, "updated_at": updated}
        )
        with self.engine.begin() as conn:
            conn.execute(stmt)
        return {"name": name, "updated_at": db.iso(updated)}

    def list(self) -> list[dict]:
        with self.engine.connect() as conn:
            rows = conn.execute(select(db.secrets.c.name, db.secrets.c.updated_at).order_by(db.secrets.c.name))
            return [{"name": r.name, "updated_at": db.iso(r.updated_at)} for r in rows]

    def delete(self, name: str) -> bool:
        check_name(name)
        with self.engine.begin() as conn:
            return conn.execute(delete(db.secrets).where(db.secrets.c.name == name)).rowcount > 0

    def exists(self, name: str) -> bool:
        with self.engine.connect() as conn:
            return conn.execute(select(db.secrets.c.name).where(db.secrets.c.name == name)).first() is not None

    def values(self, names: Iterable[str] | None = None) -> dict[str, str]:
        """Decrypted values, for building a sandbox's environment and the redactor. Server-internal."""
        query = select(db.secrets.c.name, db.secrets.c.ciphertext)
        if names is not None:
            query = query.where(db.secrets.c.name.in_(list(names)))
        result: dict[str, str] = {}
        with self.engine.connect() as conn:
            for row in conn.execute(query):
                try:
                    result[row.name] = self._fernet.decrypt(row.ciphertext).decode()
                except InvalidToken as error:
                    raise ApiError(500, "vault_key_mismatch", f"Secret {row.name} cannot be decrypted with BOBOS_VAULT_KEY") from error
        return result


def rotate(engine: Engine, old_key: str, new_key: str) -> tuple[int, int]:
    """Encrypt every secret again under `new_key`, in one transaction: all or none.

    A secret that already opens with the new key (a second run before the operator changed the
    setting) is left as it is. A secret that opens with neither key stops the rotation, and
    nothing changes. Returns (rotated, already under the new key).
    """
    try:
        old, new = Fernet(old_key.encode()), Fernet(new_key.encode())
    except (ValueError, TypeError) as error:
        raise RuntimeError("A vault key is not valid (32 url-safe base64 bytes)") from error
    rotated = already = 0
    with engine.begin() as conn:
        rows = conn.execute(select(db.secrets.c.name, db.secrets.c.ciphertext).with_for_update()).all()
        for row in rows:
            try:
                plain = old.decrypt(row.ciphertext)
            except InvalidToken:
                try:
                    new.decrypt(row.ciphertext)
                except InvalidToken:
                    raise RuntimeError(f"Secret {row.name} opens with neither the current nor the new key; "
                                       "nothing was changed") from None
                already += 1
                continue
            conn.execute(db.secrets.update().where(db.secrets.c.name == row.name)
                         .values(ciphertext=new.encrypt(plain), updated_at=db.now()))
            rotated += 1
    return rotated, already


class Redactor:
    """Replaces every secret value in text and JSON with `[secret:NAME]`."""

    def __init__(self, values: dict[str, str]) -> None:
        # Longest first, so a value that contains another is replaced whole.
        self._pairs = sorted(
            ((v, f"[secret:{k}]") for k, v in values.items() if v and len(v) >= MIN_REDACT),
            key=lambda pair: -len(pair[0]),
        )

    def text(self, value: str) -> str:
        for secret, mark in self._pairs:
            if secret in value:
                value = value.replace(secret, mark)
        return value

    def bytes(self, value: bytes) -> bytes:
        for secret, mark in self._pairs:
            value = value.replace(secret.encode(), mark.encode())
        return value

    def __call__(self, value: Any) -> Any:
        if not self._pairs:
            return value
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {self.text(k) if isinstance(k, str) else k: self(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self(v) for v in value]
        return value


class StreamRedactor:
    """Redacts a text stream that arrives in chunks, so a secret split across chunks never leaves.

    Each chunk is joined to the held-back text and redacted; the longest tail that could still be
    the start of a secret is held back, everything before it is released at once. `flush` releases
    the rest (at a message boundary or the end of the turn).
    """

    def __init__(self, redactor: Redactor) -> None:
        self.redactor = redactor
        self._secrets = [secret for secret, _ in redactor._pairs]
        self._held = ""

    def feed(self, chunk: str) -> str:
        text = self.redactor.text(self._held + chunk)
        keep = 0
        for secret in self._secrets:
            for k in range(min(len(secret) - 1, len(text)), keep, -1):
                if text.endswith(secret[:k]):
                    keep = k
                    break
        self._held = text[len(text) - keep:] if keep else ""
        return text[: len(text) - keep]

    def flush(self) -> str:
        held, self._held = self._held, ""
        return self.redactor.text(held)
