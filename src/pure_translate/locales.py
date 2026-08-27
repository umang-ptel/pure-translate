"""Turning two JSON files into the rows a translator works on.

The grid's unit of work is a *row*: one key, the English it must convey, the
French that exists today, and everything we can compute about the gap between
them. All of that derives from the two files -- there is no database.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .jsonspans import Node, leaf_values, object_key_order, scan
from .settings import LocaleSet

__all__ = [
    "PLACEHOLDER_PREFIX",
    "Row",
    "LocaleFile",
    "LocaleData",
    "interpolations",
    "plural_suffix",
    "build",
]

PLACEHOLDER_PREFIX = "[FR]"

#: i18next single-brace and double-brace interpolation, plus nesting refs.
_INTERP = re.compile(r"\{\{\s*([\w.\-]+?)\s*(?:,\s*[^}]*)?\}\}")
_NESTING = re.compile(r"\$t\(\s*([\w.\-]+)\s*\)")

#: i18next plural/context suffixes. `_one`/`_other` are the CLDR forms; the
#: numeric ones are the legacy JSON v3 style still accepted by i18next.
_PLURAL_SUFFIX = re.compile(
    r"_(zero|one|two|few|many|other|plural|\d+)$"
)


def interpolations(value: str | None) -> list[str]:
    """Every placeholder name in *value*, sorted and de-duplicated.

    Sorted because order is a translator's prerogative -- French routinely
    reorders a sentence -- while the *set* of placeholders is not negotiable.
    """
    if not value:
        return []
    found = {m.group(1) for m in _INTERP.finditer(value)}
    found |= {f"$t:{m.group(1)}" for m in _NESTING.finditer(value)}
    return sorted(found)


def plural_suffix(key: str) -> str | None:
    match = _PLURAL_SUFFIX.search(key)
    return match.group(1) if match else None


def namespace_of(key: str) -> str:
    return key.split(".", 1)[0]


def _norm(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


@dataclass(slots=True)
class Row:
    key: str
    namespace: str
    source: str
    target: str | None
    status: str  # missing | placeholder | same | translated
    dup_group: str | None  # normalised English, when shared with other keys
    dup_count: int
    source_vars: list[str]
    target_vars: list[str]
    length_ratio: float | None
    plural: str | None

    def as_dict(self) -> dict:
        return {
            "key": self.key,
            "ns": self.namespace,
            "source": self.source,
            "target": self.target,
            "status": self.status,
            "dupGroup": self.dup_group,
            "dupCount": self.dup_count,
            "sourceVars": self.source_vars,
            "targetVars": self.target_vars,
            "lengthRatio": self.length_ratio,
            "plural": self.plural,
        }


@dataclass(slots=True)
class LocaleFile:
    """A parsed locale file, kept with its text so edits stay surgical."""

    locale: str
    repo_path: str
    text: str
    root: Node
    values: dict[str, str]
    key_order: dict[str, list[str]]

    @classmethod
    def parse(cls, locale: str, repo_path: str, text: str) -> "LocaleFile":
        root = scan(text)
        leaves = leaf_values(root)
        non_strings = [k for k, n in leaves.items() if n.kind != "string"]
        if non_strings:
            raise ValueError(
                f"{repo_path} has non-string values this tool will not edit: "
                + ", ".join(sorted(non_strings)[:5])
            )
        return cls(
            locale=locale,
            repo_path=repo_path,
            text=text,
            root=root,
            values={k: str(n.value) for k, n in leaves.items()},
            key_order=object_key_order(root),
        )


@dataclass(slots=True)
class LocaleData:
    """Everything the grid needs for one locale set at one commit."""

    set_id: str
    label: str
    base_ref: str
    base_sha: str
    source_locale: str
    target_locale: str
    source: LocaleFile
    target: LocaleFile
    rows: list[Row] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)

    # -- summaries -----------------------------------------------------------

    def counts(self) -> dict[str, int]:
        out = {"total": len(self.rows), "missing": 0, "placeholder": 0, "same": 0,
               "translated": 0, "varMismatch": 0, "duplicated": 0}
        for row in self.rows:
            out[row.status] += 1
            if row.target is not None and row.source_vars != row.target_vars:
                out["varMismatch"] += 1
            if row.dup_count > 1:
                out["duplicated"] += 1
        out["orphans"] = len(self.orphans)
        out["needsWork"] = out["missing"] + out["placeholder"] + out["same"]
        return out

    def namespaces(self) -> list[dict]:
        buckets: dict[str, dict] = {}
        for row in self.rows:
            b = buckets.setdefault(
                row.namespace,
                {"ns": row.namespace, "total": 0, "missing": 0, "placeholder": 0,
                 "same": 0, "translated": 0},
            )
            b["total"] += 1
            b[row.status] += 1
        for b in buckets.values():
            b["needsWork"] = b["missing"] + b["placeholder"] + b["same"]
            b["done"] = b["total"] - b["needsWork"]
        return sorted(buckets.values(), key=lambda b: (-b["needsWork"], b["ns"]))

    def duplicate_groups(self) -> list[dict]:
        groups: dict[str, list[Row]] = {}
        for row in self.rows:
            if row.dup_group:
                groups.setdefault(row.dup_group, []).append(row)
        out = []
        for norm, rows in groups.items():
            targets = {r.target for r in rows if r.target}
            out.append(
                {
                    "group": norm,
                    "source": rows[0].source,
                    "keys": [r.key for r in rows],
                    "count": len(rows),
                    "distinctTargets": sorted(t for t in targets),
                    "inconsistent": len(targets) > 1,
                }
            )
        out.sort(key=lambda g: (-g["count"], g["group"]))
        return out


def status_of(source: str, target: str | None) -> str:
    if target is None or not target.strip():
        return "missing"
    if target.startswith(PLACEHOLDER_PREFIX):
        return "placeholder"
    if _norm(target) == _norm(source):
        return "same"
    return "translated"


def build(
    *,
    locale_set: LocaleSet,
    target_locale: str,
    base_ref: str,
    base_sha: str,
    source_text: str,
    target_text: str,
) -> LocaleData:
    """Assemble rows for one (set, target locale) pair."""
    source = LocaleFile.parse(
        locale_set.source, locale_set.path(locale_set.source), source_text
    )
    target = LocaleFile.parse(
        target_locale, locale_set.path(target_locale), target_text
    )

    # Duplicate detection runs over the *source*: two keys with the same English
    # are the ones that can drift apart in French.
    by_norm: dict[str, list[str]] = {}
    for key, value in source.values.items():
        by_norm.setdefault(_norm(value), []).append(key)

    rows: list[Row] = []
    for key, src in source.values.items():
        tgt = target.values.get(key)
        norm = _norm(src)
        siblings = by_norm[norm]
        ratio = None
        if tgt and len(src) >= 8:
            ratio = round(len(tgt) / len(src), 3)
        rows.append(
            Row(
                key=key,
                namespace=namespace_of(key),
                source=src,
                target=tgt,
                status=status_of(src, tgt),
                dup_group=norm if len(siblings) > 1 else None,
                dup_count=len(siblings),
                source_vars=interpolations(src),
                target_vars=interpolations(tgt),
                length_ratio=ratio,
                plural=plural_suffix(key),
            )
        )

    orphans = [k for k in target.values if k not in source.values]

    return LocaleData(
        set_id=locale_set.id,
        label=locale_set.label,
        base_ref=base_ref,
        base_sha=base_sha,
        source_locale=locale_set.source,
        target_locale=target_locale,
        source=source,
        target=target,
        rows=rows,
        orphans=orphans,
    )
