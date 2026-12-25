"""The accounts of the online studio: what is kept, what is refused, and the projects that
follow their member from one container to the next."""

from __future__ import annotations

import sqlite3
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from test_online import HOST, Browser, _wait

from domiot import accounts, members, online

GOOD = "lampe de chevet"


class Clock:
    now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def kept(tmp_path: Path, clock: Clock) -> Iterator[accounts.Accounts]:
    a = accounts.Accounts(tmp_path / "data" / "accounts.db", clock)
    yield a
    a.close()


def _project(name: str = "lampe", digest: str = "a" * 64, zip_: str = "UEs=") -> accounts.Project:
    return accounts.Project(name, digest, 1.0, zip_)


def test_an_account_opens_with_its_password_only(kept: accounts.Accounts) -> None:
    made, _ = kept.sign_up("Zoé_31", GOOD)
    assert kept.log_in("zoÉ_31", GOOD) == made
    for name, password in (("Zoé_31", "another one"), ("nobody", GOOD), ("Zoé_31", "")):
        with pytest.raises(accounts.AccountError, match="wrong name or password"):
            kept.log_in(name, password)


def test_nothing_secret_is_in_the_file(kept: accounts.Accounts) -> None:
    account, code = kept.sign_up("zoe", GOOD)
    token = kept.open_session(account)
    kept.save(account, _project(zip_="PROJECT"))
    data = b"".join(p.read_bytes() for p in kept.file.parent.iterdir())
    for secret in (GOOD, code, code.replace("-", ""), token):
        assert secret.encode() not in data
    if sys.platform != "win32":
        assert kept.file.stat().st_mode & 0o077 == 0
    kept.delete(account, GOOD)
    data = b"".join(p.read_bytes() for p in kept.file.parent.iterdir())
    assert b"zoe" not in data and b"PROJECT" not in data
    assert kept.session(token) is None


@pytest.mark.parametrize(
    ("name", "password", "why"),
    [
        ("ab", GOOD, "a name is"),
        ("<b>zoe</b>", GOOD, "a name is"),
        ("zoe\n", GOOD, "a name is"),
        ("zoe", "short", "10 characters"),
        ("zoe", "x" * 201, "10 characters"),
        ("zoe", "aaaaaaaaaaaa", "too easy"),
        ("zoe-la-grande", "Zoe-la-grande", "too easy"),
        ("TAKEN", GOOD, "taken"),
    ],
)
def test_what_an_account_cannot_be(
    kept: accounts.Accounts, name: str, password: str, why: str
) -> None:
    kept.sign_up("taken", GOOD)
    with pytest.raises(accounts.AccountError, match=why):
        kept.sign_up(name, password)


def test_guessing_is_stopped(kept: accounts.Accounts, monkeypatch: pytest.MonkeyPatch) -> None:
    kept.failures = accounts.Attempts(3, 600)
    kept.guesses = accounts.Attempts(5, 600)
    kept.sign_up("zoe", GOOD)
    kept.sign_up("tom", GOOD)
    for _ in range(3):  # one address: it is shut out, not the account's owner
        with pytest.raises(accounts.AccountError, match="wrong"):
            kept.log_in("zoe", "not this one", "203.0.113.1")
    with pytest.raises(accounts.AccountError, match="wait"):
        kept.log_in("zoe", GOOD, "203.0.113.1")
    assert kept.log_in("zoe", GOOD, "203.0.113.9")
    for i in range(2):  # one account, from many addresses
        with pytest.raises(accounts.AccountError, match="wrong"):
            kept.log_in("zoe", "not this one", f"203.0.113.{i + 2}")
    with pytest.raises(accounts.AccountError, match="wait"):
        kept.log_in("zoe", GOOD, "203.0.113.9")
    assert kept.log_in("tom", GOOD, "203.0.113.9")
    kept.created = accounts.Attempts(1, 600)
    kept.sign_up("one", GOOD, "203.0.113.9")
    with pytest.raises(accounts.AccountError, match="too many new accounts"):
        kept.sign_up("two", GOOD, "203.0.113.9")


def test_the_next_account_is_not_the_erased_one(kept: accounts.Accounts) -> None:
    """A container that still serves the erased account must not write into it."""
    gone, _ = kept.sign_up("zoe", GOOD)
    kept.delete(gone, GOOD)
    new, _ = kept.sign_up("tom", GOOD)
    assert new.id != gone.id
    with pytest.raises(accounts.AccountError):
        kept.save(gone, _project())
    assert kept.projects(new) == []


def test_a_file_that_fails_is_said(kept: accounts.Accounts) -> None:
    kept.sign_up("zoe", GOOD)
    kept.db.execute("DROP TABLE sessions")
    with pytest.raises(accounts.AccountError, match="do not answer"):
        kept.session("token")


def test_a_session_lasts_while_it_is_used(kept: accounts.Accounts, clock: Clock) -> None:
    account, _ = kept.sign_up("zoe", GOOD)
    token = kept.open_session(account)
    for _ in range(3):
        clock.now += accounts.SESSION_S - 1
        assert kept.session(token) == account
    clock.now += accounts.SESSION_S + 1
    assert kept.session(token) is None
    other = kept.open_session(account)
    kept.log_out(other)
    assert kept.session(other) is None and kept.session("") is None


def test_a_forgotten_password(kept: accounts.Accounts) -> None:
    account, code = kept.sign_up("zoe", GOOD)
    token = kept.open_session(account)
    with pytest.raises(accounts.AccountError, match="wrong name or code"):
        kept.recover("zoe", GOOD, "another password")
    _, new = kept.recover("zoe", f" {code.upper()} ", "another password")
    assert kept.session(token) is None  # whoever was in is out
    assert kept.log_in("zoe", "another password")
    with pytest.raises(accounts.AccountError):
        kept.recover("zoe", code, "a third password")  # it served once
    assert new != code
    kept.change_password(account, "another password", GOOD)
    assert kept.log_in("zoe", GOOD)


def test_an_account_keeps_so_many_projects(
    kept: accounts.Accounts, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(accounts, "PROJECTS", 2)
    account, _ = kept.sign_up("zoe", GOOD)
    kept.save(account, _project("a"))
    kept.save(account, _project("b"))
    kept.save(account, _project("b", "b" * 64))
    with pytest.raises(accounts.AccountError, match="2 projects at most"):
        kept.save(account, _project("c"))
    with pytest.raises(accounts.AccountError, match="too big"):
        kept.save(account, _project("a", zip_="x" * 2_000_000))
    kept.forget(account, "a")
    assert kept.add(account, _project("b", "b" * 64)).name == "b"  # the same one
    assert kept.add(account, _project("b", "c" * 64)).name == "b-2"
    kept.delete(account, GOOD)
    with sqlite3.connect(kept.file) as db:
        assert db.execute("SELECT count(*) FROM projects").fetchone() == (0,)


# --- With containers (plain processes here) -------------------------------------------------


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[online.Server]:
    monkeypatch.setattr(members, "SAVE_AFTER_S", 0.1)

    def start(name: str) -> list[str]:
        return [sys.executable, "-m", "domiot", "visitor", str(tmp_path / name)]

    s = online.Server(
        f"https://{HOST}", start, lambda name: None, limits=online.Limits(visitors=3, by_address=3),
        kept=accounts.Accounts(tmp_path / "accounts.db"),
    )  # fmt: skip
    yield s
    s.close()


def _said(page: Browser, msg: str) -> dict[str, object]:
    import json

    while True:
        for i, message in enumerate(page.pushed):
            if message.get("msg") == msg:
                del page.pushed[i]
                return message
        page.pushed.append(json.loads(page.conn.receive()))


def _enter(server: online.Server, session: str, token: str = "") -> tuple[Browser, dict]:
    page = Browser(server)
    reply = page.ask("visit", session=session, visitor=token)
    assert reply["ok"], reply
    return page, reply


def _names(page: Browser) -> list[str]:
    return sorted(p["name"] for p in page.ask("projects")["projects"])


def test_the_project_made_before_the_account_is_kept(server: online.Server) -> None:
    page = Browser(server)
    visit = page.ask("visit")
    assert visit["account"] is None
    page.ask("new_project", name="lampe", firmware="arduino")
    page.ask("write_file", path="firmware/src/main.cpp", text="// à moi\n")
    made = page.ask("sign_up", name="zoe", password=GOOD)
    assert made["ok"] and made["code"]
    page, reply = _enter(server, made["session"], visit["visitor"])
    assert reply["account"] == "zoe" and reply["moved"] == {"lampe": "lampe"}
    assert len(server.visitors) == 1  # the first one gave its place
    page.ask("open", name="lampe")
    assert page.ask("read_file", path="firmware/src/main.cpp")["text"] == "// à moi\n"

    # Changed, then everything leaves: the next container has the change
    page.ask("write_file", path="firmware/src/main.cpp", text="// encore\n")
    page.ask("duplicate_project", name="lampe")
    assert _said(page, "account_saved")["error"] == ""
    (v,) = server.visitors.values()
    server.end(v)
    page, reply = _enter(server, made["session"])
    assert not reply["again"] and _names(page) == ["lampe", "lampe-2"]
    page.ask("open", name="lampe")
    assert page.ask("read_file", path="firmware/src/main.cpp")["text"] == "// encore\n"

    # Renamed and deleted there: here too
    page.ask("rename_project", name="lampe", new="veilleuse")
    page.ask("delete_project", name="lampe-2")
    assert _said(page, "account_saved")["error"] == ""
    assert server.members is not None
    (account,) = {v.account for v in server.visitors.values()}
    assert account is not None
    assert [p.name for p in server.members.accounts.projects(account)] == ["veilleuse"]


def test_what_a_page_did_not_hear_the_answer_of_is_kept(server: online.Server) -> None:
    """A tab closed right after a change."""
    page = Browser(server)
    session = page.ask("sign_up", name="zoe", password=GOOD)["session"]
    page, _ = _enter(server, session)
    (v,) = server.visitors.values()
    page.conn.send('{"id": 99, "cmd": "new_project", "name": "lampe", "firmware": "arduino"}')
    _wait(lambda: v.changing or v.changed)
    page.conn.close()
    assert server.members is not None and v.account is not None
    kept, account = server.members.accounts, v.account
    _wait(lambda: [p.name for p in kept.projects(account)] == ["lampe"])


def test_a_saving_that_failed_is_done_when_the_visit_ends(
    server: online.Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = Browser(server)
    session = page.ask("sign_up", name="zoe", password=GOOD)["session"]
    page, _ = _enter(server, session)
    (v,) = server.visitors.values()
    assert server.members is not None and v.account is not None

    def broken(*_: object) -> None:
        raise accounts.AccountError("the accounts do not answer: try again in a moment")

    with monkeypatch.context() as m:
        m.setattr(server.members.accounts, "save", broken)
        page.ask("new_project", name="lampe", firmware="arduino")
        assert "do not answer" in str(_said(page, "account_saved")["error"])
    server.sweep(v.last + server.limits.idle_s + 1)
    _wait(lambda: not server.visitors)
    assert [p.name for p in server.members.accounts.projects(v.account)] == ["lampe"]


def test_two_devices_share_one_container(server: online.Server) -> None:
    page = Browser(server)
    session = page.ask("sign_up", name="zoe", password=GOOD)["session"]
    one, _ = _enter(server, session)
    one.ask("new_project", name="lampe", firmware="arduino")
    # The other device made a project of the same name before logging in
    two = Browser(server, "203.0.113.8")
    token = two.ask("visit")["visitor"]
    two.ask("new_project", name="lampe", firmware="arduino", starter="servo")
    other = two.ask("log_in", name="zoe", password=GOOD)["session"]
    two, reply = _enter(server, other, token)
    assert reply["again"] and reply["moved"] == {"lampe": "lampe-2"}
    assert _names(one) == _names(two) == ["lampe", "lampe-2"]
    # One logs out: its page goes, the other stays. Then the last one takes the container
    two.ask("log_out", session=other)
    _wait(lambda: sum(len(v.pages) for v in server.visitors.values()) == 1)
    assert _names(one) == ["lampe", "lampe-2"]
    one.ask("log_out", session=session)
    _wait(lambda: not server.visitors)


def test_a_member_is_not_entered_without_their_session(server: online.Server) -> None:
    page = Browser(server)
    session = page.ask("sign_up", name="zoe", password=GOOD)["session"]
    page, reply = _enter(server, session)
    page.ask("new_project", name="lampe", firmware="arduino")
    stranger = Browser(server)
    visit = stranger.ask("visit", visitor=reply["visitor"], session="guess")
    assert visit["account"] is None and not visit["again"]
    assert _names(stranger) == []
    for cmd in ("change_password", "delete_account"):
        assert "log in again" in stranger.ask(cmd, session="guess", password=GOOD)["error"]
    assert "wrong" in page.ask("delete_account", session=session, password="guess")["error"]
    assert page.ask("delete_account", session=session, password=GOOD)["ok"]
    _wait(lambda: all(v.account is None for v in server.visitors.values()))
    assert "wrong" in stranger.ask("log_in", name="zoe", password=GOOD)["error"]


def test_a_full_account_leaves_the_visit_as_it_is(
    server: online.Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(accounts, "PROJECTS", 0)
    page = Browser(server)
    token = page.ask("visit")["visitor"]
    page.ask("new_project", name="lampe", firmware="arduino")
    session = page.ask("sign_up", name="zoe", password=GOOD)["session"]
    page, reply = _enter(server, session, token)
    assert reply["account"] is None and "0 projects at most" in reply["refused"]
    assert _names(page) == ["lampe"]


def test_a_server_without_accounts_says_so(tmp_path: Path) -> None:
    s = online.Server(f"https://{HOST}", lambda n: ["false"], lambda n: None)
    try:
        page = s._page("GET", "/", {"host": HOST})
        assert page is not None and b"data-accounts" not in page[2]
        assert not Browser(s).ask("log_in", name="zoe", password=GOOD)["ok"]
    finally:
        s.close()
