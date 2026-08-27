"""Validation gates.

One module, two callers: the console runs these before it will build a commit,
and CI runs the same functions over the whole file on every pull request. That
is deliberate -- the rules must not be able to disagree with themselves
depending on how a change arrived.

Severity contract
-----------------
``error``  blocks a submit. The value is wrong in a way that breaks the product.
``warn``   shown prominently, does not block. Needs a human judgement.
``info``   worth knowing, never in the way.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Iterable

from .locales import PLACEHOLDER_PREFIX, interpolations, plural_suffix

__all__ = ["Finding", "GATES", "check_value", "check_all", "autofix", "GATE_INFO"]

ERROR, WARN, INFO = "error", "warn", "info"


@dataclass(slots=True, frozen=True)
class Finding:
    key: str
    gate: str
    severity: str
    message: str
    hint: str = ""

    def as_dict(self) -> dict:
        return {
            "key": self.key,
            "gate": self.gate,
            "severity": self.severity,
            "message": self.message,
            "hint": self.hint,
        }


GATE_INFO: dict[str, dict[str, str]] = {
    "placeholders": {
        "severity": ERROR,
        "title": "Placeholder parity",
        "why": "A dropped {{var}} renders a sentence that names nothing. Already "
               "shipped once in repCodes.dialog.delete.message.",
    },
    "markup": {
        "severity": ERROR,
        "title": "Markup safety",
        "why": "i18n is initialised with escapeValue:false, so a tag in a "
               "translation is rendered, not printed.",
    },
    "unknown-key": {
        "severity": ERROR,
        "title": "Key exists in source",
        "why": "Keys come from code. A key the source file lacks renders nowhere.",
    },
    "control-chars": {
        "severity": ERROR,
        "title": "No control characters",
        "why": "Invisible characters survive review and break string comparison.",
    },
    "placeholder-prefix": {
        "severity": WARN,
        "title": "Untranslated marker",
        "why": f"{PLACEHOLDER_PREFIX} means nobody has translated this yet.",
    },
    "same-as-source": {
        "severity": WARN,
        "title": "Identical to English",
        "why": "Sometimes right (Notes, UUID), sometimes never translated. "
               "Only a human can tell.",
    },
    "empty": {
        "severity": WARN,
        "title": "Empty value",
        "why": "An empty string renders as nothing at all; i18next will not fall "
               "back to English.",
    },
    "plural-forms": {
        "severity": WARN,
        "title": "Plural form parity",
        "why": "If English has _one/_other, French needs its own set or i18next "
               "silently falls back.",
    },
    "whitespace": {
        "severity": WARN,
        "title": "Stray whitespace",
        "why": "Leading, trailing or doubled spaces show up in the UI and in diffs.",
    },
    "fr-typography": {
        "severity": WARN,
        "title": "French typography",
        "why": "fr-CA takes a narrow no-break space before : ; ! ? and inside "
               "guillemets, and a curly apostrophe.",
    },
    "length": {
        "severity": INFO,
        "title": "Length budget",
        "why": "French runs 20-50% longer. Much longer than that overflows "
               "column headers and buttons.",
    },
    "glossary": {
        "severity": WARN,
        "title": "Glossary",
        "why": "Agreed terms should be translated the same way every time.",
    },
}

# ---------------------------------------------------------------------------
# Individual gates
# ---------------------------------------------------------------------------

_TAGLIKE = re.compile(r"<\s*/?\s*[a-zA-Z][\w-]*|&(?:#\d+|#x[0-9a-fA-F]+|[a-zA-Z]{2,10});")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f​‎‏‪-‮﻿]")
_DOUBLE_SPACE = re.compile(r"[^\S\n]{2,}")

NBSP = " "
NNBSP = " "  # narrow no-break space, the fr-CA convention
_NEEDS_NBSP_BEFORE = ("!", "?", ";", ":")
_TIGHT_PUNCT = re.compile(r"(?<=[^\s  ])([!?;:])")
_GUILLEMET_OPEN = re.compile(r"«(?=[^\s  ])")
_GUILLEMET_CLOSE = re.compile(r"(?<=[^\s  ])»")


def _gate_unknown_key(key: str, source: str | None, target: str, ctx: dict) -> Iterable[Finding]:
    if source is None:
        yield Finding(
            key, "unknown-key", ERROR,
            "This key does not exist in the source file.",
            "Keys are added by developers in code; the console only fills in values.",
        )


def _gate_empty(key: str, source: str | None, target: str, ctx: dict) -> Iterable[Finding]:
    if not target.strip():
        yield Finding(
            key, "empty", WARN,
            "Value is empty.",
            "Leave the key untranslated instead of blanking it, or i18next renders nothing.",
        )


def _gate_placeholder_prefix(key, source, target, ctx) -> Iterable[Finding]:
    if target.startswith(PLACEHOLDER_PREFIX):
        yield Finding(
            key, "placeholder-prefix", WARN,
            f"Still marked {PLACEHOLDER_PREFIX}.",
            f"Remove the {PLACEHOLDER_PREFIX} prefix once the string is translated.",
        )


def _gate_placeholders(key, source, target, ctx) -> Iterable[Finding]:
    if source is None:
        return
    want, got = interpolations(source), interpolations(target)
    if want == got:
        return
    missing = [v for v in want if v not in got]
    extra = [v for v in got if v not in want]
    bits = []
    if missing:
        bits.append("missing " + ", ".join(f"{{{{{v}}}}}" for v in missing))
    if extra:
        bits.append("unexpected " + ", ".join(f"{{{{{v}}}}}" for v in extra))
    yield Finding(
        key, "placeholders", ERROR,
        "Placeholders do not match the English: " + "; ".join(bits) + ".",
        "Every {{name}} in English must appear in the translation. Order may change.",
    )


def _gate_markup(key, source, target, ctx) -> Iterable[Finding]:
    src_has = bool(_TAGLIKE.search(source or ""))
    tgt_hits = _TAGLIKE.findall(target)
    if tgt_hits and not src_has:
        yield Finding(
            key, "markup", ERROR,
            f"Contains markup the English does not: {tgt_hits[0]!r}.",
            "Translations are rendered unescaped, so tags and entities are executed.",
        )


def _gate_control(key, source, target, ctx) -> Iterable[Finding]:
    hit = _CONTROL.search(target)
    if hit:
        yield Finding(
            key, "control-chars", ERROR,
            f"Contains an invisible control character (U+{ord(hit.group()):04X}).",
            "Usually pasted in from a document. Retype the value.",
        )


def _gate_same(key, source, target, ctx) -> Iterable[Finding]:
    if source is None or not target.strip():
        return
    if re.sub(r"\s+", " ", target).strip() == re.sub(r"\s+", " ", source).strip():
        yield Finding(
            key, "same-as-source", WARN,
            "Identical to the English.",
            "Fine for Notes, UUID, Date. Otherwise it has not been translated.",
        )


def _gate_plural(key, source, target, ctx) -> Iterable[Finding]:
    suffix = plural_suffix(key)
    if not suffix:
        return
    stem = key[: -(len(suffix) + 1)]
    source_forms = ctx.get("source_plurals", {}).get(stem, set())
    target_forms = ctx.get("target_plurals", {}).get(stem, set())
    if source_forms and not target_forms >= {"one", "other"} & source_forms:
        missing = sorted(({"one", "other"} & source_forms) - target_forms)
        if missing:
            yield Finding(
                key, "plural-forms", WARN,
                f"Plural set incomplete: missing {', '.join('_' + m for m in missing)}.",
                "i18next needs every form the source declares, per target language.",
            )


def _gate_whitespace(key, source, target, ctx) -> Iterable[Finding]:
    problems = []
    if target != target.strip():
        problems.append("leading or trailing whitespace")
    if _DOUBLE_SPACE.search(target.strip()):
        problems.append("a doubled space")
    if "\t" in target:
        problems.append("a tab")
    if problems:
        yield Finding(
            key, "whitespace", WARN,
            "Contains " + " and ".join(problems) + ".",
            "Use Fix to normalise it.",
        )


def _gate_fr_typography(key, source, target, ctx) -> Iterable[Finding]:
    if not (ctx.get("locale") or "").lower().startswith("fr"):
        return
    problems = []
    if _TIGHT_PUNCT.search(target):
        found = sorted({m.group(1) for m in _TIGHT_PUNCT.finditer(target)})
        problems.append(
            "no space before " + " ".join(found)
        )
    if _GUILLEMET_OPEN.search(target) or _GUILLEMET_CLOSE.search(target):
        problems.append("no space inside guillemets")
    if "'" in target:
        problems.append("a straight apostrophe (use ’)")
    if problems:
        yield Finding(
            key, "fr-typography", WARN,
            "French typography: " + "; ".join(problems) + ".",
            "Use Fix to apply the fr-CA conventions.",
        )


def _gate_length(key, source, target, ctx) -> Iterable[Finding]:
    if source is None or len(source) < 8 or not target:
        return
    ratio = len(target) / len(source)
    if ratio > 1.7:
        yield Finding(
            key, "length", INFO,
            f"{round((ratio - 1) * 100)}% longer than the English "
            f"({len(source)} -> {len(target)} characters).",
            "Check it still fits if this string is a column header or a button.",
        )


def _gate_glossary(key, source, target, ctx) -> Iterable[Finding]:
    glossary: dict[str, str] = ctx.get("glossary") or {}
    if not glossary or source is None:
        return
    low_source, low_target = source.casefold(), target.casefold()
    for term, expected in glossary.items():
        if term.casefold() in low_source and expected.casefold() not in low_target:
            yield Finding(
                key, "glossary", WARN,
                f"English uses “{term}”; the agreed French is “{expected}”.",
                "Update the glossary if the agreed term has changed.",
            )


GateFn = Callable[[str, "str | None", str, dict], Iterable[Finding]]

GATES: tuple[tuple[str, GateFn], ...] = (
    ("unknown-key", _gate_unknown_key),
    ("empty", _gate_empty),
    ("placeholder-prefix", _gate_placeholder_prefix),
    ("placeholders", _gate_placeholders),
    ("markup", _gate_markup),
    ("control-chars", _gate_control),
    ("same-as-source", _gate_same),
    ("plural-forms", _gate_plural),
    ("whitespace", _gate_whitespace),
    ("fr-typography", _gate_fr_typography),
    ("length", _gate_length),
    ("glossary", _gate_glossary),
)


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def plural_index(keys: Iterable[str]) -> dict[str, set[str]]:
    """Map a plural stem to the set of suffixes present, e.g. {'x': {'one','other'}}."""
    out: dict[str, set[str]] = {}
    for key in keys:
        suffix = plural_suffix(key)
        if suffix:
            out.setdefault(key[: -(len(suffix) + 1)], set()).add(suffix)
    return out


def check_value(
    key: str,
    source: str | None,
    target: str,
    *,
    locale: str,
    glossary: dict[str, str] | None = None,
    source_plurals: dict[str, set[str]] | None = None,
    target_plurals: dict[str, set[str]] | None = None,
    only: set[str] | None = None,
) -> list[Finding]:
    """Run every gate against one value."""
    ctx = {
        "locale": locale,
        "glossary": glossary or {},
        "source_plurals": source_plurals or {},
        "target_plurals": target_plurals or {},
    }
    findings: list[Finding] = []
    for name, fn in GATES:
        if only and name not in only:
            continue
        findings.extend(fn(key, source, target, ctx))
    order = {ERROR: 0, WARN: 1, INFO: 2}
    findings.sort(key=lambda f: order.get(f.severity, 3))
    return findings


#: Gates that judge a string on its own terms, with no reference to a source.
#: Used when the *English* is being edited: parity and typography gates make no
#: sense there, but hygiene ones still do.
SOURCE_GATES = frozenset({"empty", "markup", "control-chars", "whitespace"})


def check_source_value(key: str, value: str, *, locale: str) -> list[Finding]:
    """Validate an edit to the source (English) string itself.

    Editing English is legitimate -- rewording a label is a content change, not a
    schema change -- but it must not smuggle in markup or invisible characters,
    and it must not be blanked: every translation is defined relative to it.
    """
    ctx = {"locale": locale, "glossary": {}, "source_plurals": {}, "target_plurals": {}}
    findings: list[Finding] = []
    for name, fn in GATES:
        if name not in SOURCE_GATES:
            continue
        # The value goes in as the *target*, with an empty source. None of these
        # four gates reads the source except `markup`, which asks "is there
        # markup here that the source did not already have?" -- and a source edit
        # has no earlier reference, so an empty source is what makes it judge the
        # text on its own. Passing the value as both source and target would make
        # the markup look pre-existing and the gate would never fire.
        findings.extend(fn(key, "", value, ctx))
    order = {ERROR: 0, WARN: 1, INFO: 2}
    findings.sort(key=lambda f: order.get(f.severity, 3))
    return findings


def check_all(
    *,
    source_values: dict[str, str],
    target_values: dict[str, str],
    locale: str,
    glossary: dict[str, str] | None = None,
) -> list[Finding]:
    """Run the gates over an entire file pair. This is what CI calls."""
    src_plurals = plural_index(source_values)
    tgt_plurals = plural_index(target_values)
    findings: list[Finding] = []

    for key, value in target_values.items():
        findings.extend(
            check_value(
                key,
                source_values.get(key),
                value,
                locale=locale,
                glossary=glossary,
                source_plurals=src_plurals,
                target_plurals=tgt_plurals,
            )
        )

    for key in source_values:
        if key not in target_values:
            findings.append(
                Finding(
                    key, "missing", WARN,
                    "No value in this locale.",
                    "The English string will be shown instead.",
                )
            )
    return findings


# ---------------------------------------------------------------------------
# Auto-fix
# ---------------------------------------------------------------------------


def autofix(value: str, *, locale: str) -> str:
    """Apply the mechanical fixes only: whitespace and French typography.

    Never touches meaning, never removes the [FR] marker -- deciding a string is
    translated is a human's call.
    """
    out = value.strip()
    out = _DOUBLE_SPACE.sub(" ", out)
    out = out.replace("\t", " ")

    if (locale or "").lower().startswith("fr"):
        out = _TIGHT_PUNCT.sub(NNBSP + r"\1", out)
        out = _GUILLEMET_OPEN.sub("«" + NNBSP, out)
        out = _GUILLEMET_CLOSE.sub(NNBSP + "»", out)
        # A straight apostrophe between letters is a French elision.
        out = re.sub(r"(?<=\w)'(?=\w)", "’", out)
    return out
