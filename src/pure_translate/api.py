"""The HTTP surface.

Reads are cheap and cached against the commit they came from. Writes go through
one endpoint that validates, builds a patch, and -- only when explicitly
enabled -- commits, pushes and opens a pull request.
"""

from __future__ import annotations

import csv
import io
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Body, FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import gates
from .gitio import Git, GitError, GitNotFound
from .jsonspans import patch
from .locales import PLACEHOLDER_PREFIX, LocaleData, build
from .settings import LOCALE_SETS, Settings, get_settings, locale_set
from .store import DraftStore, Glossary
from .whereused import UsageIndex, scan_usages

STATIC_DIR = Path(__file__).parent / "static"
UI_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


# ---------------------------------------------------------------------------
# Caches, keyed by the commit they were derived from
# ---------------------------------------------------------------------------


class _Cache:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str, str], LocaleData] = {}
        self.usages: UsageIndex | None = None
        self.fetched_at: float = 0.0

    def clear(self) -> None:
        self.data.clear()
        self.usages = None


CACHE = _Cache()
FETCH_INTERVAL_SECONDS = 60


# ---------------------------------------------------------------------------
# Wire models
# ---------------------------------------------------------------------------


class Change(BaseModel):
    key: str = Field(min_length=1, max_length=512)
    value: str = Field(max_length=8000)


class ValidateRequest(BaseModel):
    setId: str
    locale: str
    changes: list[Change] = Field(default_factory=list, max_length=5000)
    #: Edits to the source (English) file. Separate list, because they land in a
    #: different file and obey different rules.
    sourceChanges: list[Change] = Field(default_factory=list, max_length=5000)


class SubmitRequest(BaseModel):
    setId: str
    locale: str
    baseSha: str
    changes: list[Change] = Field(default_factory=list, max_length=5000)
    sourceChanges: list[Change] = Field(default_factory=list, max_length=5000)
    message: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=4000)
    authorName: str | None = Field(default=None, max_length=120)
    authorEmail: str | None = Field(default=None, max_length=200)
    intent: Literal["dry-run", "pull-request"] = "dry-run"


class DraftRequest(BaseModel):
    values: dict[str, str] = Field(default_factory=dict)
    sourceValues: dict[str, str] = Field(default_factory=dict)
    baseSha: str = ""


class FixRequest(BaseModel):
    locale: str
    values: dict[str, str] = Field(default_factory=dict, max_length=5000)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _settings() -> Settings:
    return get_settings()


def _git() -> Git:
    try:
        return Git(_settings())
    except GitNotFound as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


def _maybe_fetch(git: Git, force: bool = False) -> None:
    s = _settings()
    if not s.auto_fetch and not force:
        return
    now = time.monotonic()
    if not force and now - CACHE.fetched_at < FETCH_INTERVAL_SECONDS:
        return
    CACHE.fetched_at = now
    git.fetch()


def _load(git: Git, set_id: str, locale: str, *, force: bool = False) -> LocaleData:
    s = _settings()
    ls = locale_set(set_id)
    if locale not in ls.targets:
        raise HTTPException(
            status_code=400,
            detail=f"{locale!r} is not a target locale of set {set_id!r} "
            f"(expected one of {', '.join(ls.targets)})",
        )

    _maybe_fetch(git, force=force)
    if not git.ref_exists(s.base_ref):
        raise HTTPException(
            status_code=503,
            detail=f"{s.base_ref} is not present locally. Run "
            f"`git fetch {s.remote} {s.line}` in {s.repo}.",
        )
    sha = git.rev_parse(s.base_ref)

    cache_key = (set_id, locale, sha)
    if not force and cache_key in CACHE.data:
        return CACHE.data[cache_key]

    for path in (ls.path(ls.source), ls.path(locale)):
        if not git.path_exists(sha, path):
            raise HTTPException(
                status_code=404, detail=f"{path} does not exist at {s.base_ref}"
            )

    try:
        data = build(
            locale_set=ls,
            target_locale=locale,
            base_ref=s.base_ref,
            base_sha=sha,
            source_text=git.show_text(sha, ls.path(ls.source)),
            target_text=git.show_text(sha, ls.path(locale)),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    CACHE.data[cache_key] = data
    return data


def _glossary() -> dict[str, str]:
    return Glossary(_settings().glossary_path).load()


def _drafts() -> DraftStore:
    return DraftStore(_settings().drafts_dir)


def _findings_for(
    data: LocaleData,
    changes: dict[str, str],
    source_changes: dict[str, str] | None = None,
) -> list[gates.Finding]:
    """Findings for a pending edit set.

    Edits to English change what the French has to convey, so a row is
    re-checked when *either* side of it moved -- and always against the English
    as it would be after the commit, never as it is now.
    """
    source_changes = source_changes or {}
    merged_source = dict(data.source.values) | source_changes
    merged_target = dict(data.target.values) | changes

    src_plurals = gates.plural_index(merged_source)
    tgt_plurals = gates.plural_index(merged_target)
    glossary = _glossary()

    out: list[gates.Finding] = []

    # Hygiene on the English values themselves.
    for key, value in source_changes.items():
        out.extend(gates.check_source_value(key, value, locale=data.source_locale))

    touched = set(changes) | set(source_changes)
    for key in touched:
        out.extend(
            gates.check_value(
                key,
                merged_source.get(key),
                merged_target.get(key, ""),
                locale=data.target_locale,
                glossary=glossary,
                source_plurals=src_plurals,
                target_plurals=tgt_plurals,
            )
        )

    # Rewording English without revisiting the French leaves a translation that
    # no longer says the same thing. Not blocking -- often the reword is cosmetic
    # -- but the translator should see it.
    for key in source_changes:
        if key in changes:
            continue
        current = data.target.values.get(key)
        if current and not current.startswith(PLACEHOLDER_PREFIX):
            out.append(
                gates.Finding(
                    key,
                    "source-changed",
                    gates.WARN,
                    "You changed the English but not the French, which may now "
                    "say something different.",
                    "Re-read the translation, or leave it if the reword was cosmetic.",
                )
            )
    return out


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = _settings()
    Glossary(s.glossary_path).ensure_template()
    yield


app = FastAPI(
    title="Pure Translate",
    version="0.1.0",
    summary="Edit en-US/fr-CA locale files and open a pull request.",
    lifespan=lifespan,
)

# Only needed for `npm run dev`, where Vite serves the UI on another port.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> dict:
    s = _settings()
    out: dict = {
        "ok": True,
        "repo": str(s.repo),
        "baseRef": s.base_ref,
        "allowPush": s.allow_push,
        "autoFetch": s.auto_fetch,
        "author": {"name": s.author_name, "email": s.author_email},
        "dataDir": str(s.data_dir),
    }
    try:
        git = Git(s)
    except GitNotFound as exc:
        return out | {"ok": False, "error": str(exc)}

    out["git"] = {"available": True}
    out["gh"] = {"available": git.gh_available(), "account": git.gh_account()}
    try:
        out["head"] = git.head_summary()
        out["baseRefPresent"] = git.ref_exists(s.base_ref)
        if out["baseRefPresent"]:
            out["baseSha"] = git.rev_parse(s.base_ref)
    except GitError as exc:
        out["ok"] = False
        out["error"] = str(exc)

    problems = []
    if not s.author_name or not s.author_email:
        problems.append(
            "git user.name/user.email is not set, so commits cannot be attributed. "
            "Set them, or pass an author when submitting."
        )
    if not out["gh"]["available"]:
        problems.append("gh is not on PATH, so pull requests cannot be opened.")
    if not out.get("baseRefPresent"):
        problems.append(f"{s.base_ref} is missing locally. Fetch it.")
    out["warnings"] = problems
    return out


@app.get("/api/sets")
def sets() -> dict:
    s = _settings()
    git = _git()
    _maybe_fetch(git)
    present = git.ref_exists(s.base_ref)
    sha = git.rev_parse(s.base_ref) if present else None
    out = []
    for ls in LOCALE_SETS:
        entry = {
            "id": ls.id,
            "label": ls.label,
            "note": ls.note,
            "directory": ls.directory,
            "source": ls.source,
            "targets": list(ls.targets),
            "available": False,
        }
        if sha:
            entry["available"] = all(
                git.path_exists(sha, ls.path(loc)) for loc in ls.locales
            )
        out.append(entry)
    return {"baseRef": s.base_ref, "baseSha": sha, "sets": out}


@app.get("/api/rows")
def rows(
    setId: Annotated[str, Query()] = "react",
    locale: Annotated[str, Query()] = "fr-CA",
    refresh: Annotated[bool, Query()] = False,
) -> dict:
    git = _git()
    data = _load(git, setId, locale, force=refresh)
    draft = _drafts().load(setId, locale)

    stale_draft = bool(draft.base_sha and draft.base_sha != data.base_sha)

    return {
        "setId": data.set_id,
        "label": data.label,
        "baseRef": data.base_ref,
        "baseSha": data.base_sha,
        "sourceLocale": data.source_locale,
        "targetLocale": data.target_locale,
        "sourcePath": data.source.repo_path,
        "targetPath": data.target.repo_path,
        "counts": data.counts(),
        "namespaces": data.namespaces(),
        "orphans": data.orphans,
        "rows": [r.as_dict() for r in data.rows],
        "draft": draft.as_dict() | {"stale": stale_draft},
        "lastChange": git.last_change(data.base_sha, data.target.repo_path),
        "gates": gates.GATE_INFO,
    }


@app.get("/api/duplicates")
def duplicates(
    setId: Annotated[str, Query()] = "react",
    locale: Annotated[str, Query()] = "fr-CA",
) -> dict:
    data = _load(_git(), setId, locale)
    groups = data.duplicate_groups()
    return {
        "total": len(groups),
        "inconsistent": sum(1 for g in groups if g["inconsistent"]),
        "groups": groups,
    }


@app.get("/api/whereused")
def whereused(refresh: Annotated[bool, Query()] = False) -> dict:
    s = _settings()
    git = _git()
    _maybe_fetch(git)
    if not git.ref_exists(s.base_ref):
        raise HTTPException(status_code=503, detail=f"{s.base_ref} missing locally")
    sha = git.rev_parse(s.base_ref)
    if refresh or CACHE.usages is None or CACHE.usages.sha != sha:
        CACHE.usages = scan_usages(git, sha)
    idx = CACHE.usages
    return {
        "sha": idx.sha,
        "scannedFiles": idx.scanned_files,
        "keysFound": len(idx.by_key),
        "keys": {k: [u.as_dict() for u in v] for k, v in idx.by_key.items()},
        "caveat": (
            "Static call sites only. Keys composed at runtime cannot be found, so "
            "'no reference' does not prove a key is unused."
        ),
    }


@app.post("/api/validate")
def validate(req: ValidateRequest) -> dict:
    data = _load(_git(), req.setId, req.locale)
    changes = {c.key: c.value for c in req.changes}
    source_changes = {c.key: c.value for c in req.sourceChanges}
    findings = _findings_for(data, changes, source_changes)
    return {
        "findings": [f.as_dict() for f in findings],
        "blocking": sum(1 for f in findings if f.severity == gates.ERROR),
    }


@app.post("/api/audit")
def audit(
    setId: Annotated[str, Query()] = "react",
    locale: Annotated[str, Query()] = "fr-CA",
) -> dict:
    """Run every gate over the whole file, as CI would."""
    data = _load(_git(), setId, locale)
    findings = gates.check_all(
        source_values=data.source.values,
        target_values=data.target.values,
        locale=data.target_locale,
        glossary=_glossary(),
    )
    by_gate: dict[str, int] = {}
    for f in findings:
        by_gate[f.gate] = by_gate.get(f.gate, 0) + 1
    return {
        "baseSha": data.base_sha,
        "total": len(findings),
        "errors": sum(1 for f in findings if f.severity == gates.ERROR),
        "byGate": dict(sorted(by_gate.items(), key=lambda kv: -kv[1])),
        "findings": [f.as_dict() for f in findings],
    }


@app.post("/api/fix")
def fix(req: FixRequest) -> dict:
    """Apply the mechanical whitespace and typography fixes."""
    out = {k: gates.autofix(v, locale=req.locale) for k, v in req.values.items()}
    return {"values": {k: v for k, v in out.items() if v != req.values[k]}}


@app.get("/api/drafts")
def get_draft(
    setId: Annotated[str, Query()] = "react",
    locale: Annotated[str, Query()] = "fr-CA",
) -> dict:
    return _drafts().load(setId, locale).as_dict()


@app.put("/api/drafts")
def put_draft(
    req: DraftRequest,
    setId: Annotated[str, Query()] = "react",
    locale: Annotated[str, Query()] = "fr-CA",
) -> dict:
    locale_set(setId)  # validate
    return (
        _drafts()
        .save(setId, locale, req.values, req.baseSha, source_values=req.sourceValues)
        .as_dict()
    )


@app.delete("/api/drafts")
def delete_draft(
    setId: Annotated[str, Query()] = "react",
    locale: Annotated[str, Query()] = "fr-CA",
) -> dict:
    _drafts().clear(setId, locale)
    return {"ok": True}


@app.get("/api/export.csv")
def export_csv(
    setId: Annotated[str, Query()] = "react",
    locale: Annotated[str, Query()] = "fr-CA",
    status: Annotated[str, Query()] = "all",
) -> Response:
    data = _load(_git(), setId, locale)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["key", data.source_locale, data.target_locale, "status", "dupCount"])
    for row in data.rows:
        if status != "all" and row.status != status:
            continue
        writer.writerow(
            [row.key, row.source, row.target or "", row.status, row.dup_count]
        )
    filename = f"{setId}-{locale}-{status}.csv"
    # utf-8-sig: Excel opens accented French correctly without a manual import.
    return Response(
        content=buf.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _commit_message(data: LocaleData, count: int, custom: str | None) -> str:
    if custom and custom.strip():
        return custom.strip()
    noun = "string" if count == 1 else "strings"
    return f"chore(i18n): translate {count} {data.target_locale} {noun}"


def _commit_message_mixed(data: LocaleData, n_target: int, n_source: int,
                          custom: str | None) -> str:
    if custom and custom.strip():
        return custom.strip()
    if not n_source:
        return _commit_message(data, n_target, None)
    if not n_target:
        noun = "string" if n_source == 1 else "strings"
        return f"chore(i18n): reword {n_source} {data.source_locale} {noun}"
    return (
        f"chore(i18n): {n_target} {data.target_locale} + "
        f"{n_source} {data.source_locale} string(s)"
    )


def _pr_body(
    data: LocaleData,
    changes: dict[str, str],
    note: str | None,
    findings: list[gates.Finding],
    source_changes: dict[str, str] | None = None,
) -> str:
    source_changes = source_changes or {}

    scope = []
    if changes:
        scope.append(f"**{len(changes)}** value(s) in `{data.target.repo_path}`")
    if source_changes:
        scope.append(f"**{len(source_changes)}** value(s) in `{data.source.repo_path}`")

    lines = [
        f"Submitted from Pure Translate against `{data.base_ref}` "
        f"at `{data.base_sha[:10]}`.",
        "",
        " and ".join(scope) + ". No keys added or removed.",
        "",
    ]
    if note and note.strip():
        lines += ["> " + note.strip().replace("\n", "\n> "), ""]

    # English rewording goes first: it changes what every translation of those
    # keys has to convey, so a reviewer should see it before the French.
    if source_changes:
        lines += [
            f"### English ({data.source_locale}) rewording",
            "",
            "| key | before | after |",
            "| --- | --- | --- |",
        ]
        for key in sorted(source_changes):
            before = data.source.values.get(key)
            before_txt = "_(missing)_" if before is None else f"`{_cell(before)}`"
            lines.append(
                f"| `{key}` | {before_txt} | `{_cell(source_changes[key])}` |"
            )
        lines.append("")

    if changes:
        if source_changes:
            lines += [f"### {data.target_locale}", ""]
        lines += ["| key | before | after |", "| --- | --- | --- |"]
        for key in sorted(changes):
            before = data.target.values.get(key)
            before_txt = "_(missing)_" if before is None else f"`{_cell(before)}`"
            lines.append(f"| `{key}` | {before_txt} | `{_cell(changes[key])}` |")

    warnings = [f for f in findings if f.severity != gates.ERROR]
    if warnings:
        lines += ["", "<details><summary>Warnings the translator accepted "
                  f"({len(warnings)})</summary>", ""]
        for f in warnings:
            lines.append(f"- `{f.key}` — {f.gate}: {f.message}")
        lines += ["", "</details>"]

    lines += [
        "",
        "---",
        "Checks run before this branch was created: placeholder parity, markup "
        "safety, control characters, key existence.",
    ]
    return "\n".join(lines)


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


@app.post("/api/submit")
def submit(req: SubmitRequest) -> dict:
    s = _settings()
    git = _git()
    data = _load(git, req.setId, req.locale, force=True)

    # -- optimistic concurrency ---------------------------------------------
    if req.baseSha != data.base_sha:
        moved = [
            c.key
            for c in req.changes
            if data.target.values.get(c.key) is not None
            and data.target.values.get(c.key) != _at(git, req.baseSha, data, c.key)
        ]
        if moved:
            raise HTTPException(
                status_code=409,
                detail={
                    "reason": "conflict",
                    "message": f"{s.base_ref} moved and {len(moved)} of your keys "
                    "changed underneath you. Reload to see the current values.",
                    "keys": moved[:50],
                    "yourBase": req.baseSha[:10],
                    "currentBase": data.base_sha[:10],
                },
            )
        # Base moved but none of these keys did: rebase silently onto the new tip.

    changes = {c.key: c.value for c in req.changes}
    source_changes = {c.key: c.value for c in req.sourceChanges}

    # Neither side may invent a key: keys come from code, not from this console.
    unknown = sorted(
        {k for k in changes if k not in data.source.values}
        | {k for k in source_changes if k not in data.source.values}
    )
    if unknown:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "unknown-keys",
                "message": "These keys do not exist in the source file.",
                "keys": unknown[:50],
            },
        )

    effective = {k: v for k, v in changes.items() if data.target.values.get(k) != v}
    effective_source = {
        k: v for k, v in source_changes.items() if data.source.values.get(k) != v
    }
    if not effective and not effective_source:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "no-op",
                "message": "Every submitted value already matches the repository.",
            },
        )

    findings = _findings_for(data, effective, effective_source)
    blocking = [f for f in findings if f.severity == gates.ERROR]
    if blocking:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "gates",
                "message": f"{len(blocking)} value(s) fail a blocking check. "
                "Nothing was written.",
                "findings": [f.as_dict() for f in blocking],
            },
        )

    # -- build the new file text(s) ----------------------------------------
    files: dict[str, str] = {}
    replaced: list[str] = []
    inserted: list[str] = []
    try:
        if effective:
            patched = patch(
                data.target.text, effective, source_order=data.source.key_order
            )
            files[data.target.repo_path] = patched.text
            replaced += patched.replaced
            inserted += patched.inserted
        if effective_source:
            # The source file is its own key order authority, so no reordering
            # hint is needed -- and English edits never insert keys anyway.
            patched_source = patch(data.source.text, effective_source)
            files[data.source.repo_path] = patched_source.text
            replaced += patched_source.replaced
            inserted += patched_source.inserted
    except (ValueError, AssertionError) as exc:
        raise HTTPException(
            status_code=500, detail=f"Could not patch the locale file: {exc}"
        ) from exc

    author_name = (req.authorName or s.author_name or "").strip()
    author_email = (req.authorEmail or s.author_email or "").strip()
    if not author_name or not author_email:
        raise HTTPException(
            status_code=400,
            detail={
                "reason": "no-author",
                "message": "A commit needs a name and an email. Set git "
                "user.name/user.email, or supply them with the submit.",
            },
        )

    push = req.intent == "pull-request"
    if push and not s.allow_push:
        raise HTTPException(
            status_code=403,
            detail={
                "reason": "push-disabled",
                "message": "Pushing is off. Restart with PURE_TRANSLATE_ALLOW_PUSH=1 to let "
                "the console create branches and pull requests.",
            },
        )
    if push and not git.gh_available():
        raise HTTPException(
            status_code=503,
            detail={
                "reason": "no-gh",
                "message": "gh is not on PATH, so the pull request cannot be opened.",
            },
        )

    stamp = time.strftime("%Y%m%d-%H%M%S")
    slug = (author_email.split("@")[0] or "translator").replace(".", "-")
    branch = f"{s.branch_prefix}-{req.locale.lower()}-{stamp}-{slug}"
    message = _commit_message_mixed(
        data, len(effective), len(effective_source), req.message
    )

    try:
        report = git.write_changes(
            files=files,
            branch=branch,
            message=message,
            author_name=author_name,
            author_email=author_email,
            base_sha=data.base_sha,
            push=push,
            pr_title=message,
            pr_body=_pr_body(data, effective, req.note, findings, effective_source),
        )
    except GitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if report.pushed:
        _drafts().archive(req.setId, req.locale, note=report.pr_url or branch)
        CACHE.clear()

    return {
        "intent": req.intent,
        "dryRun": report.dry_run,
        "branch": report.branch,
        "baseSha": report.base_sha,
        "commitSha": report.commit_sha,
        "message": message,
        "files": report.files,
        "changed": len(effective) + len(effective_source),
        "changedTarget": len(effective),
        "changedSource": len(effective_source),
        "replaced": replaced,
        "inserted": inserted,
        "diff": report.diff,
        "diffstat": report.diffstat,
        "commands": [
            {"command": c.command, "ran": c.ran, "ok": c.ok, "output": c.output}
            for c in report.commands
        ],
        "pushed": report.pushed,
        "prUrl": report.pr_url,
        "warnings": [f.as_dict() for f in findings if f.severity != gates.ERROR],
    }


def _at(git: Git, sha: str, data: LocaleData, key: str) -> str | None:
    """The value of *key* in the target file at an older *sha*, for conflicts."""
    cache: dict[str, dict[str, str]] = getattr(_at, "_cache", {})
    if sha not in cache:
        try:
            text = git.show_text(sha, data.target.repo_path)
        except GitError:
            return None
        from .locales import LocaleFile

        cache[sha] = LocaleFile.parse(data.target_locale, data.target.repo_path, text).values
        _at._cache = cache  # type: ignore[attr-defined]
    return cache[sha].get(key)


# ---------------------------------------------------------------------------
# Static UI (built assets when present, otherwise the fallback page)
# ---------------------------------------------------------------------------

if UI_DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=UI_DIST / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(UI_DIST / "index.html")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        candidate = UI_DIST / path
        if candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(UI_DIST / "index.html")

else:

    @app.get("/", include_in_schema=False)
    def not_built() -> PlainTextResponse:
        return PlainTextResponse(
            "The UI has not been built yet.\n\n"
            "  cd web\n"
            "  npm install\n"
            "  npm run build\n\n"
            f"Expected built files at: {UI_DIST}\n"
            "The API is live in the meantime -- try /docs or /api/health.\n",
            status_code=503,
        )
