"""NFA-06/NFA-07: Versionsinformation der App: Major.Minor.Patch + Git-Commit.

Die Versionsnummer steht an genau einer Stelle: in pyproject.toml.
Der Git-Commit wird beim Start einmal ermittelt. Wo kein Git-Verzeichnis
vorhanden ist (z.B. später im Home-Assistant-Add-on), kann er über die
Umgebungsvariable IV_GIT_COMMIT mitgegeben werden.
"""
from __future__ import annotations

import os
import subprocess
import tomllib
from functools import lru_cache
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True,
                              timeout=5, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


@lru_cache(maxsize=1)
def get_version_number() -> str:
    pyproject = REPO / "pyproject.toml"
    if pyproject.exists():
        with pyproject.open("rb") as f:
            return tomllib.load(f)["project"]["version"]
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version("iv-assistenz")
    except PackageNotFoundError:
        return "0.0.0"


@lru_cache(maxsize=1)
def get_git_commit() -> str:
    commit = os.environ.get("IV_GIT_COMMIT", "").strip()[:12]
    if commit:
        return commit
    commit = _git("rev-parse", "--short=7", "HEAD")
    if commit and _git("status", "--porcelain", "--untracked-files=no"):
        commit += "-geändert"
    return commit or "unbekannt"


def format_version_text() -> str:
    """Z.B. '0.2.0 (73e6280)'."""
    return f"{get_version_number()} ({get_git_commit()})"


def build_template_context(request):
    """Template-Context-Processor: {{ app_version }} in allen Seiten."""
    return {"app_version": format_version_text()}
