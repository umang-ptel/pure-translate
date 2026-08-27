"""Configuration. Local-first: every default assumes a developer's machine.

Nothing here needs a secret. Pushing and opening pull requests reuse the
credentials `git` and `gh` already hold for whoever is running the tool, which
is why the console can be genuinely local and still attribute a commit
correctly.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

__all__ = ["LocaleSet", "LOCALE_SETS", "Settings", "get_settings", "locale_set"]


@dataclass(frozen=True, slots=True)
class LocaleSet:
    """One family of locale files that should stay in step with each other."""

    id: str
    label: str
    directory: str  # repo-relative
    source: str  # the locale that owns the keys
    targets: tuple[str, ...]
    note: str = ""

    def path(self, locale: str) -> str:
        return f"{self.directory}/{locale}.json"

    @property
    def locales(self) -> tuple[str, ...]:
        return (self.source, *self.targets)


#: There is exactly one set, because there is exactly one set of locale files in
#: git. Verified with `git ls-tree -r origin/develop/3.14.0`:
#:
#:     ui/public/locales/en-US.json
#:     ui/public/locales/fr-CA.json
#:
#: Copies do turn up on a developer's disk under
#: ``modules/{web,fo}/app/assets/js/ui/locales/`` and in ``target/``, ``dist/``
#: and ``out/``. Every one of those is build output -- ``.gitignore`` line 32
#: excludes ``modules/web/app/assets/js`` outright, and gulp deletes and
#: repopulates that tree. They are stale copies, not a second source of truth,
#: so the console must never offer to edit them: a commit there would be
#: unstageable and the next build would discard it.
#:
#: The tuple stays a tuple so adding a real second set (or another target
#: locale) is a data change rather than a refactor.
LOCALE_SETS: tuple[LocaleSet, ...] = (
    LocaleSet(
        id="react",
        label="PureRewards UI",
        directory="ui/public/locales",
        source="en-US",
        targets=("fr-CA",),
        note="The only locale files tracked in git. Loaded by i18next at runtime.",
    ),
)

_BY_ID = {s.id: s for s in LOCALE_SETS}


def locale_set(set_id: str) -> LocaleSet:
    try:
        return _BY_ID[set_id]
    except KeyError:
        raise KeyError(f"unknown locale set {set_id!r}") from None


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class RepoNotConfigured(RuntimeError):
    """We have no idea which repository to translate."""


def _project_root() -> Path:
    # src/pure_translate/settings.py -> pure_translate -> src -> project root
    return Path(__file__).resolve().parents[2]


def _remembered_repo_path() -> Path:
    return Path(
        os.environ.get("PURE_TRANSLATE_DATA_DIR") or (_project_root() / "data")
    ).expanduser() / "repo.txt"


def remember_repo(repo: Path) -> None:
    """Persist --repo so the next run does not need it again."""
    path = _remembered_repo_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(repo) + "\n", encoding="utf-8")


def _looks_like_target(path: Path) -> bool:
    """Does this directory contain locale files we know how to edit?"""
    return any((path / ls.directory).is_dir() for ls in LOCALE_SETS)


def _discover_repo() -> Path:
    """Find the repository whose locale files we are editing.

    Pure Translate lives in its *own* repository, so it cannot assume the repo it
    sits inside is the one to translate -- that would point it at itself. The
    order is therefore: explicit env, then a remembered --repo, then (only as a
    convenience for the case where this tool has been dropped inside the target
    repo) the enclosing git checkout, if it actually holds locale files.
    """
    explicit = os.environ.get("PURE_TRANSLATE_REPO")
    if explicit:
        return Path(explicit).expanduser().resolve()

    remembered = _remembered_repo_path()
    if remembered.is_file():
        candidate = Path(remembered.read_text(encoding="utf-8").strip()).expanduser()
        if candidate.is_dir():
            return candidate.resolve()

    here = Path(__file__).resolve()
    git = shutil.which("git")
    if git:
        try:
            out = subprocess.run(
                [git, "-C", str(here.parent), "rev-parse", "--show-toplevel"],
                capture_output=True,
                check=True,
                timeout=15,
            )
            enclosing = Path(out.stdout.decode("utf-8").strip()).resolve()
        except (subprocess.SubprocessError, OSError):
            enclosing = None
        if enclosing and enclosing != _project_root() and _looks_like_target(enclosing):
            return enclosing

    raise RepoNotConfigured(
        "Pure Translate does not know which repository to translate.\n"
        "  Point it at one:   pure-translate --repo <path-to-xcore>\n"
        "  or set:            PURE_TRANSLATE_REPO=<path-to-xcore>\n"
        "The path is remembered after the first run."
    )


def _git_config(repo: Path, key: str) -> str | None:
    git = shutil.which("git")
    if not git:
        return None
    try:
        out = subprocess.run(
            [git, "-C", str(repo), "config", "--get", key],
            capture_output=True,
            timeout=15,
        )
    except (subprocess.SubprocessError, OSError):
        return None
    value = out.stdout.decode("utf-8", "replace").strip()
    return value or None


@dataclass(frozen=True, slots=True)
class Settings:
    repo: Path
    line: str  # e.g. "develop/3.14.0"
    remote: str  # e.g. "origin"
    allow_push: bool  # false => submit is a dry run that shows the patch
    auto_fetch: bool  # refresh remote refs before reading
    author_name: str | None
    author_email: str | None
    data_dir: Path  # drafts, glossary, caches
    worktree_root: Path
    branch_prefix: str
    github_repo: str | None  # owner/name, for `gh pr create --repo`

    @property
    def base_ref(self) -> str:
        return f"{self.remote}/{self.line}"

    @property
    def drafts_dir(self) -> Path:
        return self.data_dir / "drafts"

    @property
    def glossary_path(self) -> Path:
        return self.data_dir / "glossary.json"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    repo = _discover_repo()
    project = _project_root()
    data_dir = Path(
        os.environ.get("PURE_TRANSLATE_DATA_DIR") or (project / "data")
    ).expanduser().resolve()

    settings = Settings(
        repo=repo,
        line=os.environ.get("PURE_TRANSLATE_LINE", "develop/3.14.0"),
        remote=os.environ.get("PURE_TRANSLATE_REMOTE", "origin"),
        allow_push=_env_flag("PURE_TRANSLATE_ALLOW_PUSH", False),
        auto_fetch=_env_flag("PURE_TRANSLATE_AUTO_FETCH", True),
        author_name=os.environ.get("PURE_TRANSLATE_AUTHOR_NAME") or _git_config(repo, "user.name"),
        author_email=(
            os.environ.get("PURE_TRANSLATE_AUTHOR_EMAIL") or _git_config(repo, "user.email")
        ),
        data_dir=data_dir,
        worktree_root=Path(
            os.environ.get("PURE_TRANSLATE_WORKTREE_ROOT")
            or Path(tempfile.gettempdir()) / "pure-translate-worktrees"
        ).resolve(),
        branch_prefix=os.environ.get("PURE_TRANSLATE_BRANCH_PREFIX", "chore/i18n"),
        github_repo=os.environ.get("PURE_TRANSLATE_GITHUB_REPO"),
    )
    settings.drafts_dir.mkdir(parents=True, exist_ok=True)
    return settings
