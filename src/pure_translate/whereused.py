"""Where is this key actually rendered?

A translator's hardest question is not "what does this English mean" but "where
does it appear". We answer it by grepping the tracked source for translation
call sites -- one `git grep` over the whole repo, not one per key.

Honest limits, worth surfacing in the UI rather than hiding:
  * Dynamically composed keys (``t(`${prefix}.label`)``) cannot be found.
  * A key found nowhere is *probably* dead, but may just be built at runtime.
So a zero result is reported as "no static reference", never as "unused".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .gitio import Git

__all__ = ["Usage", "UsageIndex", "scan_usages"]

#: A key literal: at least one dot, the characters i18next keys actually use.
_KEYISH = r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+"

#: Call sites we can recognise statically.
_CALL_PATTERNS = (
    rf"\bt\(\s*['\"]({_KEYISH})['\"]",
    rf"i18nKey\s*=\s*['\"]({_KEYISH})['\"]",
    rf"\btranslationKey\s*:\s*['\"]({_KEYISH})['\"]",
    rf"\bi18n\.t\(\s*['\"]({_KEYISH})['\"]",
)

_EXTRACT = re.compile("|".join(_CALL_PATTERNS))

#: One grep alternation covering all of the above, for `git grep -E`.
_GREP_PATTERN = (
    r"(\bt\(|i18nKey[[:space:]]*=|translationKey[[:space:]]*:|\bi18n\.t\()"
    r"[[:space:]]*['\"][A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+['\"]"
)

SEARCH_PATHS = (
    "ui/src",
    "modules/web/app/assets/js",
    "modules/fo/app/assets/js",
    "modules/web/app/views",
    "modules/fo/app/views",
)


@dataclass(slots=True)
class Usage:
    path: str
    line: int

    @property
    def area(self) -> str:
        """A short label for where this lives. The full path is the tooltip.

        Kept terse on purpose: this sits in a narrow grid column, and a prefix
        like "component / " spends half the width saying nothing.
        """
        p = self.path
        if p.startswith("ui/src/routes/"):
            rest = re.sub(r"\.(tsx|ts)$", "", p[len("ui/src/routes/") :])
            return rest.replace("_bo/", "bo/").replace("_fo/", "fo/")
        if p.startswith("ui/src/"):
            rest = p[len("ui/src/") :]
            return re.sub(r"\.(tsx|ts)$", "", rest.split("/")[-1])
        if "/assets/js/" in p:
            return p.split("/assets/js/")[-1]
        if "/app/views/" in p:
            return p.split("/app/views/")[-1].removesuffix(".scala.html")
        return p

    def as_dict(self) -> dict:
        return {"path": self.path, "line": self.line, "area": self.area}


@dataclass(slots=True)
class UsageIndex:
    sha: str
    by_key: dict[str, list[Usage]] = field(default_factory=dict)
    scanned_files: int = 0
    truncated: bool = False

    def for_key(self, key: str) -> list[Usage]:
        return self.by_key.get(key, [])

    def as_dict(self, keys: list[str] | None = None) -> dict:
        wanted = keys if keys is not None else list(self.by_key)
        return {
            "sha": self.sha,
            "scannedFiles": self.scanned_files,
            "keys": {
                k: [u.as_dict() for u in self.by_key.get(k, [])]
                for k in wanted
                if k in self.by_key
            },
        }


def scan_usages(git: Git, ref: str) -> UsageIndex:
    """Build the key -> call-site index at *ref*."""
    sha = git.rev_parse(ref)
    index = UsageIndex(sha=sha)

    existing = [p for p in SEARCH_PATHS if git.path_exists(ref, p)]
    if not existing:
        return index

    lines = git.grep(_GREP_PATTERN, ref, *existing)
    files: set[str] = set()

    for raw in lines:
        # `git grep <pattern> <ref> -- <paths>` yields "<ref>:<path>:<line>:<text>"
        if not raw.startswith(f"{ref}:"):
            continue
        rest = raw[len(ref) + 1 :]
        try:
            path, lineno, text = rest.split(":", 2)
            line_number = int(lineno)
        except ValueError:
            continue
        files.add(path)
        for match in _EXTRACT.finditer(text):
            key = next(g for g in match.groups() if g)
            index.by_key.setdefault(key, []).append(Usage(path=path, line=line_number))

    # Deduplicate: the same key on the same line of the same file once only.
    for key, usages in index.by_key.items():
        seen: set[tuple[str, int]] = set()
        unique: list[Usage] = []
        for u in usages:
            token = (u.path, u.line)
            if token not in seen:
                seen.add(token)
                unique.append(u)
        index.by_key[key] = sorted(unique, key=lambda u: (u.path, u.line))

    index.scanned_files = len(files)
    return index
