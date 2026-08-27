"""Position-aware JSON scanning, so edits are surgical text patches.

Why this exists
---------------
The obvious way to write a locale file is ``json.loads`` -> mutate -> ``json.dumps``.
That is wrong for this repo. ``ui/public/locales/*.json`` contains objects that
have been collapsed onto a single line, e.g.::

    "validation": { "required": "Rule Name is required" }

``json.dumps(..., indent=2)`` expands every one of those, so changing a single
string would produce a diff touching a hundred unrelated lines. A translator's
pull request has to be readable, which means the only lines that change are the
ones whose value changed.

So instead of re-serialising, we scan the original text once, record the byte
span of every value, and splice replacements into the original characters. Every
byte we did not deliberately change is preserved: indentation, collapsed
objects, key order, and trailing newline alike.

The scanner is a plain recursive-descent JSON reader (these files are strict
JSON: no comments, no trailing commas). It is deliberately not a general JSON
library -- it exists to answer two questions: "where is the value for
``a.b.c``?" and "where would a new member of ``a.b`` go?".
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Iterator

__all__ = [
    "JsonSyntaxError",
    "Member",
    "Node",
    "scan",
    "leaf_values",
    "patch",
    "PatchResult",
]


class JsonSyntaxError(ValueError):
    """The document is not the strict JSON we require."""

    def __init__(self, message: str, text: str, pos: int) -> None:
        line = text.count("\n", 0, pos) + 1
        col = pos - (text.rfind("\n", 0, pos) + 1) + 1
        super().__init__(f"{message} at line {line}, column {col}")
        self.pos = pos
        self.line = line
        self.column = col


@dataclass
class Node:
    """A parsed JSON value together with its span in the source text."""

    kind: str  # "object" | "array" | "string" | "number" | "literal"
    start: int
    end: int
    members: list["Member"] = field(default_factory=list)  # objects only
    items: list["Node"] = field(default_factory=list)  # arrays only
    value: object = None  # decoded value for scalars


@dataclass
class Member:
    """One ``"key": value`` pair inside an object."""

    key: str
    key_start: int  # opening quote of the key
    value: Node

    @property
    def start(self) -> int:
        return self.key_start

    @property
    def end(self) -> int:
        return self.value.end


_WS = " \t\r\n"


class _Scanner:
    def __init__(self, text: str) -> None:
        self.t = text
        self.n = len(text)
        self.i = 0

    # -- primitives ----------------------------------------------------------

    def error(self, message: str) -> JsonSyntaxError:
        return JsonSyntaxError(message, self.t, min(self.i, self.n - 1 if self.n else 0))

    def skip_ws(self) -> None:
        t, n = self.t, self.n
        i = self.i
        while i < n and t[i] in _WS:
            i += 1
        self.i = i

    def expect(self, ch: str) -> None:
        if self.i >= self.n or self.t[self.i] != ch:
            raise self.error(f"expected {ch!r}")
        self.i += 1

    # -- values --------------------------------------------------------------

    def parse_document(self) -> Node:
        self.skip_ws()
        node = self.parse_value()
        self.skip_ws()
        if self.i != self.n:
            raise self.error("trailing content after top-level value")
        return node

    def parse_value(self) -> Node:
        if self.i >= self.n:
            raise self.error("unexpected end of document")
        ch = self.t[self.i]
        if ch == "{":
            return self.parse_object()
        if ch == "[":
            return self.parse_array()
        if ch == '"':
            return self.parse_string()
        if ch == "-" or ch.isdigit():
            return self.parse_number()
        for word, val in (("true", True), ("false", False), ("null", None)):
            if self.t.startswith(word, self.i):
                start = self.i
                self.i += len(word)
                return Node("literal", start, self.i, value=val)
        raise self.error(f"unexpected character {ch!r}")

    def parse_object(self) -> Node:
        start = self.i
        self.expect("{")
        members: list[Member] = []
        self.skip_ws()
        if self.i < self.n and self.t[self.i] == "}":
            self.i += 1
            return Node("object", start, self.i, members=members)
        while True:
            self.skip_ws()
            key_start = self.i
            key_node = self.parse_string()
            self.skip_ws()
            self.expect(":")
            self.skip_ws()
            value = self.parse_value()
            members.append(Member(str(key_node.value), key_start, value))
            self.skip_ws()
            if self.i >= self.n:
                raise self.error("unterminated object")
            if self.t[self.i] == ",":
                self.i += 1
                continue
            if self.t[self.i] == "}":
                self.i += 1
                return Node("object", start, self.i, members=members)
            raise self.error("expected ',' or '}'")

    def parse_array(self) -> Node:
        start = self.i
        self.expect("[")
        items: list[Node] = []
        self.skip_ws()
        if self.i < self.n and self.t[self.i] == "]":
            self.i += 1
            return Node("array", start, self.i, items=items)
        while True:
            self.skip_ws()
            items.append(self.parse_value())
            self.skip_ws()
            if self.i >= self.n:
                raise self.error("unterminated array")
            if self.t[self.i] == ",":
                self.i += 1
                continue
            if self.t[self.i] == "]":
                self.i += 1
                return Node("array", start, self.i, items=items)
            raise self.error("expected ',' or ']'")

    def parse_string(self) -> Node:
        start = self.i
        self.expect('"')
        t, n = self.t, self.n
        i = self.i
        while i < n:
            ch = t[i]
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                i += 1
                raw = t[start:i]
                try:
                    value = json.loads(raw)
                except ValueError as exc:  # pragma: no cover - malformed escape
                    self.i = start
                    raise self.error(f"invalid string literal ({exc})") from exc
                self.i = i
                return Node("string", start, i, value=value)
            if ch in "\n\r":
                self.i = i
                raise self.error("unescaped newline in string")
            i += 1
        self.i = start
        raise self.error("unterminated string")

    def parse_number(self) -> Node:
        start = self.i
        t, n = self.t, self.n
        i = self.i
        if i < n and t[i] == "-":
            i += 1
        while i < n and (t[i].isdigit() or t[i] in ".eE+-"):
            i += 1
        raw = t[start:i]
        try:
            value = json.loads(raw)
        except ValueError as exc:
            raise self.error(f"invalid number {raw!r}") from exc
        self.i = i
        return Node("number", start, i, value=value)


def scan(text: str) -> Node:
    """Parse *text*, returning the root node with spans recorded."""
    return _Scanner(text).parse_document()


# ---------------------------------------------------------------------------
# Walking
# ---------------------------------------------------------------------------


def _walk(node: Node, prefix: str = "") -> Iterator[tuple[str, Node]]:
    if node.kind == "object":
        for member in node.members:
            path = f"{prefix}.{member.key}" if prefix else member.key
            yield from _walk(member.value, path)
    else:
        yield prefix, node


def leaf_values(root: Node) -> dict[str, Node]:
    """Map every dotted key path to its leaf node (in document order).

    Arrays are treated as leaves: no locale file uses them, and if one starts
    to, we would rather refuse to edit it than guess at index semantics.
    """
    return {path: node for path, node in _walk(root) if path}


def _resolve(root: Node, path: list[str]) -> Node | None:
    """Resolve a dotted path to whatever node lives there, leaf or container."""
    node = root
    for part in path:
        if node.kind != "object":
            return None
        for member in node.members:
            if member.key == part:
                node = member.value
                break
        else:
            return None
    return node


def _find_object(root: Node, path: list[str]) -> Node | None:
    node = _resolve(root, path)
    return node if node is not None and node.kind == "object" else None


# ---------------------------------------------------------------------------
# Patching
# ---------------------------------------------------------------------------


@dataclass
class PatchResult:
    text: str
    replaced: list[str] = field(default_factory=list)
    inserted: list[str] = field(default_factory=list)


def _encode(value: str) -> str:
    """A JSON string literal with real UTF-8, matching the files on disk."""
    return json.dumps(value, ensure_ascii=False)


def _indent_of(text: str, pos: int) -> str:
    """The whitespace run immediately preceding *pos* on its own line."""
    line_start = text.rfind("\n", 0, pos) + 1
    prefix = text[line_start:pos]
    return prefix if prefix.strip() == "" else ""


def _insertion_point(
    text: str,
    parent: Node,
    key: str,
    sibling_order: list[str] | None,
) -> tuple[int, str, bool]:
    """Where to splice a new member of *parent*.

    Returns ``(offset, indent, after_existing)``. When *sibling_order* is given
    (the key order of the same object in the source locale file) the new member
    lands in the same relative position it occupies in the source, so the target
    file keeps mirroring the source instead of accumulating appended keys.
    """
    present = {m.key: m for m in parent.members}

    if not parent.members:
        # Empty object: `{}` or `{ }`. Splice just inside the brace.
        return parent.start + 1, "", False

    anchor: Member | None = None
    if sibling_order and key in sibling_order:
        for candidate in sibling_order[: sibling_order.index(key)]:
            if candidate in present:
                anchor = present[candidate]
    else:
        anchor = parent.members[-1]

    if anchor is None:
        first = parent.members[0]
        return first.start, _indent_of(text, first.start), False

    return anchor.end, _indent_of(text, anchor.start), True


def _build_nested(key_parts: list[str], value: str) -> str:
    """Render `"a": { "b": { "c": "value" } }` for missing intermediates."""
    literal = _encode(value)
    for part in reversed(key_parts[1:]):
        literal = "{ " + _encode(part) + ": " + literal + " }"
    return _encode(key_parts[0]) + ": " + literal


def patch(
    text: str,
    changes: dict[str, str | None],
    *,
    source_order: dict[str, list[str]] | None = None,
) -> PatchResult:
    """Apply *changes* to *text*, touching only the affected characters.

    ``changes`` maps a dotted key to its new string value. A value of ``None``
    removes nothing -- deletion is deliberately unsupported, because a
    translator should never be able to drop a key that code still renders.

    ``source_order`` maps a dotted object path to the key order that object has
    in the *source* locale file, used to place newly inserted keys.
    """
    root = scan(text)
    leaves = leaf_values(root)

    edits: list[tuple[int, int, str]] = []  # (start, end, replacement)
    result = PatchResult(text=text)

    # Group insertions by parent so several new siblings splice in cleanly.
    for key, value in changes.items():
        if value is None:
            continue
        parts = key.split(".")

        # Resolve the path against the whole tree, not just the leaf index, so a
        # key that names an object is rejected rather than silently inserted a
        # second time. A duplicate key in a locale file is invisible to review
        # and shadows the real one at runtime.
        existing = _resolve(root, parts)
        if existing is not None and existing.kind != "string":
            raise ValueError(
                f"refusing to overwrite non-string value at {key!r} "
                f"(it is a JSON {existing.kind})"
            )

        node = leaves.get(key)
        if node is not None:
            edits.append((node.start, node.end, _encode(value)))
            result.replaced.append(key)
            continue

        # New key. Find the deepest existing ancestor object.
        parent: Node | None = None
        depth = 0
        for cut in range(len(parts) - 1, -1, -1):
            candidate = _find_object(root, parts[:cut])
            if candidate is not None:
                parent, depth = candidate, cut
                break
        if parent is None:
            raise ValueError(f"cannot place {key!r}: no ancestor object found")

        remaining = parts[depth:]
        order = None
        if source_order is not None:
            order = source_order.get(".".join(parts[:depth]))
        offset, indent, after_existing = _insertion_point(
            text, parent, remaining[0], order
        )
        member_text = _build_nested(remaining, value)

        if after_existing:
            snippet = ",\n" + indent + member_text
        elif parent.members:
            snippet = member_text + ",\n" + indent
        else:
            snippet = "\n" + indent + "  " + member_text + "\n" + indent

        edits.append((offset, offset, snippet))
        result.inserted.append(key)

    # Apply back-to-front so earlier offsets stay valid.
    edits.sort(key=lambda e: (e[0], e[1]), reverse=True)
    out = text
    for start, end, replacement in edits:
        out = out[:start] + replacement + out[end:]

    # Cheap self-check: the result must still parse, and must decode to the
    # values we asked for. A patcher that silently corrupts a locale file is
    # worse than no tool at all.
    reparsed = json.loads(out)
    for key, value in changes.items():
        if value is None:
            continue
        cursor: object = reparsed
        for part in key.split("."):
            if not isinstance(cursor, dict) or part not in cursor:
                raise AssertionError(f"patch lost key {key!r}")
            cursor = cursor[part]
        if cursor != value:
            raise AssertionError(f"patch wrote {cursor!r} for {key!r}, expected {value!r}")

    result.text = out
    return result


def object_key_order(root: Node) -> dict[str, list[str]]:
    """Map each object path to its member key order, for insertion placement."""
    order: dict[str, list[str]] = {}

    def visit(node: Node, prefix: str) -> None:
        if node.kind != "object":
            return
        order[prefix] = [m.key for m in node.members]
        for member in node.members:
            path = f"{prefix}.{member.key}" if prefix else member.key
            visit(member.value, path)

    visit(root, "")
    return order
