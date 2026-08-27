"""Fidelity tests for the surgical JSON patcher.

These run against the real locale files in the repo, because the whole reason
this module exists is a quirk of those specific files (collapsed one-line
objects that `json.dumps` would expand). Synthetic fixtures would not have
caught it.

Run:  python -m tests.test_jsonspans
"""

from __future__ import annotations

import difflib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pure_translate.jsonspans import (  # noqa: E402
    leaf_values,
    object_key_order,
    patch,
    scan,
)

#: The repository under test. Pure Translate lives in its own project now, so the
#: target repo is configured, never inferred from a path relative to this file.
try:
    from pure_translate.settings import get_settings  # noqa: E402

    REPO = get_settings().repo
except Exception as exc:  # noqa: BLE001
    raise SystemExit(
        f"Cannot resolve the repository to test against: {exc}\n"
        "Set PURE_TRANSLATE_REPO=<path-to-the-repo> and re-run."
    ) from exc

#: The tracked locale files, plus the gitignored build copies when a developer
#: happens to have them on disk -- they are extra evidence for the patcher, since
#: they are formatted slightly differently from the tracked pair.
FILES = [
    "ui/public/locales/en-US.json",
    "ui/public/locales/fr-CA.json",
    "modules/web/app/assets/js/ui/locales/fr-CA.json",
    "modules/fo/app/assets/js/ui/locales/en-US.json",
]

FAILURES: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    mark = "ok  " if condition else "FAIL"
    print(f"  [{mark}] {label}" + (f" -- {detail}" if detail and not condition else ""))
    if not condition:
        FAILURES.append(label)


def changed_lines(before: str, after: str) -> list[str]:
    return [
        line
        for line in difflib.unified_diff(
            before.splitlines(), after.splitlines(), lineterm="", n=0
        )
        if line[:1] in "+-" and line[:3] not in ("---", "+++")
    ]


def test_file(rel: str) -> None:
    print(f"\n{rel}")
    text = (REPO / rel).read_text(encoding="utf-8")
    root = scan(text)
    leaves = leaf_values(root)

    check("parses and finds leaves", len(leaves) > 500, f"only {len(leaves)}")
    check(
        "every leaf is a string",
        all(node.kind == "string" for node in leaves.values()),
    )
    check(
        "leaf paths match json.loads",
        set(leaves) == set(_flatten(json.loads(text))),
    )

    # 1. Rewriting every value with its current value must be a no-op.
    identity = patch(text, {k: n.value for k, n in leaves.items()})
    check(
        "identity patch of ALL keys is byte-identical",
        identity.text == text,
        f"{len(changed_lines(text, identity.text))} lines differ",
    )

    # 2. A single edit must touch exactly one line.
    key = next(iter(leaves))
    single = patch(text, {key: "PATCHED VALUE"})
    diff = changed_lines(text, single.text)
    check(
        "single edit changes exactly one line pair",
        len(diff) == 2,
        f"{len(diff)} changed lines for {key}",
    )

    # 3. Accents stay literal UTF-8 -- never \\uXXXX.
    accented = "Rémunération incitative — ça déjà coûté 5 €"
    acc = patch(text, {key: accented})
    check("accents written as literal UTF-8", accented in acc.text)
    check("no unicode escapes introduced", "\\u00" not in acc.text)

    # 4. Placeholders and quotes survive a round trip.
    tricky = 'Supprimer {{eid}} ? "Oui" \\ non\ttab'
    tr = patch(text, {key: tricky})
    check("tricky value round-trips", _lookup(json.loads(tr.text), key) == tricky)

    # 5. Collapsed one-line objects are preserved where untouched.
    if '{ "required"' in text:
        edited = patch(text, {key: "x"})
        check(
            "collapsed one-line objects left intact",
            edited.text.count('{ "required"') == text.count('{ "required"'),
        )


def test_insertion() -> None:
    print("\ninsertion of a genuinely missing key")
    en = (REPO / "ui/public/locales/en-US.json").read_text(encoding="utf-8")
    fr = (REPO / "ui/public/locales/fr-CA.json").read_text(encoding="utf-8")
    en_leaves = set(leaf_values(scan(en)))
    fr_leaves = set(leaf_values(scan(fr)))
    missing = sorted(en_leaves - fr_leaves)
    check("the known missing key is still missing", len(missing) >= 1, str(missing))
    if not missing:
        return
    key = missing[0]
    print(f"  inserting {key}")
    order = object_key_order(scan(en))
    out = patch(fr, {key: "Sélectionner un type d’ajustement"}, source_order=order)
    check("insert reported", out.inserted == [key])
    check("result parses", isinstance(json.loads(out.text), dict))
    check(
        "value readable at the right path",
        _lookup(json.loads(out.text), key) == "Sélectionner un type d’ajustement",
    )
    diff = changed_lines(fr, out.text)
    check("insertion is a small diff", len(diff) <= 4, f"{len(diff)} lines")
    for line in diff:
        print(f"      {line}")

    # Sibling order should mirror the source file.
    parent = key.rsplit(".", 1)[0]
    en_sibs = object_key_order(scan(en))[parent]
    fr_sibs = object_key_order(scan(out.text))[parent]
    check(
        "new key placed in source order",
        fr_sibs == [k for k in en_sibs if k in set(fr_sibs)],
        f"{fr_sibs} vs source {en_sibs}",
    )


def test_guards() -> None:
    print("\nguards")
    doc = '{\n  "a": {\n    "b": "one"\n  }\n}\n'
    try:
        patch(doc, {"a": "clobber"})
    except ValueError as exc:
        check("refuses to overwrite an object with a string", "non-string" in str(exc))
    else:
        check("refuses to overwrite an object with a string", False)

    empty = '{\n  "a": {}\n}\n'
    out = patch(empty, {"a.b": "first"})
    check("inserts into an empty object", json.loads(out.text) == {"a": {"b": "first"}})

    deep = patch(empty, {"a.x.y.z": "deep"})
    check(
        "creates missing intermediates",
        json.loads(deep.text) == {"a": {"x": {"y": {"z": "deep"}}}},
        deep.text,
    )


def _flatten(obj, prefix="", out=None):
    out = {} if out is None else out
    for k, v in obj.items():
        path = f"{prefix}.{k}" if prefix else k
        if isinstance(v, dict):
            _flatten(v, path, out)
        else:
            out[path] = v
    return out


def _lookup(obj, dotted):
    cursor = obj
    for part in dotted.split("."):
        cursor = cursor[part]
    return cursor


if __name__ == "__main__":
    for rel in FILES:
        if (REPO / rel).exists():
            test_file(rel)
        else:
            print(f"\n{rel}: not present, skipped")
    test_insertion()
    test_guards()
    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) FAILED:")
        for name in FAILURES:
            print(f"  - {name}")
        raise SystemExit(1)
    print("all checks passed")
