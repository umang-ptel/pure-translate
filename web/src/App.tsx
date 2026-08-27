import { useCallback, useEffect, useState } from 'react'
import { api } from './api'
import { FILTERS, useConsole } from './useConsole'
import type { FilterId, SortId } from './useConsole'
import { Button, Chip, Kbd, ProgressBar, Spinner } from './components/bits'
import { Grid } from './components/Grid'
import { ReviewDrawer } from './components/ReviewDrawer'

type Theme = 'system' | 'light' | 'dark'

const SIZE_MIN = 15
const SIZE_MAX = 21
const SIZE_DEFAULT = 17

/** Everything is sized in rem, so the root font size scales the whole UI. */
function useTextSize() {
  const [size, setSize] = useState<number>(() => {
    try {
      const raw = Number(localStorage.getItem('i18n-text-size'))
      return raw >= SIZE_MIN && raw <= SIZE_MAX ? raw : SIZE_DEFAULT
    } catch {
      return SIZE_DEFAULT
    }
  })

  useEffect(() => {
    document.documentElement.style.fontSize = `${size}px`
    try {
      localStorage.setItem('i18n-text-size', String(size))
    } catch {
      /* private window; the preference just will not persist */
    }
  }, [size])

  return {
    size,
    bigger: () => setSize((s) => Math.min(SIZE_MAX, s + 1)),
    smaller: () => setSize((s) => Math.max(SIZE_MIN, s - 1)),
    reset: () => setSize(SIZE_DEFAULT),
  }
}

function useTheme() {
  const [theme, setTheme] = useState<Theme>(() => {
    try {
      return (localStorage.getItem('i18n-theme') as Theme) || 'system'
    } catch {
      return 'system'
    }
  })

  useEffect(() => {
    const media = window.matchMedia('(prefers-color-scheme: dark)')
    const apply = () => {
      const dark = theme === 'dark' || (theme === 'system' && media.matches)
      document.documentElement.classList.toggle('dark', dark)
    }
    apply()
    media.addEventListener('change', apply)
    try {
      localStorage.setItem('i18n-theme', theme)
    } catch {
      /* private window; the theme just will not persist */
    }
    return () => media.removeEventListener('change', apply)
  }, [theme])

  return { theme, setTheme }
}

export default function App() {
  const c = useConsole()
  const { theme, setTheme } = useTheme()
  const text = useTextSize()
  const [reviewOpen, setReviewOpen] = useState(false)
  const [showUsage, setShowUsage] = useState(false)

  const toggleUsage = useCallback(() => {
    setShowUsage((v) => {
      if (!v) void c.loadUsages()
      return !v
    })
  }, [c])

  // Global keys: / focuses search, Ctrl/Cmd+S opens review.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null
      const typing =
        target?.tagName === 'TEXTAREA' || target?.tagName === 'INPUT'
      if (e.key === '/' && !typing) {
        e.preventDefault()
        document.getElementById('search')?.focus()
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
        e.preventDefault()
        if (c.pendingTotal) setReviewOpen(true)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [c.pendingTotal])

  if (c.loading && !c.data) {
    return <Spinner label="Reading the locale files out of git…" />
  }

  if (c.error || !c.data) {
    return (
      <div className="mx-auto flex h-full max-w-xl flex-col justify-center gap-4 p-8">
        <h1 className="font-display text-bad text-xl font-bold">Could not load</h1>
        <p className="text-ink2 text-sm">{c.error ?? 'No data returned.'}</p>
        <div className="flex gap-2">
          <Button variant="primary" onClick={() => void c.reload(true)}>
            Try again
          </Button>
        </div>
      </div>
    )
  }

  const d = c.data
  const h = c.health

  return (
    <div className="flex h-full flex-col">
      {/* Header */}
      <header className="border-line bg-surface flex shrink-0 flex-wrap items-center gap-x-4 gap-y-2 border-b px-4 py-2.5">
        <div>
          <h1 className="font-display text-base leading-tight font-bold">Translation Console</h1>
          <p className="text-muted font-mono text-[0.80rem]">{d.targetPath}</p>
        </div>

        <span className="flex-1" />

        <Chip title="The commit the grid was read from">
          {d.baseRef} @ {d.baseSha.slice(0, 10)}
        </Chip>
        {h?.gh?.account && <Chip tone="accent" title="gh will push and open the PR as this account">{h.gh.account}</Chip>}
        <Chip tone={h?.allowPush ? 'warn' : 'neutral'} title={h?.allowPush ? 'This console can push branches and open pull requests' : 'Submit builds a patch and discards it'}>
          {h?.allowPush ? 'writes enabled' : 'dry run only'}
        </Chip>

        <div
          className="border-line flex items-center overflow-hidden rounded border"
          role="group"
          aria-label="Text size"
        >
          <button
            type="button"
            onClick={text.smaller}
            disabled={text.size <= SIZE_MIN}
            title="Smaller text"
            className="text-ink2 hover:bg-raised px-2 py-1 text-[0.86rem] disabled:opacity-40"
          >
            A&minus;
          </button>
          <button
            type="button"
            onClick={text.reset}
            title={`Text size ${text.size}px — click to reset`}
            className="text-muted hover:bg-raised font-mono tnum border-line border-x px-1.5 py-1 text-[0.78rem]"
          >
            {text.size}
          </button>
          <button
            type="button"
            onClick={text.bigger}
            disabled={text.size >= SIZE_MAX}
            title="Larger text"
            className="text-ink2 hover:bg-raised px-2 py-1 text-[0.96rem] disabled:opacity-40"
          >
            A+
          </button>
        </div>

        <select
          aria-label="Theme"
          value={theme}
          onChange={(e) => setTheme(e.target.value as Theme)}
          className="border-line bg-surface text-ink2 rounded border px-2 py-1 text-[0.86rem]"
        >
          <option value="system">Theme: system</option>
          <option value="light">Light</option>
          <option value="dark">Dark</option>
        </select>
      </header>

      {h?.warnings && h.warnings.length > 0 && (
        <div className="border-warn bg-warn-soft text-warn shrink-0 border-b px-4 py-1.5 text-[0.86rem]">
          {h.warnings.join(' · ')}
        </div>
      )}

      {d.draft.stale && (
        <div className="border-warn bg-warn-soft text-warn shrink-0 border-b px-4 py-1.5 text-[0.86rem]">
          Your saved draft was started against an older commit than {d.baseSha.slice(0, 10)}.
          The English may have changed underneath it — worth re-reading the rows you edited.
        </div>
      )}

      <div className="flex min-h-0 flex-1">
        {/* Sidebar */}
        <aside className="border-line bg-surface hidden w-60 shrink-0 flex-col overflow-y-auto border-r lg:flex">
          <div className="border-hairline space-y-2 border-b px-4 py-3">
            <div className="flex items-baseline justify-between">
              <span className="eyebrow">Progress</span>
              <span className="font-display tnum text-sm font-bold">
                {Math.round(((d.counts.total - d.counts.needsWork) / d.counts.total) * 100)}%
              </span>
            </div>
            <ProgressBar done={d.counts.total - d.counts.needsWork} total={d.counts.total} />
            <p className="text-muted tnum text-[0.84rem]">
              {d.counts.needsWork} of {d.counts.total} keys need work
            </p>
          </div>

          <nav className="flex-1 px-2 py-2">
            <div className="flex items-center justify-between px-2 pb-1">
              <span className="eyebrow">Namespaces</span>
              {c.namespace && (
                <button
                  type="button"
                  onClick={() => c.setNamespace(null)}
                  className="text-accent text-[0.80rem] hover:underline"
                >
                  clear
                </button>
              )}
            </div>
            <ul>
              {d.namespaces.map((ns) => (
                <li key={ns.ns}>
                  <button
                    type="button"
                    onClick={() => c.setNamespace(c.namespace === ns.ns ? null : ns.ns)}
                    className={`w-full rounded px-2 py-1.5 text-left transition-colors ${
                      c.namespace === ns.ns ? 'bg-accent-soft' : 'hover:bg-raised'
                    }`}
                  >
                    <span className="flex items-baseline justify-between gap-2">
                      <span className="font-mono truncate text-[0.86rem]">{ns.ns}</span>
                      <span
                        className={`tnum text-[0.82rem] ${
                          ns.needsWork ? 'text-warn font-semibold' : 'text-muted'
                        }`}
                      >
                        {ns.needsWork ? ns.needsWork : '✓'}
                      </span>
                    </span>
                    <span className="mt-1 block">
                      <ProgressBar done={ns.done} total={ns.total} />
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </nav>

          {d.lastChange && (
            <div className="border-hairline text-muted border-t px-4 py-3 text-[0.82rem]">
              <span className="eyebrow block pb-1">File last changed</span>
              <code className="font-mono">{d.lastChange.sha}</code> · {d.lastChange.date}
              <div className="truncate" title={d.lastChange.subject}>
                {d.lastChange.subject}
              </div>
            </div>
          )}
        </aside>

        {/* Main */}
        <main className="flex min-h-0 min-w-0 flex-1 flex-col">
          {/* Toolbar */}
          <div className="border-hairline flex shrink-0 flex-wrap items-center gap-2 border-b px-3 py-2">
            {FILTERS.map((f) => (
              <button
                key={f.id}
                type="button"
                aria-pressed={!c.dupGroup && c.filter === f.id}
                onClick={() => {
                  c.focusDupGroup(null)
                  c.setFilter(f.id as FilterId)
                }}
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[0.90rem] transition-colors ${
                  !c.dupGroup && c.filter === f.id
                    ? 'bg-ink text-ground border-ink'
                    : 'bg-surface text-ink2 border-line hover:border-muted'
                }`}
              >
                {f.label}
                <span className="font-mono tnum text-[0.82rem] opacity-70">{c.counts[f.id]}</span>
              </button>
            ))}
          </div>

          <div className="border-line flex shrink-0 flex-wrap items-center gap-3 border-b px-3 py-2">
            <input
              id="search"
              type="search"
              value={c.query}
              onChange={(e) => {
                c.focusDupGroup(null)
                c.setQuery(e.target.value)
              }}
              placeholder="Search key, English or French…"
              className="border-line bg-surface text-ink w-64 rounded border px-2.5 py-1.5 text-sm"
            />
            <label className="text-muted flex items-center gap-1.5 text-[0.86rem]">
              Sort
              <select
                value={c.sort}
                onChange={(e) => c.setSort(e.target.value as SortId)}
                className="border-line bg-surface text-ink2 rounded border px-2 py-1 text-[0.86rem]"
              >
                <option value="needsWork">Needs work first</option>
                <option value="key">Key A→Z</option>
                <option value="namespace">Namespace</option>
                <option value="edited">Edited first</option>
              </select>
            </label>

            <button
              type="button"
              aria-pressed={c.allowEnglish}
              onClick={() => c.setAllowEnglish(!c.allowEnglish)}
              className={`rounded border px-2.5 py-1 text-[0.86rem] transition-colors ${
                c.allowEnglish
                  ? 'border-warn bg-warn-soft text-warn'
                  : 'border-line text-muted hover:text-ink2 border-dashed'
              }`}
              title={
                c.allowEnglish
                  ? 'English cells are editable — click one to change it'
                  : 'Allow editing the English source text as well'
              }
            >
              Edit English
            </button>

            <button
              type="button"
              aria-pressed={showUsage}
              onClick={toggleUsage}
              className={`rounded border px-2.5 py-1 text-[0.86rem] transition-colors ${
                showUsage
                  ? 'border-accent bg-accent-soft text-accent'
                  : 'border-line text-muted hover:text-ink2 border-dashed'
              }`}
              title="Grep the repo for t('key') call sites"
            >
              Where used
            </button>

            <span className="flex-1" />

            {c.dupGroup && (
              <Chip tone="accent" onClick={() => c.focusDupGroup(null)}>
                shared English — clear ✕
              </Chip>
            )}
            <a
              href={api.exportUrl(c.setId, c.locale, c.filter === 'all' ? 'all' : 'placeholder')}
              className="text-muted hover:text-ink text-[0.86rem] underline"
            >
              Export CSV
            </a>
            <button
              type="button"
              onClick={() => void c.reload(true)}
              className="text-muted hover:text-ink text-[0.86rem] underline"
              title="Fetch the remote and re-read the files"
            >
              Refresh
            </button>
          </div>

          {/* Grid */}
          <div className="min-h-0 flex-1">
            <Grid
              rows={c.rows}
              sourceLocale={d.sourceLocale}
              targetLocale={d.targetLocale}
              showUsage={showUsage}
              allowEnglish={c.allowEnglish}
              usages={c.usages}
              onChange={c.setValue}
              onSourceChange={c.setSourceValue}
              onRevert={c.revert}
              onRevertSource={c.revertSource}
              onFix={(key) => void c.applyFix([key])}
              onFocusDupGroup={(g) => c.focusDupGroup(g)}
            />
          </div>

          {/* Submit bar */}
          <div className="border-line bg-raised flex shrink-0 flex-wrap items-center gap-3 border-t px-3 py-2.5">
            <span className="text-sm">
              {c.pendingTotal === 0 ? (
                <span className="text-muted">No pending edits.</span>
              ) : (
                <>
                  <b className="font-display tnum text-base">{c.pendingTotal}</b>{' '}
                  <span className="text-ink2">
                    edit{c.pendingTotal === 1 ? '' : 's'} pending
                  </span>
                  {c.pendingSource.length > 0 && (
                    <span className="text-warn"> · {c.pendingSource.length} in English</span>
                  )}
                  {c.blockedCount > 0 && (
                    <span className="text-bad font-semibold"> · {c.blockedCount} blocked</span>
                  )}
                  {c.warningCount > 0 && (
                    <span className="text-warn"> · {c.warningCount} with warnings</span>
                  )}
                </>
              )}
            </span>

            {c.draftSavedAt && (
              <span className="text-muted text-[0.82rem]" title={c.draftSavedAt}>
                draft saved
              </span>
            )}

            <span className="flex-1" />

            <span className="text-muted hidden text-[0.82rem] md:inline">
              <Kbd>Enter</Kbd> next · <Kbd>Esc</Kbd> revert · <Kbd>/</Kbd> search ·{' '}
              <Kbd>Ctrl</Kbd>+<Kbd>S</Kbd> review
            </span>

            <Button
              variant="danger"
              onClick={() => void c.revertAll()}
              disabled={c.pendingTotal === 0}
            >
              Discard all
            </Button>
            <Button
              variant="primary"
              onClick={() => setReviewOpen(true)}
              disabled={c.pendingTotal === 0}
            >
              Review &amp; submit
            </Button>
          </div>
        </main>
      </div>

      <ReviewDrawer
        open={reviewOpen}
        onClose={() => setReviewOpen(false)}
        setId={c.setId}
        locale={c.locale}
        baseSha={d.baseSha}
        baseRef={d.baseRef}
        targetPath={d.targetPath}
        sourcePath={d.sourcePath}
        sourceLocale={d.sourceLocale}
        allowPush={h?.allowPush ?? false}
        ghAccount={h?.gh?.account ?? null}
        author={h?.author ?? { name: null, email: null }}
        pending={c.pending}
        pendingSource={c.pendingSource}
        baseValue={c.baseValue}
        sourceBaseValue={c.sourceBaseValue}
        blockedCount={c.blockedCount}
        onSubmitted={() => {
          setReviewOpen(false)
          void c.reload(true)
        }}
      />
    </div>
  )
}
