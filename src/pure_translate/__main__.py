"""Run the console: ``python -m pure_translate``.

Binds to 127.0.0.1 by default. This tool can write to a shared repository, so it
should not be reachable from the network unless you deliberately say so.
"""

from __future__ import annotations

import argparse
import os
import sys
import webbrowser
from pathlib import Path

from .settings import RepoNotConfigured, get_settings, remember_repo


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pure_translate",
        description="Local translation console for the xcore locale files.",
    )
    parser.add_argument(
        "--repo",
        help="path to the repository whose locale files you are editing "
        "(remembered for next time)",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument(
        "--reload", action="store_true", help="restart on code changes (development)"
    )
    parser.add_argument(
        "--allow-push",
        action="store_true",
        help="permit branch creation, push and `gh pr create` (default: dry run only)",
    )
    parser.add_argument(
        "--no-open", action="store_true", help="do not open a browser window"
    )
    args = parser.parse_args(argv)

    if args.repo:
        target = Path(args.repo).expanduser().resolve()
        if not (target / ".git").exists():
            print(f"error: {target} is not a git repository", file=sys.stderr)
            return 2
        os.environ["PURE_TRANSLATE_REPO"] = str(target)
        get_settings.cache_clear()

    if args.allow_push:
        os.environ["PURE_TRANSLATE_ALLOW_PUSH"] = "1"
        get_settings.cache_clear()

    # Windows consoles default to a legacy code page; without this, printing a
    # French string to the log raises UnicodeEncodeError.
    os.environ.setdefault("PYTHONUTF8", "1")
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    try:
        s = get_settings()
    except RepoNotConfigured as exc:
        print("", file=sys.stderr)
        print(exc, file=sys.stderr)
        print("", file=sys.stderr)
        return 2

    if args.repo:
        remember_repo(s.repo)

    url = f"http://{args.host}:{args.port}"

    print(f"  Pure Translate  {url}")
    print(f"  repo      {s.repo}")
    print(f"  base ref  {s.base_ref}")
    print(f"  author    {s.author_name or '(unset)'} <{s.author_email or '(unset)'}>")
    print(
        "  writes    "
        + ("ENABLED - can push and open pull requests" if s.allow_push else "dry run only")
    )
    print()

    try:
        import uvicorn
    except ModuleNotFoundError:
        print("uvicorn is not installed. Activate the venv, or:", file=sys.stderr)
        print("  python -m pip install -r requirements.txt", file=sys.stderr)
        return 1

    if not args.no_open and not args.reload:
        webbrowser.open(url)

    uvicorn.run(
        "pure_translate.api:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
