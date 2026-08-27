/** Review and submit. What the translator approves here becomes the PR body. */

import { useEffect, useState } from 'react'
import { ApiError, api } from '../api'
import type { Finding, SubmitResult } from '../api'
import { Button, Chip, Kbd } from './bits'

interface Props {
  open: boolean
  onClose: () => void
  setId: string
  locale: string
  baseSha: string
  baseRef: string
  targetPath: string
  sourcePath: string
  sourceLocale: string
  allowPush: boolean
  ghAccount: string | null
  author: { name: string | null; email: string | null }
  pending: { key: string; value: string }[]
  pendingSource: { key: string; value: string }[]
  baseValue: (key: string) => string
  sourceBaseValue: (key: string) => string
  blockedCount: number
  onSubmitted: () => void
}

export function ReviewDrawer({
  open,
  onClose,
  setId,
  locale,
  baseSha,
  baseRef,
  targetPath,
  sourcePath,
  sourceLocale,
  allowPush,
  ghAccount,
  author,
  pending,
  pendingSource,
  baseValue,
  sourceBaseValue,
  blockedCount,
  onSubmitted,
}: Props) {
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState<'dry-run' | 'pull-request' | null>(null)
  const [result, setResult] = useState<SubmitResult | null>(null)
  const [failure, setFailure] = useState<{ message: string; findings?: Finding[] } | null>(null)

  useEffect(() => {
    if (!open) {
      setResult(null)
      setFailure(null)
      setBusy(null)
    }
  }, [open])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && open) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  if (!open) return null

  const total = pending.length + pendingSource.length

  const run = async (intent: 'dry-run' | 'pull-request') => {
    setBusy(intent)
    setFailure(null)
    setResult(null)
    try {
      const res = await api.submit({
        setId,
        locale,
        baseSha,
        changes: pending,
        sourceChanges: pendingSource,
        note: note.trim() || undefined,
        intent,
      })
      setResult(res)
      if (res.pushed) onSubmitted()
    } catch (e) {
      if (e instanceof ApiError) {
        const detail = e.detail as { findings?: Finding[] } | undefined
        setFailure({ message: e.message, findings: detail?.findings })
      } else {
        setFailure({ message: String(e) })
      }
    } finally {
      setBusy(null)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/50"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <aside
        role="dialog"
        aria-modal="true"
        aria-label="Review and submit"
        className="bg-surface border-line flex h-full w-full max-w-2xl flex-col border-l shadow-2xl"
      >
        <header className="border-line flex shrink-0 items-start gap-3 border-b px-5 py-4">
          <div className="flex-1">
            <h2 className="font-display text-lg font-bold">Review and submit</h2>
            <p className="text-muted mt-0.5 text-sm">
              {pending.length} value{pending.length === 1 ? '' : 's'} in{' '}
              <code className="font-mono text-[0.86rem]">{targetPath}</code>
              {pendingSource.length > 0 && (
                <>
                  {' '}· {pendingSource.length} in{' '}
                  <code className="font-mono text-[0.86rem]">{sourcePath}</code>
                </>
              )}
            </p>
          </div>
          <Button onClick={onClose}>Close</Button>
        </header>

        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-5">
          {!result && (
            <>
              <section className="border-line rounded-md border">
                <div className="bg-raised border-line eyebrow border-b px-3 py-2">
                  The commit this will build
                </div>
                <dl className="space-y-1.5 px-3 py-3 text-sm">
                  <Field label="Base">
                    <code className="font-mono text-[0.86rem]">
                      {baseRef} @ {baseSha.slice(0, 10)}
                    </code>
                  </Field>
                  <Field label="Author">
                    {author.name ? (
                      <code className="font-mono text-[0.86rem]">
                        {author.name} &lt;{author.email}&gt;
                      </code>
                    ) : (
                      <span className="text-bad">git user.name is not set</span>
                    )}
                  </Field>
                  <Field label="Pushes as">
                    {ghAccount ? (
                      <code className="font-mono text-[0.86rem]">{ghAccount}</code>
                    ) : (
                      <span className="text-warn">gh not authenticated</span>
                    )}
                  </Field>
                  <Field label="Keys">
                    no keys added or removed — values only
                  </Field>
                  <Field label="Files">
                    {pendingSource.length > 0 ? '2 files, one commit' : '1 file'}
                  </Field>
                </dl>
              </section>

              <section className="space-y-2">
                <label htmlFor="note" className="eyebrow block">
                  Note for the reviewer (optional)
                </label>
                <textarea
                  id="note"
                  rows={2}
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder="Anything the reviewer should know — a term you chose deliberately, a question…"
                  className="cell-input text-sm"
                />
              </section>

              {pendingSource.length > 0 && (
                <section className="space-y-2">
                  <h3 className="eyebrow text-warn">
                    {pendingSource.length} English ({sourceLocale}) reword
                    {pendingSource.length === 1 ? '' : 's'}
                  </h3>
                  <p className="text-muted text-[0.86rem]">
                    Changing English changes what every translation of these keys has
                    to convey. Reviewers will see this section first.
                  </p>
                  <ul className="space-y-2">
                    {pendingSource.map(({ key, value }) => (
                      <li key={key} className="border-warn border-l-2 pl-3">
                        <div className="font-mono text-ink text-[0.84rem] break-all">{key}</div>
                        <div className="text-bad text-[0.92rem] line-through decoration-1">
                          {sourceBaseValue(key)}
                        </div>
                        <div className="text-good text-[0.96rem]">{value}</div>
                      </li>
                    ))}
                  </ul>
                </section>
              )}

              {pending.length > 0 && (
              <section className="space-y-2">
                <h3 className="eyebrow">
                  {pending.length} French change{pending.length === 1 ? '' : 's'}
                </h3>
                <ul className="space-y-2">
                  {pending.map(({ key, value }) => {
                    const before = baseValue(key)
                    return (
                      <li key={key} className="border-accent border-l-2 pl-3">
                        <div className="font-mono text-ink text-[0.84rem] break-all">{key}</div>
                        <div className="text-bad text-[0.92rem] line-through decoration-1">
                          {before || '(no French value)'}
                        </div>
                        <div className="text-good text-[0.96rem]">{value}</div>
                      </li>
                    )
                  })}
                </ul>
              </section>
              )}
            </>
          )}

          {failure && (
            <section className="border-bad bg-bad-soft space-y-2 rounded-md border p-4">
              <h3 className="text-bad font-display font-semibold">Nothing was written</h3>
              <p className="text-ink2 text-sm">{failure.message}</p>
              {failure.findings && (
                <ul className="space-y-1">
                  {failure.findings.map((f, i) => (
                    <li key={`${f.key}-${i}`} className="text-[0.90rem]">
                      <code className="font-mono text-[0.86rem]">{f.key}</code> — {f.message}
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}

          {result && (
            <section className="space-y-4">
              <div
                className={`rounded-md border p-4 ${
                  result.pushed ? 'border-good bg-good-soft' : 'border-accent bg-accent-soft'
                }`}
              >
                <h3 className="font-display text-base font-semibold">
                  {result.pushed ? 'Pull request opened' : 'Dry run — nothing was pushed'}
                </h3>
                {result.prUrl ? (
                  <a
                    href={result.prUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="text-accent font-mono mt-1 block text-sm underline"
                  >
                    {result.prUrl}
                  </a>
                ) : (
                  <p className="text-ink2 mt-1 text-sm">
                    The commit was built on <code className="font-mono text-[0.86rem]">{result.branch}</code>{' '}
                    and then discarded, along with the temporary worktree. Your working tree was
                    never touched.
                  </p>
                )}
                {result.diffstat && (
                  <pre className="font-mono text-ink2 mt-2 text-[0.86rem] whitespace-pre-wrap">
                    {result.diffstat}
                  </pre>
                )}
              </div>

              {result.inserted.length > 0 && (
                <p className="text-muted text-sm">
                  Inserted {result.inserted.length} new key
                  {result.inserted.length === 1 ? '' : 's'} in the position the English file has
                  {result.inserted.length === 1 ? ' it' : ' them'}.
                </p>
              )}

              <div>
                <h4 className="eyebrow mb-1">Commands</h4>
                <ul className="space-y-0.5">
                  {result.commands.map((c, i) => (
                    <li key={i} className="font-mono flex items-center gap-2 text-[0.84rem]">
                      <Chip tone={c.ran ? (c.ok ? 'accent' : 'error') : 'neutral'}>
                        {c.ran ? 'ran' : 'skipped'}
                      </Chip>
                      <span className={c.ran ? 'text-ink2' : 'text-muted line-through'}>
                        git {c.command}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>

              <details>
                <summary className="eyebrow cursor-pointer">The patch</summary>
                <pre className="font-mono bg-raised border-line mt-2 max-h-72 overflow-auto rounded border p-3 text-[0.84rem] leading-relaxed">
                  {result.diff.split('\n').map((line, i) => (
                    <div
                      key={i}
                      className={
                        line.startsWith('+') && !line.startsWith('+++')
                          ? 'text-good'
                          : line.startsWith('-') && !line.startsWith('---')
                            ? 'text-bad'
                            : line.startsWith('@@')
                              ? 'text-accent'
                              : 'text-muted'
                      }
                    >
                      {line || ' '}
                    </div>
                  ))}
                </pre>
              </details>

              {result.warnings.length > 0 && (
                <details>
                  <summary className="eyebrow text-warn cursor-pointer">
                    {result.warnings.length} warning
                    {result.warnings.length === 1 ? '' : 's'} accepted
                  </summary>
                  <ul className="mt-2 space-y-1">
                    {result.warnings.map((f, i) => (
                      <li key={i} className="text-ink2 text-[0.90rem]">
                        <code className="font-mono text-[0.86rem]">{f.key}</code> — {f.message}
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </section>
          )}
        </div>

        <footer className="border-line bg-raised flex shrink-0 flex-wrap items-center gap-3 border-t px-5 py-3">
          {blockedCount > 0 ? (
            <span className="text-bad text-sm font-semibold">
              {blockedCount} value{blockedCount === 1 ? '' : 's'} fail a blocking check
            </span>
          ) : (
            <span className="text-muted text-[0.86rem]">
              <Kbd>Esc</Kbd> to close
            </span>
          )}
          <span className="flex-1" />
          <Button onClick={() => void run('dry-run')} disabled={busy !== null || !pending.length}>
            {busy === 'dry-run' ? 'Building…' : 'Dry run'}
          </Button>
          <Button
            variant="primary"
            onClick={() => void run('pull-request')}
            disabled={busy !== null || total === 0 || blockedCount > 0 || !allowPush}
            title={
              allowPush
                ? 'Create a branch, commit, push, and open a pull request'
                : 'Restart the console with --allow-push to enable this'
            }
          >
            {busy === 'pull-request' ? 'Opening…' : 'Open pull request'}
          </Button>
        </footer>
      </aside>
    </div>
  )
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[6rem_1fr] gap-3">
      <dt className="eyebrow pt-0.5">{label}</dt>
      <dd className="text-ink2">{children}</dd>
    </div>
  )
}
