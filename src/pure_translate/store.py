"""Local persistence: drafts and the glossary.

Drafts live on disk rather than in the browser, for one reason: a translator who
closes the tab, reboots, or switches machines mid-way through 119 strings should
not lose the afternoon. It is a JSON file per (set, locale) under ``data/``,
which is inside the gitignored `.cursor` tree, so drafts never reach a commit by
accident.

A draft is *not* a change to the repo. It is a note to self until Submit.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

__all__ = ["DraftStore", "Glossary", "utc_now_iso"]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_write(path: Path, text: str) -> None:
    """Write via a temp file in the same directory, then replace.

    A half-written draft file would be indistinguishable from a corrupt one, and
    the whole point of drafts is that they survive a bad moment.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@dataclass(slots=True)
class Draft:
    set_id: str
    locale: str
    values: dict[str, str] = field(default_factory=dict)
    #: Edits to the *source* (English) file. Kept separate so the two can never
    #: be confused: they are written to different files.
    source_values: dict[str, str] = field(default_factory=dict)
    updated_at: str = ""
    base_sha: str = ""

    def as_dict(self) -> dict:
        return {
            "setId": self.set_id,
            "locale": self.locale,
            "values": self.values,
            "sourceValues": self.source_values,
            "updatedAt": self.updated_at,
            "baseSha": self.base_sha,
            "count": len(self.values) + len(self.source_values),
        }


class DraftStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, set_id: str, locale: str) -> Path:
        safe = f"{set_id}__{locale}".replace("/", "-").replace("..", "-")
        return self.root / f"{safe}.json"

    def load(self, set_id: str, locale: str) -> Draft:
        path = self._path(set_id, locale)
        if not path.exists():
            return Draft(set_id=set_id, locale=locale)
        try:
            blob = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            # A corrupt draft must never stop the console from loading. Move it
            # aside so the user can recover it by hand if they want to.
            path.replace(path.with_suffix(".corrupt.json"))
            return Draft(set_id=set_id, locale=locale)
        values = blob.get("values") or {}
        source_values = blob.get("sourceValues") or {}
        return Draft(
            set_id=set_id,
            locale=locale,
            values={str(k): str(v) for k, v in values.items()},
            source_values={str(k): str(v) for k, v in source_values.items()},
            updated_at=str(blob.get("updatedAt") or ""),
            base_sha=str(blob.get("baseSha") or ""),
        )

    def save(
        self,
        set_id: str,
        locale: str,
        values: dict[str, str],
        base_sha: str = "",
        source_values: dict[str, str] | None = None,
    ) -> Draft:
        draft = Draft(
            set_id=set_id,
            locale=locale,
            values={k: v for k, v in values.items()},
            source_values=dict(source_values or {}),
            updated_at=utc_now_iso(),
            base_sha=base_sha,
        )
        _atomic_write(
            self._path(set_id, locale),
            json.dumps(draft.as_dict(), ensure_ascii=False, indent=2) + "\n",
        )
        return draft

    def clear(self, set_id: str, locale: str) -> None:
        self._path(set_id, locale).unlink(missing_ok=True)

    def archive(self, set_id: str, locale: str, note: str) -> None:
        """Keep a submitted draft as history instead of deleting it outright."""
        draft = self.load(set_id, locale)
        if not draft.values and not draft.source_values:
            return
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        payload = draft.as_dict() | {"note": note, "archivedAt": utc_now_iso()}
        _atomic_write(
            self.root / "submitted" / f"{set_id}__{locale}__{stamp}.json",
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        )
        self.clear(set_id, locale)


class Glossary:
    """English term -> agreed French term.

    Optional. If the file is absent the glossary gate simply does not fire. The
    file is meant to be edited by hand and reviewed like any other agreement.
    """

    TEMPLATE = {
        "rep code": "code de représentant",
        "pay period": "période de paie",
        "adjustment": "ajustement",
        "compensation": "rémunération",
        "account group": "groupe de comptes",
        "GL mapping": "mappage du grand livre",
        "payee": "bénéficiaire",
    }

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        try:
            blob = json.loads(self.path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return {}
        terms = blob.get("terms") if isinstance(blob, dict) else None
        if not isinstance(terms, dict):
            return {}
        return {str(k): str(v) for k, v in terms.items() if str(v).strip()}

    def ensure_template(self) -> bool:
        """Write a starter glossary if none exists. Returns True if created."""
        if self.path.exists():
            return False
        _atomic_write(
            self.path,
            json.dumps(
                {
                    "_comment": (
                        "English term -> agreed French term. Checked on submit; "
                        "warnings only, never blocking. Delete an entry to stop "
                        "checking it."
                    ),
                    "terms": self.TEMPLATE,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        )
        return True
