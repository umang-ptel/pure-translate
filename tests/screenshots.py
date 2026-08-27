"""Drive the real UI with Playwright and capture screenshots.

Not a pass/fail test -- a way to actually look at the thing. It exercises the
paths a translator uses (filter, search, edit, tidy, duplicate group, review
drawer) and writes PNGs plus any console errors it saw.

Usage, with the server already running:
    python -m tests.screenshots --url http://127.0.0.1:8787 --out data/screens
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

VIEWPORT = {"width": 1680, "height": 1000}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8787")
    ap.add_argument("--out", default="data/screens")
    ap.add_argument("--theme", default="light", choices=["light", "dark"])
    args = ap.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    problems: list[str] = []
    shots: list[str] = []

    def shot(page, name: str) -> None:
        path = out / f"{name}.png"
        page.screenshot(path=str(path))
        shots.append(str(path))
        print(f"  captured {path}")

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(
            viewport=VIEWPORT,
            color_scheme="dark" if args.theme == "dark" else "light",
            device_scale_factor=1,
        )
        page = ctx.new_page()
        page.on("console", lambda m: problems.append(f"console.{m.type}: {m.text}")
                if m.type in ("error", "warning") else None)
        page.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))

        print(f"opening {args.url} ({args.theme})")
        page.goto(args.url, wait_until="networkidle", timeout=60_000)

        # The grid is populated once /api/rows lands.
        page.wait_for_selector("textarea", timeout=60_000)
        page.wait_for_timeout(700)
        shot(page, f"01-loaded-{args.theme}")

        # --- what the header reports ---------------------------------------
        header = page.locator("header").first.inner_text()
        print("  header:", " | ".join(header.split("\n")[:6]))

        rows = page.locator('textarea[data-key]')
        print(f"  rendered textareas (virtualised): {rows.count()}")

        # --- edit the first row --------------------------------------------
        first = rows.first
        key = first.get_attribute("data-key")
        print(f"  editing {key}")
        first.click()
        first.fill("Mappages du grand livre — essai")
        page.wait_for_timeout(1200)  # debounced validate + draft save
        shot(page, f"02-edited-{args.theme}")

        bar = page.locator("main > div").last.inner_text()
        print("  submit bar:", " | ".join(bar.split("\n")[:4]))

        # --- turn on English editing ---------------------------------------
        en_toggle = page.get_by_role("button", name="Edit English")
        if en_toggle.count():
            en_toggle.first.click()
            page.wait_for_timeout(400)
            shot(page, f"03-english-editable-{args.theme}")

        # --- a filter with a big count -------------------------------------
        dup = page.get_by_role("button", name="Shared English")
        if dup.count():
            dup.first.click()
            page.wait_for_timeout(600)
            shot(page, f"04-shared-english-{args.theme}")

        # --- where used -----------------------------------------------------
        wu = page.get_by_role("button", name="Where used")
        if wu.count():
            wu.first.click()
            page.wait_for_timeout(2500)  # git grep
            shot(page, f"05-where-used-{args.theme}")
            wu.first.click()
            page.wait_for_timeout(300)

        # --- review drawer ---------------------------------------------------
        review = page.get_by_role("button", name="Review & submit")
        if review.count() and review.first.is_enabled():
            review.first.click()
            page.wait_for_timeout(700)
            shot(page, f"06-review-{args.theme}")

            dry = page.get_by_role("button", name="Dry run")
            if dry.count() and dry.first.is_enabled():
                dry.first.click()
                page.wait_for_selector("text=/Dry run|Nothing was written/", timeout=90_000)
                page.wait_for_timeout(900)
                shot(page, f"07-dry-run-result-{args.theme}")

        browser.close()

    print()
    if problems:
        print(f"{len(problems)} console/page problem(s):")
        for p in dict.fromkeys(problems):
            print(f"  - {p[:200]}")
    else:
        print("no console errors or warnings")
    print(f"\n{len(shots)} screenshots in {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
