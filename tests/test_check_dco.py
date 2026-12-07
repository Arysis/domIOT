"""tools/check_dco.py: Signed-off-by check on a throwaway git repository."""

from __future__ import annotations

import runpy
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DCO = runpy.run_path(str(ROOT / "tools" / "check_dco.py"))


def git(repo: Path, *args: str, name: str = "Ada", email: str = "ada@example.org") -> str:
    env = {
        "GIT_AUTHOR_NAME": name,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": name,
        "GIT_COMMITTER_EMAIL": email,
        "HOME": str(repo),
        "PATH": "/usr/bin:/bin:/usr/local/bin",
    }
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "base")
    return tmp_path


def check(repo: Path, base: str, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    head = git(repo, "rev-parse", "HEAD")
    with pytest.MonkeyPatch.context() as mp:
        mp.chdir(repo)
        code = DCO["main"](base, head)
    return code, capsys.readouterr().out


def test_signed_off_commit_passes(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "commit", "-q", "--allow-empty", "-s", "-m", "add a part")
    code, out = check(repo, base, capsys)
    assert code == 0 and out.startswith("ok")


def test_missing_signoff_fails(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "commit", "-q", "--allow-empty", "-m", "add a part")
    code, out = check(repo, base, capsys)
    assert code == 1 and "::error" in out


def test_signoff_by_someone_else_fails(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = git(repo, "rev-parse", "HEAD")
    msg = "add a part\n\nSigned-off-by: Bob <bob@example.org>"
    git(repo, "commit", "-q", "--allow-empty", "-m", msg)
    code, _ = check(repo, base, capsys)
    assert code == 1


def test_ai_commit_is_a_warning(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = git(repo, "rev-parse", "HEAD")
    git(
        repo,
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "fix",
        name="Claude",
        email="noreply@anthropic.com",
    )
    code, out = check(repo, base, capsys)
    assert code == 0 and "::warning" in out


def test_merge_commits_are_skipped(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "topic")
    git(repo, "commit", "-q", "--allow-empty", "-s", "-m", "topic")
    git(repo, "checkout", "-q", "-")
    git(repo, "commit", "-q", "--allow-empty", "-s", "-m", "main")
    git(repo, "merge", "-q", "--no-ff", "--no-edit", "topic")
    code, out = check(repo, base, capsys)
    assert code == 0 and out.count("ok") == 2
