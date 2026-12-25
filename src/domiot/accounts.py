"""The accounts of the online studio (ADR 0026): a name, a password and the projects.

Optional, and little is kept: no e-mail address, so a recovery code replaces the letter
that would give a new password. Passwords, recovery codes and session tokens are stored as
digests: who reads the file cannot log in with it. A project is the zip its container
gave: it is not opened here, and goes back to containers of its owner only.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import re
import secrets
import sqlite3
import sys
import threading
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from . import studio

NAME = re.compile(r"[^\W_][\w.-]{1,30}[^\W_]")
PASSWORD_CHARS = (10, 200)
SESSION_S = 30 * 86400
PROJECTS = 30  # of one account
FAILURES = 10  # wrong passwords in WINDOW_S, from one address
# On one account, from everywhere: enough that a stranger alone does not shut its owner out
FAILURES_BY_ACCOUNT = 100
WINDOW_S = 600.0
NEW_BY_ADDRESS = 5  # accounts in a day
_CODE_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"  # none that look like another

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    -- AUTOINCREMENT: the number of an erased account is not given again
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, key TEXT NOT NULL UNIQUE,
    password BLOB NOT NULL, recovery BLOB NOT NULL, created INTEGER NOT NULL,
    seen INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token BLOB PRIMARY KEY, expires INTEGER NOT NULL,
    account INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS projects (
    account INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    name TEXT NOT NULL, digest TEXT NOT NULL, changed REAL NOT NULL, zip TEXT NOT NULL,
    PRIMARY KEY (account, name)
) WITHOUT ROWID;
"""


class AccountError(Exception):
    """Said to the person, in the page."""


@dataclass(frozen=True)
class Account:
    id: int
    name: str


@dataclass(frozen=True)
class Project:
    name: str
    digest: str
    changed: float
    zip: str  # base64, as the container gave it


class Attempts:
    """How often something was tried lately, by address or by account."""

    def __init__(self, most: int, window_s: float):
        self.most, self.window_s = most, window_s
        self.times: dict[str, list[float]] = {}
        self.lock = threading.Lock()

    def full(self, key: str) -> bool:
        now = time.monotonic()
        with self.lock:
            self.times = {
                k: recent
                for k, times in self.times.items()
                if (recent := [t for t in times if now - t < self.window_s])
            }
            return len(self.times.get(key, ())) >= self.most

    def add(self, key: str) -> None:
        with self.lock:
            self.times.setdefault(key, []).append(time.monotonic())


def _token_digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _key(name: str) -> str:
    """Two names that differ by their capitals are the same one."""
    return name.casefold()


class Accounts:
    def __init__(self, file: Path, clock: Callable[[], float] = time.time):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.touch(mode=0o600)
        self.file, self.clock = file, clock
        self.lock = threading.Lock()  # one connection, used by every page's thread
        self.db = sqlite3.connect(file, check_same_thread=False, isolation_level=None)
        self.db.executescript(
            "PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;PRAGMA secure_delete=ON;" + SCHEMA
        )
        self.hashing = threading.Semaphore(2)  # each takes 32 MB
        self.failures = Attempts(FAILURES, WINDOW_S)  # by address
        self.guesses = Attempts(FAILURES_BY_ACCOUNT, WINDOW_S)  # by account
        self.created = Attempts(NEW_BY_ADDRESS, 86400)
        self.nobody = self._hash("nobody")  # as long to refuse, whether the name exists or not

    def close(self) -> None:
        with self.lock:
            self.db.close()

    def _do(self, sql: str, *values: object) -> list[tuple]:
        try:
            with self.lock, closing(self.db.execute(sql, values)) as found:
                return found.fetchall()
        except sqlite3.IntegrityError:  # the caller's: a name that is taken
            raise
        except sqlite3.Error as exc:  # a full disk, a file that went
            print(f"The accounts' file: {exc}", file=sys.stderr, flush=True)
            raise AccountError("the accounts do not answer: try again in a moment") from None

    # Secrets

    def _hash(self, secret: str, salt: bytes | None = None) -> bytes:
        salt = salt or secrets.token_bytes(16)
        with self.hashing:
            made = hashlib.scrypt(secret.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=2**26)
        return salt + made

    def _is(self, secret: str, kept: bytes) -> bool:
        return hmac.compare_digest(self._hash(secret, kept[:16]), kept)

    def _new_password(self, name: str, password: str) -> bytes:
        least, most = PASSWORD_CHARS
        if not least <= len(password) <= most:
            raise AccountError(f"the password needs {least} characters or more")
        if _key(password) == _key(name) or len(set(password)) < 4:
            raise AccountError("this password is too easy to guess")
        return self._hash(password)

    def _new_code(self) -> tuple[str, bytes]:
        letters = "".join(secrets.choice(_CODE_LETTERS) for _ in range(20))
        return "-".join(re.findall(".{5}", letters)), self._hash(letters)

    def _check(self, name: str, secret: str, column: str, address: str) -> Account:
        """The account whose password (or recovery code) this is."""
        if self.failures.full(address) or self.guesses.full(_key(name)):
            raise AccountError("too many wrong passwords: wait ten minutes")
        assert column in ("password", "recovery")
        found = self._do(f"SELECT id, name, {column} FROM accounts WHERE key = ?", _key(name))
        right = self._is(secret[: PASSWORD_CHARS[1]], found[0][2] if found else self.nobody)
        if not found or not right:
            self.failures.add(address)
            self.guesses.add(_key(name))
            raise AccountError(
                "wrong name or password" if column == "password" else "wrong name or code"
            )
        return Account(found[0][0], found[0][1])

    # Accounts

    def sign_up(self, name: str, password: str, address: str = "") -> tuple[Account, str]:
        """The account and its recovery code, which is shown once."""
        if not NAME.fullmatch(name):
            raise AccountError(
                "a name is 3 to 32 letters and digits, with - . or _ between them if you like"
            )
        if self.created.full(address):
            raise AccountError("too many new accounts from this address today")
        digest = self._new_password(name, password)
        code, code_digest = self._new_code()
        now = int(self.clock())
        try:
            [(number,)] = self._do(
                "INSERT INTO accounts (name, key, password, recovery, created, seen) "
                "VALUES (?, ?, ?, ?, ?, ?) RETURNING id",
                name, _key(name), digest, code_digest, now, now,
            )  # fmt: skip
        except sqlite3.IntegrityError:
            raise AccountError("this name is taken") from None
        self.created.add(address)
        return Account(number, name), code

    def log_in(self, name: str, password: str, address: str = "") -> Account:
        return self._check(name, password, "password", address)

    def recover(
        self, name: str, code: str, password: str, address: str = ""
    ) -> tuple[Account, str]:
        """A new password with the recovery code; the code is replaced by a new one."""
        letters = re.sub(r"[\s-]", "", code.lower())
        account = self._check(name, letters, "recovery", address)
        digest = self._new_password(account.name, password)
        new, new_digest = self._new_code()
        self._do("UPDATE accounts SET password = ?, recovery = ? WHERE id = ?",
                 digest, new_digest, account.id)  # fmt: skip
        self.log_out_everywhere(account)
        return account, new

    def change_password(self, account: Account, old: str, new: str, address: str = "") -> None:
        self._check(account.name, old, "password", address)
        self._do("UPDATE accounts SET password = ? WHERE id = ?",
                 self._new_password(account.name, new), account.id)  # fmt: skip
        self.log_out_everywhere(account)

    def delete(self, account: Account, password: str, address: str = "") -> None:
        """The account, its sessions and its projects, for good."""
        self._check(account.name, password, "password", address)
        self._do("DELETE FROM accounts WHERE id = ?", account.id)
        # Not left in the file's free pages (secure_delete), nor in the journal
        with self.lock, contextlib.suppress(sqlite3.Error):
            self.db.execute("VACUUM")
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()

    # Sessions: what a browser keeps

    def open_session(self, account: Account) -> str:
        token = secrets.token_urlsafe(32)
        now = int(self.clock())
        self._do("DELETE FROM sessions WHERE expires <= ?", now)
        self._do("INSERT INTO sessions (token, expires, account) VALUES (?, ?, ?)",
                 _token_digest(token), now + SESSION_S, account.id)  # fmt: skip
        return token

    def session(self, token: str) -> Account | None:
        """Whose it is. Used, it lasts longer."""
        if not token:
            return None
        now = int(self.clock())
        digest = _token_digest(token)
        found = self._do(
            "SELECT a.id, a.name FROM sessions s JOIN accounts a ON a.id = s.account "
            "WHERE s.token = ? AND s.expires > ?", digest, now,
        )  # fmt: skip
        if not found:
            return None
        self._do("UPDATE sessions SET expires = ? WHERE token = ?", now + SESSION_S, digest)
        self._do("UPDATE accounts SET seen = ? WHERE id = ?", now, found[0][0])
        return Account(*found[0])

    def log_out(self, token: str) -> None:
        self._do("DELETE FROM sessions WHERE token = ?", _token_digest(token))

    def log_out_everywhere(self, account: Account) -> None:
        self._do("DELETE FROM sessions WHERE account = ?", account.id)

    # Projects

    def projects(self, account: Account) -> list[Project]:
        return [
            Project(*row)
            for row in self._do(
                "SELECT name, digest, changed, zip FROM projects WHERE account = ? ORDER BY name",
                account.id,
            )
        ]

    def save(self, account: Account, project: Project) -> None:
        # A bigger one would not open again
        if len(project.zip) > studio.MAX_ZIP * 4 // 3 + 4:
            raise AccountError(f"{project.name} is too big to be saved")
        # In one statement: two savings at once do not pass the limit together
        saved = self._do(
            "INSERT INTO projects (account, name, digest, changed, zip) "
            "SELECT id, ?2, ?3, ?4, ?5 FROM accounts WHERE id = ?1 AND ("
            " EXISTS (SELECT 1 FROM projects WHERE account = ?1 AND name = ?2) OR"
            " (SELECT count(*) FROM projects WHERE account = ?1) < ?6) "
            "ON CONFLICT (account, name) DO UPDATE SET"
            " digest = excluded.digest, changed = excluded.changed, zip = excluded.zip "
            "RETURNING name",
            account.id, project.name, project.digest, project.changed, project.zip, PROJECTS,
        )  # fmt: skip
        if not saved:
            raise AccountError(f"an account keeps {PROJECTS} projects at most: delete one first")

    def forget(self, account: Account, name: str) -> None:
        self._do("DELETE FROM projects WHERE account = ? AND name = ?", account.id, name)

    def add(self, account: Account, project: Project) -> Project:
        """A project made before logging in: under its name, or the next one that is free."""
        kept = {p.name: p.digest for p in self.projects(account)}
        name, number = project.name, 2
        while name in kept and kept[name] != project.digest:
            name = f"{project.name[:28].rstrip('-')}-{number}"
            number += 1
        added = Project(name, project.digest, project.changed, project.zip)
        self.save(account, added)
        return added
