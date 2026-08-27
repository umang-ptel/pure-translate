# Pure Translate

A local tool for editing `ui/public/locales/fr-CA.json`. It reads the locale
files straight out of git, shows them as a grid of key / English / French with
the untranslated rows first, and turns a batch of edits into one commit and one
pull request.

It runs on your machine. There is no server to deploy, no database, and no
credential of its own — it borrows the ones `git` and `gh` already hold for you,
which is why the commit it builds is authored by *you*.

```
  key                                    English              Français
  ─────────────────────────────────────────────────────────────────────────────
  glMappings.title                       GL Mappings          [FR] GL Mappings
  glMappings.columns.priority            Priority             [FR] Priority
  form.ruleBuilder.groupSummary          Group · {{count}}…   [FR] Group · {{count}}…
```

---

## Contents

- [What it does](#what-it-does)
- [What it found on day one](#what-it-found-on-day-one)
- [Prerequisites](#prerequisites)
- [Setup](#setup)
- [Running it](#running-it)
- [Enabling pull requests](#enabling-pull-requests)
- [How it stays safe](#how-it-stays-safe)
- [Keyboard](#keyboard)
- [The validation gates](#the-validation-gates)
- [Use it in CI](#use-it-in-ci)
- [Configuration](#configuration)
- [Development](#development)
- [Troubleshooting](#troubleshooting)
- [Design notes](#design-notes)
- [Deliberately not built yet](#deliberately-not-built-yet)

---

## What it does

- **Reads from git, not from your working tree.** The grid always shows
  `origin/develop/3.14.0`, so you see what the line actually contains rather than
  whatever branch you happen to be on.
- **Edits in place, in batch.** Type in the French column. Nothing leaves your
  machine until you submit.
- **Validates as you type**, then again on the server before it will build a
  commit. Dropping a `{{placeholder}}` blocks the submit.
- **Writes a minimal diff.** Only the lines whose value changed. See
  [Design notes](#design-notes) for why that took real work.
- **Opens the pull request** with a body listing every before/after pair.
- **Never touches your working tree.** Commits are built in a throwaway
  `git worktree`, which is removed afterwards even on failure.

---

## What it found on day one

Running the audit against `origin/develop/3.14.0`:

| | |
|---|---|
| English keys | 1,339 |
| French values still prefixed `[FR]` | 134 |
| French identical to the English | 43 |
| Keys with no French value at all | 1 |
| **Placeholder mismatches shipping today** | **1** |
| Keys sharing an English string | 625, in 227 groups — 43 translated inconsistently |
| French typography issues | 41 |

That one placeholder mismatch is real:
`repCodes.dialog.delete.message` promises `{{eid}}` in English and drops it in
French, so French users get a delete confirmation that does not name the record.

Reproduce it any time with `pure-translate-check` — see [Use it in CI](#use-it-in-ci).

---

## Prerequisites

| | Needed | Check with | Notes |
|---|---|---|---|
| **Python** | 3.11+ | `python --version` | 3.14 is fine. |
| **Node** | 20+ | `node --version` | Only to build the UI once. |
| **git** | 2.35+ | `git --version` | Must be on `PATH`. |
| **gh** | any recent | `gh auth status` | Only needed to open pull requests. |
| **A clone of xcore** | — | — | This tool lives inside it, at `.cursor/i18n-console`. |

Two more things must be true, and the console tells you at the top of the page
if they are not:

```bash
git config user.name      # who the commit is authored by
git config user.email
git fetch origin develop/3.14.0    # the ref the grid reads
```

---

## Setup

Run these once, from `.cursor/i18n-console`.

### Windows (PowerShell)

```powershell
cd '<your-xcore>\.cursor\i18n-console'

python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -U pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

cd web
npm install
npm run build
cd ..
```

### macOS / Linux

```bash
cd <your-xcore>/.cursor/i18n-console

python3 -m venv .venv
./.venv/bin/python -m pip install -U pip
./.venv/bin/python -m pip install -e ".[dev]"

cd web && npm install && npm run build && cd ..
```

`npm run build` emits `web/dist/`, which the Python app serves. You only need to
repeat it when the UI changes.

---

## Running it

```powershell
# Windows
.\run.ps1

# or directly, any platform
./.venv/Scripts/python.exe -m pure_translate        # Windows
./.venv/bin/python -m pure_translate                # macOS / Linux
```

It starts on <http://127.0.0.1:8787> and opens a browser.

```
  Pure Translate  http://127.0.0.1:8787
  repo      C:\Code\xcore
  base ref  origin/develop/3.14.0
  author    your-name <you@purefacts.com>
  writes    dry run only
```

**In this default mode the console cannot change your repository.** Submit builds
the real commit in a temporary worktree, shows you the exact patch, then throws
it away. That is the right way to try it.

Useful flags:

| Flag | Effect |
|---|---|
| `--port 9000` | Different port. |
| `--allow-push` | Permit branch, push and `gh pr create`. |
| `--no-open` | Do not launch a browser. |
| `--reload` | Restart on Python changes (development). |
| `--host 0.0.0.0` | Expose on the network. **Don't** — see below. |

It binds to `127.0.0.1` deliberately. This tool can push to a shared
repository; it should not be reachable from your network.

---

## Enabling pull requests

```powershell
.\run.ps1 -AllowPush
# or
.\.venv\Scripts\python.exe -m pure_translate --allow-push
```

Now **Open pull request** in the review drawer will:

1. create `chore/i18n-fr-ca-<timestamp>-<you>` off `origin/develop/3.14.0`,
2. write the patched JSON and commit it, authored as you,
3. push the branch,
4. run `gh pr create --base develop/3.14.0` and hand you the URL.

`gh` uses your existing login, so the PR is opened by you and shows up in your
review queue like any other. Nothing needs a service token.

The header shows **writes enabled** whenever this is on.

---

## How it stays safe

Four things, in order of how much they matter:

1. **Dry run is the default.** Pushing requires an explicit flag at startup.
2. **Your working tree is never touched.** Writes happen in a
   `git worktree` under your temp directory. It is removed in a `finally`
   block, and a dry run also deletes the local branch, so a cancelled submit
   leaves nothing behind — verified by the smoke test.
3. **Gates run server-side.** The browser validates for feedback; the server
   validates for truth. A blocking finding means no commit is built at all —
   there is no half-written state.
4. **Optimistic concurrency.** The grid submits the SHA it read. If
   `develop` moved *and* one of your keys changed underneath you, you get a
   conflict naming the keys. If it moved but your keys did not, it rebases
   silently.

The console also refuses to:

- create a key that does not exist in `en-US.json` (keys come from code),
- overwrite a key whose value is an object rather than a string,
- delete anything.

---

## Keyboard

| Key | Does |
|---|---|
| `Enter` | Save and move to the next row |
| `Shift`+`Enter` | Newline inside the value |
| `Esc` | Revert this row |
| `Alt`+`↑` / `↓` | Previous / next row |
| `/` | Focus the search box |
| `Ctrl`/`Cmd`+`S` | Open Review & submit |

Drafts save automatically to `data/drafts/`, so closing the tab does not lose
an afternoon's work. The console warns you if a draft was started against an
older commit than the one currently loaded.

---

## The validation gates

`error` blocks a submit. `warn` is shown but never blocks — it needs human
judgement. `info` is informational.

| Gate | Severity | Catches |
|---|---|---|
| `placeholders` | error | A `{{var}}` present in English and missing (or invented) in French. Order may differ; the set may not. |
| `markup` | error | Tags or HTML entities the English does not have. `i18n` runs with `escapeValue: false`, so a translation string is **rendered**, not printed. |
| `unknown-key` / `orphan-key` | error | A key the source file does not have. |
| `control-chars` | error | Invisible characters, usually pasted from a document. |
| `placeholder-prefix` | warn | Still marked `[FR]`. |
| `same-as-source` | warn | Identical to English. Correct for `Notes`, `UUID`, `Date`; otherwise untranslated. |
| `empty` | warn | Blank value — i18next renders nothing rather than falling back. |
| `plural-forms` | warn | English declares `_one`/`_other` and French does not. |
| `whitespace` | warn | Leading, trailing, doubled spaces, tabs. |
| `fr-typography` | warn | Missing narrow no-break space before `: ; ! ?`, inside `« »`, or a straight `'` instead of `’`. |
| `length` | info | More than 70% longer than the English — check column headers and buttons. |
| `glossary` | warn | An agreed term translated differently. Edit `data/glossary.json`; delete an entry to stop checking it. |

The **tidy** link on an edited row applies the mechanical fixes only
(whitespace, French typography). It never changes meaning and never removes the
`[FR]` marker — deciding a string is translated is yours.

---

## Use it in CI

This is the half that matters long-term. The console can only police changes
that arrive *through* the console; this command polices the files themselves,
however they were edited.

```bash
i18n-check                       # working tree, human output
pure-translate-check --json                # machine-readable
pure-translate-check --ref origin/develop/3.14.0
pure-translate-check --strict              # warnings fail too
```

Exit codes: `0` clean, `1` blocking errors, `2` could not run.

As an Azure Pipelines step:

```yaml
- task: UsePythonVersion@0
  inputs:
    versionSpec: '3.11'
- script: |
    python -m pip install -e .cursor/i18n-console
    pure-translate-check --ref $(Build.SourceVersion)
  displayName: 'i18n: validate locale files'
```

The gates live in one Python module (`src/pure_translate/gates.py`) used by both
the console and this command, so the two can never disagree.

---

## Configuration

Everything has a working default. Set these only if you need to.

| Variable | Default | Meaning |
|---|---|---|
| `PURE_TRANSLATE_REPO` | discovered via `git rev-parse` | Path to the xcore clone. |
| `PURE_TRANSLATE_LINE` | `develop/3.14.0` | The branch to read and target. |
| `PURE_TRANSLATE_REMOTE` | `origin` | Remote name. |
| `PURE_TRANSLATE_ALLOW_PUSH` | `0` | `1` permits push and PR (same as `--allow-push`). |
| `PURE_TRANSLATE_AUTO_FETCH` | `1` | Refresh the remote ref before reading (refs only). |
| `PURE_TRANSLATE_AUTHOR_NAME` | `git config user.name` | Commit author. |
| `PURE_TRANSLATE_AUTHOR_EMAIL` | `git config user.email` | Commit author. |
| `PURE_TRANSLATE_BRANCH_PREFIX` | `chore/i18n` | Branch naming. |
| `PURE_TRANSLATE_GITHUB_REPO` | inferred by `gh` | `owner/name`, if `gh` guesses wrong. |
| `PURE_TRANSLATE_DATA_DIR` | `./data` | Drafts and glossary. |
| `PURE_TRANSLATE_WORKTREE_ROOT` | system temp | Where write worktrees are created. |

To point it at a different line:

```powershell
$env:PURE_TRANSLATE_LINE = 'develop/3.15.0'
.\run.ps1
```

---

## Development

```bash
# Terminal 1 — API
./.venv/Scripts/python.exe -m pure_translate --reload --no-open

# Terminal 2 — UI with hot reload, proxying /api to the above
cd web && npm run dev        # http://localhost:5173
```

Tests:

```bash
./.venv/Scripts/python.exe -m tests.test_jsonspans   # patcher fidelity, real files
./.venv/Scripts/python.exe -m tests.smoke_api        # every endpoint, in-process
cd web && npm run typecheck
```

Both Python suites need to know which repository to test against:

```bash
export PURE_TRANSLATE_REPO=/path/to/xcore     # or set it once with --repo
```

To actually look at the UI, with the server running:

```bash
python -m playwright install chromium         # one-off, ~115 MB
python -m tests.screenshots --url http://127.0.0.1:8787 --theme dark
```

It drives the real grid — filter, search, edit, tidy, duplicate group, review
drawer, dry run — writes PNGs to `data/screens/`, and reports any console
errors. Not a pass/fail test; a way to see the thing.

`test_jsonspans` runs against the actual locale files in the repo, because the
bug it guards against is a property of those specific files.

API docs are live at <http://127.0.0.1:8787/docs> while the server runs.

Layout:

```
.cursor/i18n-console/
├── src/pure_translate/
│   ├── jsonspans.py   position-aware JSON scanner + surgical patcher
│   ├── gitio.py       all git/gh access; read via `git show`, write via worktree
│   ├── locales.py     files -> rows (status, duplicates, placeholders)
│   ├── gates.py       validation, shared with CI
│   ├── whereused.py   one `git grep` for t('key') call sites
│   ├── store.py       drafts + glossary
│   ├── api.py         FastAPI endpoints
│   ├── check.py       the CI command
│   └── __main__.py    `python -m pure_translate`
├── web/               Vite + React 19 + TanStack Table/Virtual + Tailwind 4
├── tests/
└── data/              drafts, glossary (created on first run)
```

---

## Troubleshooting

**`No module named pure_translate`**
The package is not installed in the venv. `pip install -e ".[dev]"` from
`.cursor/i18n-console`.

**`The UI has not been built yet`**
`cd web && npm install && npm run build`. The API still works meanwhile — try
`/docs`.

**`origin/develop/3.14.0 is not present locally`**
`git fetch origin develop/3.14.0`. The console fetches on its own at most once a
minute, but it cannot invent a ref it has never seen.

**`UnicodeEncodeError` printing French in the terminal**
Windows consoles default to a legacy code page. `python -m pure_translate` sets
`PYTHONUTF8=1` itself; if you are running something else, set it first.

**Accented characters look like `Ã©`**
Something read the file as Latin-1. The files are UTF-8 without a BOM, and the
console always writes UTF-8 with literal accented characters — never `\uXXXX`.

**A commit needs a name and an email**
`git config user.name "…"` and `git config user.email "…"`.

**`gh is not on PATH`**
Pull requests need `gh`. Everything else, including dry runs, works without it.

**Port already in use**
`--port 8790`.

---

## Design notes

Two decisions are worth knowing about, because both were driven by something
real in this repo.

### The writer patches text; it does not re-serialise

The obvious implementation is `json.loads` → mutate → `json.dumps`. That is
wrong here. `ui/public/locales/*.json` contains objects collapsed onto one line:

```json
"validation": { "required": "Rule Name is required" }
```

`json.dumps(indent=2)` expands every one of those, so changing a single string
would produce a pull request touching a hundred unrelated lines — unreviewable,
which defeats the point.

So `jsonspans.py` scans the original text, records the character span of every
value, and splices replacements into the original bytes. Every byte not
deliberately changed is preserved: indentation, collapsed objects, key order,
trailing newline. The test asserts that rewriting *every* value with its current
value is byte-identical, and that editing one key changes exactly one line.

New keys are inserted in the position the English file has them, so the French
file keeps mirroring the English instead of accumulating appended keys at the
bottom.

### There is one locale file set, not three

Copies of the locale files appear on a developer's disk under
`modules/{web,fo}/app/assets/js/ui/locales/`, and they differ from
`ui/public/locales/` — which looks like a divergence to manage. It is not.
`.gitignore` line 32 excludes `modules/web/app/assets/js` outright, and gulp
deletes and repopulates that tree. `git ls-tree -r origin/develop/3.14.0`
lists exactly two locale files, both under `ui/public/locales/`.

They are stale build output. The console deliberately does not offer to edit
them: a commit there would be unstageable and the next build would discard it.
The `LOCALE_SETS` tuple still exists so adding a real second set or another
target locale is a data change, not a refactor.

---

## Deliberately not built yet

Honest list, roughly in the order I would add them.

- **Machine-translation drafts.** A suggestion column, badged, never
  auto-committed. `gates.py` and the row model already have room; there is no
  provider wired up, on purpose — that is a decision about cost and data
  handling, not a coding task.
- **Per-key context.** A `locales/_meta.json` sidecar holding a description, a
  max length and a screenshot URL per key, filled in by whoever adds the key.
  The single biggest quality win available, and it needs developer buy-in rather
  than code.
- **Changed-since filter.** "Keys added since 3.13" turns 1,339 rows into the
  twenty that matter this sprint. Two `git show` calls; not done yet.
- **Per-row git blame.** Who last touched this string. Needs `git log -S` per
  key, which is too slow to do eagerly — wants an on-demand panel.
- **Apply to all duplicates.** The group is already detected and clickable;
  "translate these 13 the same way" is not wired up.
- **Reviewer mode.** The same grid, read-only, approve/reject per row.
- **XLIFF round-trip.** For an outside agency. CSV export exists today.
- **More target locales.** The row model is `{key, source, target}` rather than
  a locale map, so a third language means a small refactor in `locales.py`.
