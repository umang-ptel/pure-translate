"""``python -m pure_translate.check`` -- the same gates, for CI or a pre-commit hook.

This is the half of the design that matters long-term. The console can only
police changes that arrive through the console; this command polices the files
themselves, whoever edited them and however they got there.

Exit codes: 0 clean, 1 blocking errors found, 2 could not run.

Reads the working tree by default (what CI has checked out). Pass ``--ref`` to
audit a commit instead.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import gates
from .locales import LocaleFile
from .settings import LOCALE_SETS, RepoNotConfigured, get_settings, locale_set
from .store import Glossary

SEV_ORDER = {gates.ERROR: 0, gates.WARN: 1, gates.INFO: 2}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _read_ref(ref: str, repo_path: str) -> str:
    from .gitio import Git

    return Git(get_settings()).show_text(ref, repo_path)


def audit_set(
    set_id: str,
    *,
    ref: str | None,
    repo: Path,
    glossary: dict[str, str],
) -> tuple[list[gates.Finding], dict]:
    ls = locale_set(set_id)
    loader = (lambda p: _read_ref(ref, p)) if ref else (lambda p: _read(repo / p))

    source = LocaleFile.parse(ls.source, ls.path(ls.source), loader(ls.path(ls.source)))
    findings: list[gates.Finding] = []
    summary = {"set": set_id, "source": ls.path(ls.source), "targets": {}}

    for target_locale in ls.targets:
        target = LocaleFile.parse(
            target_locale, ls.path(target_locale), loader(ls.path(target_locale))
        )
        found = gates.check_all(
            source_values=source.values,
            target_values=target.values,
            locale=target_locale,
            glossary=glossary,
        )
        orphans = [k for k in target.values if k not in source.values]
        for key in orphans:
            found.append(
                gates.Finding(
                    key,
                    "orphan-key",
                    gates.ERROR,
                    "Exists in this locale but not in the source file.",
                    "Either the key was renamed in code, or it was invented here.",
                )
            )
        findings.extend(found)
        summary["targets"][target_locale] = {
            "path": ls.path(target_locale),
            "keys": len(target.values),
            "sourceKeys": len(source.values),
            "findings": len(found),
            "errors": sum(1 for f in found if f.severity == gates.ERROR),
        }

    return findings, summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pure_translate.check",
        description="Validate the locale files. Run this in CI on every pull request.",
    )
    parser.add_argument(
        "--set",
        dest="sets",
        action="append",
        choices=[s.id for s in LOCALE_SETS],
        help="limit to one locale set (repeatable). Default: all present.",
    )
    parser.add_argument("--repo", help="repository to audit (default: remembered/env)")
    parser.add_argument("--ref", help="audit a git ref instead of the working tree")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="treat warnings as failures too",
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument(
        "--max-listed",
        type=int,
        default=40,
        help="how many findings to print per severity (default 40)",
    )
    args = parser.parse_args(argv)

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    if args.repo:
        import os
        os.environ["PURE_TRANSLATE_REPO"] = str(Path(args.repo).expanduser().resolve())
        get_settings.cache_clear()
    try:
        s = get_settings()
    except RepoNotConfigured as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    glossary = Glossary(s.glossary_path).load()
    wanted = args.sets or [ls.id for ls in LOCALE_SETS]

    all_findings: list[gates.Finding] = []
    summaries: list[dict] = []
    skipped: list[str] = []

    for set_id in wanted:
        ls = locale_set(set_id)
        if not args.ref:
            if not all((s.repo / ls.path(loc)).exists() for loc in ls.locales):
                skipped.append(set_id)
                continue
        try:
            found, summary = audit_set(
                set_id, ref=args.ref, repo=s.repo, glossary=glossary
            )
        except (OSError, ValueError) as exc:
            print(f"error: {set_id}: {exc}", file=sys.stderr)
            return 2
        all_findings.extend(found)
        summaries.append(summary)

    errors = [f for f in all_findings if f.severity == gates.ERROR]
    warns = [f for f in all_findings if f.severity == gates.WARN]
    infos = [f for f in all_findings if f.severity == gates.INFO]

    if args.json:
        print(
            json.dumps(
                {
                    "ref": args.ref or "(working tree)",
                    "sets": summaries,
                    "skipped": skipped,
                    "counts": {
                        "error": len(errors),
                        "warn": len(warns),
                        "info": len(infos),
                    },
                    "findings": [f.as_dict() for f in all_findings],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        _print_human(summaries, skipped, errors, warns, infos, args.max_listed)

    if errors:
        return 1
    if args.strict and warns:
        return 1
    return 0


def _print_human(summaries, skipped, errors, warns, infos, limit: int) -> None:
    for summary in summaries:
        print(f"\n{summary['set']}  ({summary['source']})")
        for locale, info in summary["targets"].items():
            gap = info["sourceKeys"] - info["keys"]
            gap_txt = f", {gap} fewer than source" if gap else ""
            print(
                f"  {locale}: {info['keys']} keys{gap_txt} — "
                f"{info['errors']} error(s), {info['findings']} finding(s)"
            )
    if skipped:
        print(f"\nskipped (files not present): {', '.join(skipped)}")

    for label, group in (("ERROR", errors), ("WARN", warns), ("INFO", infos)):
        if not group:
            continue
        by_gate: dict[str, int] = {}
        for f in group:
            by_gate[f.gate] = by_gate.get(f.gate, 0) + 1
        print(f"\n{label}  {len(group)} finding(s)")
        for gate, count in sorted(by_gate.items(), key=lambda kv: -kv[1]):
            print(f"  {count:>5}  {gate}")
        if label == "ERROR" or len(group) <= limit:
            for f in group[:limit]:
                print(f"    {f.key}\n      {f.gate}: {f.message}")
            if len(group) > limit:
                print(f"    ... and {len(group) - limit} more")

    print()
    if errors:
        print(f"FAILED — {len(errors)} blocking error(s).")
    else:
        print(f"PASSED — no blocking errors ({len(warns)} warning(s)).")


if __name__ == "__main__":
    raise SystemExit(main())
