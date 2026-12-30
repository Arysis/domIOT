"""The visitors of the online studio who have an account (ADR 0026).

A member works in a container like any visitor, and one container serves all of the
member's pages. What it holds is copied to the account (accounts.py) a moment after each
change, and copied back into the next container. What a container says is not trusted: it
can only change the projects of its own member.
"""

from __future__ import annotations

import re
import sys
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from . import accounts, editor, studio

if TYPE_CHECKING:
    from .online import Server, Visitor

SAVE_AFTER_S = 1.0  # after a change: several in a row are one saving
# The commands of a page that change its projects
CHANGES = frozenset(
    ("save", "write_file", "delete_file", "new_scenario", "new_project", "import_project",
     "rename_project", "duplicate_project", "delete_project", "restore_project", "run_start",
     "send_build")
)  # fmt: skip
MAX_LISTED = 100  # projects of a container: what a hostile one can make this server ask
_DIGEST = re.compile(r"[0-9a-f]{64}")

# What a command gives the page, and what to do once the page has it
Answer = tuple[dict[str, Any], Callable[[], None] | None]


class Members:
    def __init__(self, server: Server, kept: accounts.Accounts):
        self.server, self.accounts = server, kept
        self.commands: dict[str, Callable[[dict[str, Any], str], Answer]] = {
            "sign_up": self._sign_up,
            "log_in": self._log_in,
            "recover": self._recover,
            "change_password": self._change_password,
            "delete_account": self._delete_account,
            "log_out": self._log_out,
        }
        threading.Thread(target=self._save_changes, daemon=True).start()

    def answer(self, message: dict[str, Any], address: str) -> Answer:
        """One of the commands above. After it the page connects again, with its session."""
        try:
            return self.commands[str(message["cmd"])](message, address)
        except accounts.AccountError as exc:
            raise editor.EditorError(str(exc)) from None

    def _opened(self, account: accounts.Account, **more: Any) -> dict[str, Any]:
        return {"session": self.accounts.open_session(account), "name": account.name, **more}

    def _sign_up(self, message: dict[str, Any], address: str) -> Answer:
        account, code = self.accounts.sign_up(
            _text(message, "name").strip(), _text(message, "password"), address
        )
        return self._opened(account, code=code), None

    def _log_in(self, message: dict[str, Any], address: str) -> Answer:
        account = self.accounts.log_in(
            _text(message, "name").strip(), _text(message, "password"), address
        )
        return self._opened(account), None

    def _recover(self, message: dict[str, Any], address: str) -> Answer:
        account, code = self.accounts.recover(
            _text(message, "name").strip(), _text(message, "code"),
            _text(message, "password"), address,
        )  # fmt: skip
        return self._opened(account, code=code), lambda: self._leave(account)

    def _change_password(self, message: dict[str, Any], address: str) -> Answer:
        account = self._member(message)
        self.accounts.change_password(
            account, _text(message, "password"), _text(message, "new"), address
        )
        return self._opened(account), lambda: self._leave(account)

    def _delete_account(self, message: dict[str, Any], address: str) -> Answer:
        account = self._member(message)
        self.accounts.delete(account, _text(message, "password"), address)
        return {}, lambda: self._leave(account)

    def _log_out(self, message: dict[str, Any], address: str) -> Answer:
        """The pages of this browser leave; the member's other devices stay."""
        session = _text(message, "session")
        account = self.accounts.session(session)
        self.accounts.log_out(session)
        visitor = self.visitor(account) if account else None
        if visitor is None:
            return {}, None
        return {}, lambda: self.server.dismiss(visitor, session)

    def _member(self, message: dict[str, Any]) -> accounts.Account:
        account = self.accounts.session(_text(message, "session"))
        if account is None:
            raise accounts.AccountError("log in again")
        return account

    def _leave(self, account: accounts.Account) -> None:
        """Every page of the member connects again, with a session that is still good."""
        visitor = self.visitor(account)
        if visitor is not None:
            self.save(visitor)
            self.server.end(visitor)

    # The projects

    def visitor(self, account: accounts.Account) -> Visitor | None:
        with self.server.lock:
            every = list(self.server.visitors.values())
        return next((v for v in every if v.account == account), None)

    def take_over(self, stranger: Visitor, account: accounts.Account) -> dict[str, str]:
        """What was made before logging in goes to the account: {name: its name there}."""
        already = self.visitor(account)
        if already is not None:
            self.save(already)  # the names it has just given are taken
        moved = {}
        with stranger.saving:
            for name, (digest, changed) in self._digests(stranger).items():
                found = accounts.Project(name, digest, changed, self._zip(stranger, name))
                moved[name] = self.accounts.add(account, found).name
        self.server.end(stranger)
        return moved

    def fill(self, visitor: Visitor) -> None:
        """The account's projects that its container does not have yet."""
        assert visitor.account is not None
        with visitor.saving:
            for project in self.accounts.projects(visitor.account):
                if project.name in visitor.saved:
                    continue
                try:
                    self.server.ask(visitor, "take_in", name=project.name, zip=project.zip,
                                    changed=project.changed)  # fmt: skip
                except editor.EditorError as exc:  # it stays in the account as it is
                    print(f"A project was not given to its container: {exc}", file=sys.stderr)
                else:
                    visitor.saved[project.name] = project.digest

    def save(self, visitor: Visitor) -> str:
        """The account gets what changed in the container. Returns why it could not: it is
        tried again at the next change, and when the visit ends."""
        account = visitor.account
        if account is None or (visitor.changed is None and not visitor.unsaved):
            return ""
        with visitor.saving:
            visitor.changed, visitor.unsaved = None, True
            try:
                self._copy(visitor, account)
            except (editor.EditorError, accounts.AccountError, OSError) as exc:
                return str(exc)
            visitor.unsaved = False
        return ""

    def _copy(self, visitor: Visitor, account: accounts.Account) -> None:
        here = self._digests(visitor)
        refused: accounts.AccountError | None = None

        def keep_changed() -> None:
            nonlocal refused
            refused = None
            for name, (digest, changed) in here.items():
                if visitor.saved.get(name) == digest:
                    continue
                project = accounts.Project(name, digest, changed, self._zip(visitor, name))
                try:
                    self.accounts.save(account, project)
                except accounts.AccountError as exc:
                    refused = exc
                else:
                    visitor.saved[name] = digest

        keep_changed()
        gone = [name for name in visitor.saved if name not in here]
        for name in gone:  # after the savings: a renamed project is never nowhere
            self.accounts.forget(account, name)
            del visitor.saved[name]
        if refused and gone:  # they made room
            keep_changed()
        if refused:
            raise refused

    def _digests(self, visitor: Visitor) -> dict[str, tuple[str, float]]:
        said: Any = self.server.ask(visitor, "digests").get("projects")
        out: dict[str, tuple[str, float]] = {}
        try:
            if len(said) > MAX_LISTED:
                raise ValueError("too many projects")
            for name, (digest, changed) in said.items():
                if not studio.valid_name(name) or not _DIGEST.fullmatch(digest):
                    raise ValueError(name)
                out[name] = (digest, min(max(float(changed), 0.0), time.time()))
        except (AttributeError, TypeError, ValueError):
            raise editor.EditorError("the studio gave no list of its projects") from None
        return out

    def _zip(self, visitor: Visitor, name: str) -> str:
        packed = self.server.ask(visitor, "export_project", name=name).get("zip")
        if not isinstance(packed, str):
            raise editor.EditorError(f"the studio did not give {name}")
        return packed

    def _save_changes(self) -> None:
        while not self.server.closing.wait(SAVE_AFTER_S / 4):
            now = time.monotonic()
            with self.server.lock:
                due = [
                    v
                    for v in self.server.visitors.values()
                    if v.changed is not None
                    and now - v.changed > SAVE_AFTER_S
                    and not v.saving.locked()
                ]
            for visitor in due:
                # Each on its own: a container that does not answer holds nobody else
                threading.Thread(target=self._save_and_say, args=(visitor,), daemon=True).start()

    def _save_and_say(self, visitor: Visitor) -> None:
        why = self.save(visitor)
        if visitor.changed is None:  # else more changed meanwhile: it is said after that
            self.server.tell(visitor, {"msg": "account_saved", "error": why})


def _text(message: dict[str, Any], key: str) -> str:
    return str(message.get(key) or "")
