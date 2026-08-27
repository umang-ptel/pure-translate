/** The grid. Virtualised, because 1,300+ rows of textareas is not free. */

import { useCallback, useEffect, useRef, useState } from 'react'
import { useVirtualizer } from '@tanstack/react-virtual'
import type { Usage } from '../api'
import type { ViewRow } from '../useConsole'
import { extractVars } from '../useConsole'
import { Chip, EditedPill, STATUS_STRIPE, StatusPill } from './bits'

const ROW_ESTIMATE = 86

/** One entry per file, so two call sites in the same file read as one place. */
function groupUsages(usages: Usage[]) {
  const byPath = new Map<string, { path: string; area: string; hits: number; lines: number[] }>()
  for (const u of usages) {
    const existing = byPath.get(u.path)
    if (existing) {
      existing.hits += 1
      existing.lines.push(u.line)
    } else {
      byPath.set(u.path, { path: u.path, area: u.area, hits: 1, lines: [u.line] })
    }
  }
  return [...byPath.values()].map((g) => ({
    ...g,
    title: `${g.path}:${g.lines.join(", ")}`,
  }))
}

interface Props {
  rows: ViewRow[]
  sourceLocale: string
  targetLocale: string
  showUsage: boolean
  allowEnglish: boolean
  usages: Record<string, Usage[]> | null
  onChange: (key: string, value: string) => void
  onSourceChange: (key: string, value: string) => void
  onRevert: (key: string) => void
  onRevertSource: (key: string) => void
  onFix: (key: string) => void
  onFocusDupGroup: (group: string) => void
}

export function Grid({
  rows,
  sourceLocale,
  targetLocale,
  showUsage,
  allowEnglish,
  usages,
  onChange,
  onSourceChange,
  onRevert,
  onRevertSource,
  onFix,
  onFocusDupGroup,
}: Props) {
  const scrollRef = useRef<HTMLDivElement>(null)

  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_ESTIMATE,
    overscan: 12,
    getItemKey: (index) => rows[index]?.key ?? index,
  })

  // Moving between rows with Enter has to work across a virtualised list, so
  // focus is driven by row index rather than by DOM order.
  const focusRow = useCallback(
    (index: number) => {
      if (index < 0 || index >= rows.length) return
      virtualizer.scrollToIndex(index, { align: 'auto' })
      // The row may not be mounted yet; wait a frame for it to appear.
      requestAnimationFrame(() => {
        const key = rows[index]?.key
        if (!key) return
        const el = scrollRef.current?.querySelector<HTMLTextAreaElement>(
          `textarea[data-key="${CSS.escape(key)}"]`,
        )
        el?.focus()
        el?.select()
      })
    },
    [rows, virtualizer],
  )

  useEffect(() => {
    virtualizer.measure()
  }, [rows.length, virtualizer])

  if (!rows.length) {
    return (
      <div className="text-muted flex h-full flex-col items-center justify-center gap-1 text-sm">
        <span>Nothing matches this filter.</span>
        <span className="text-[0.86rem]">Try “All”, or clear the search.</span>
      </div>
    )
  }

  const items = virtualizer.getVirtualItems()

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* Header */}
      <div className="border-line bg-surface text-muted eyebrow sticky top-0 z-10 grid shrink-0 items-center gap-3 border-b px-3 py-2"
        style={{ gridTemplateColumns: gridTemplate(showUsage) }}
      >
        <span>State</span>
        <span>Key</span>
        <span>
          English · {sourceLocale}
          {allowEnglish && <span className="text-accent normal-case"> · editable</span>}
        </span>
        <span>Français · {targetLocale}</span>
        <span>Signals</span>
        {showUsage && <span>Where used</span>}
      </div>

      {/* Body */}
      <div ref={scrollRef} className="min-h-0 flex-1 overflow-auto">
        <div style={{ height: virtualizer.getTotalSize(), position: 'relative' }}>
          {items.map((item) => {
            const row = rows[item.index]
            if (!row) return null
            return (
              <div
                key={item.key}
                ref={virtualizer.measureElement}
                data-index={item.index}
                style={{
                  position: 'absolute',
                  top: 0,
                  left: 0,
                  width: '100%',
                  transform: `translateY(${item.start}px)`,
                }}
              >
                <RowView
                  row={row}
                  index={item.index}
                  showUsage={showUsage}
                  allowEnglish={allowEnglish}
                  usages={usages?.[row.key] ?? null}
                  onChange={onChange}
                  onSourceChange={onSourceChange}
                  onRevert={onRevert}
                  onRevertSource={onRevertSource}
                  onFix={onFix}
                  onFocusDupGroup={onFocusDupGroup}
                  onNext={() => focusRow(item.index + 1)}
                  onPrev={() => focusRow(item.index - 1)}
                />
              </div>
            )
          })}
        </div>
      </div>
    </div>
  )
}

/** The English cell.
 *
 * Read-only text by default: the English *is* the key's definition, and a
 * translator should not be able to change it by brushing past a form field.
 * With English editing switched on, one click swaps in a textarea; Esc reverts
 * and blur commits. That keeps the grid readable while making the source
 * editable when someone deliberately wants it.
 */
function SourceCell({
  row,
  allowEnglish,
  onSourceChange,
  onRevertSource,
}: {
  row: ViewRow
  allowEnglish: boolean
  onSourceChange: (key: string, value: string) => void
  onRevertSource: (key: string) => void
}) {
  const [editing, setEditing] = useState(false)
  const ref = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    if (editing) {
      ref.current?.focus()
      ref.current?.select()
    }
  }, [editing])

  // Switching English editing off must not leave a cell mid-edit.
  useEffect(() => {
    if (!allowEnglish) setEditing(false)
  }, [allowEnglish])

  if (!allowEnglish) {
    return (
      <div className="text-ink2 text-[0.96rem] leading-snug">{row.sourceValue}</div>
    )
  }

  if (!editing) {
    return (
      <button
        type="button"
        onClick={() => setEditing(true)}
        title="Click to edit the English"
        aria-label={`Edit English for ${row.key}`}
        className={`cell-readonly cell-clickable hover:cell-clickable-hover text-left ${
          row.sourceEdited ? 'text-ink font-medium' : ''
        }`}
      >
        {row.sourceValue}
      </button>
    )
  }

  return (
    <div className="flex flex-col gap-1">
      <textarea
        ref={ref}
        rows={1}
        value={row.sourceValue}
        lang="en"
        spellCheck
        aria-label={`English value for ${row.key}`}
        onChange={(e) => onSourceChange(row.key, e.target.value)}
        onBlur={() => setEditing(false)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            e.preventDefault()
            onRevertSource(row.key)
            setEditing(false)
          } else if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault()
            setEditing(false)
          }
        }}
        className="cell-input border-accent text-[0.96rem]"
      />
      {row.sourceEdited && (
        <button
          type="button"
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => {
            onRevertSource(row.key)
            setEditing(false)
          }}
          className="font-mono text-muted hover:text-ink self-start text-[0.80rem] hover:underline"
        >
          revert English
        </button>
      )}
    </div>
  )
}

function gridTemplate(showUsage: boolean) {
  return showUsage
    ? 'minmax(96px,7rem) minmax(170px,15rem) minmax(150px,1fr) minmax(210px,1.25fr) minmax(110px,9rem) minmax(150px,14rem)'
    : 'minmax(96px,7rem) minmax(180px,17rem) minmax(160px,1fr) minmax(220px,1.3fr) minmax(120px,12rem)'
}

interface RowProps {
  row: ViewRow
  index: number
  showUsage: boolean
  allowEnglish: boolean
  usages: Usage[] | null
  onChange: (key: string, value: string) => void
  onSourceChange: (key: string, value: string) => void
  onRevert: (key: string) => void
  onRevertSource: (key: string) => void
  onFix: (key: string) => void
  onFocusDupGroup: (group: string) => void
  onNext: () => void
  onPrev: () => void
}

function RowView({
  row,
  showUsage,
  allowEnglish,
  usages,
  onChange,
  onSourceChange,
  onRevert,
  onRevertSource,
  onFix,
  onFocusDupGroup,
  onNext,
  onPrev,
}: RowProps) {
  const currentVars = row.edited ? extractVars(row.value) : row.targetVars
  const varsMatch = row.sourceVars.join('|') === currentVars.join('|')
  const ratio =
    row.value && row.sourceValue.length >= 8
      ? row.value.length / row.sourceValue.length
      : null

  const parts = row.key.split('.')
  const leaf = parts.pop()

  return (
    <div
      className={`border-hairline grid items-start gap-3 border-b px-3 py-2 ${
        row.edited || row.sourceEdited ? 'bg-accent-soft' : 'hover:bg-raised'
      }`}
      style={{ gridTemplateColumns: gridTemplate(showUsage) }}
    >
      {/* State */}
      <div className="flex items-start gap-2">
        <span className={`mt-1 h-8 w-[3px] shrink-0 rounded-full ${STATUS_STRIPE[row.status]}`} />
        <div className="flex flex-wrap gap-1">
          <StatusPill status={row.status} />
          {row.edited && <EditedPill />}
          {row.sourceEdited && <EditedPill label="EN edited" />}
        </div>
      </div>

      {/* Key */}
      <div className="font-mono text-[0.84rem] leading-relaxed break-all">
        <span className="text-muted">{parts.length ? `${parts.join('.')}.` : ''}</span>
        <span className="text-ink">{leaf}</span>
      </div>

      {/* English — plain text unless English editing is switched on */}
      <SourceCell
        row={row}
        allowEnglish={allowEnglish}
        onSourceChange={onSourceChange}
        onRevertSource={onRevertSource}
      />

      {/* French */}
      <div className="flex flex-col gap-1">
        <textarea
          data-key={row.key}
          rows={1}
          value={row.value}
          placeholder="Not translated"
          spellCheck
          lang={row.value ? 'fr-CA' : undefined}
          aria-label={`French value for ${row.key}`}
          onChange={(e) => onChange(row.key, e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              onNext()
            } else if (e.key === 'Escape') {
              e.preventDefault()
              onRevert(row.key)
            } else if (e.key === 'ArrowDown' && e.altKey) {
              e.preventDefault()
              onNext()
            } else if (e.key === 'ArrowUp' && e.altKey) {
              e.preventDefault()
              onPrev()
            }
          }}
          className={`cell-input text-[0.96rem] ${
            row.blocked ? 'border-bad bg-bad-soft' : ''
          } ${!row.value ? 'border-dashed' : ''}`}
        />
        {row.findings.length > 0 && (
          <ul className="flex flex-col gap-0.5">
            {row.findings.slice(0, 3).map((f) => (
              <li
                key={f.gate}
                className={`text-[0.86rem] leading-snug ${
                  f.severity === 'error'
                    ? 'text-bad'
                    : f.severity === 'warn'
                      ? 'text-warn'
                      : 'text-muted'
                }`}
                title={f.hint}
              >
                {f.message}
              </li>
            ))}
          </ul>
        )}
        {row.edited && (
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => onFix(row.key)}
              className="font-mono text-accent text-[0.80rem] hover:underline"
              title="Normalise whitespace and apply fr-CA typography"
            >
              tidy
            </button>
            <button
              type="button"
              onClick={() => onRevert(row.key)}
              className="font-mono text-muted hover:text-ink text-[0.80rem] hover:underline"
            >
              revert
            </button>
          </div>
        )}
      </div>

      {/* Signals */}
      <div className="flex flex-wrap gap-1">
        {row.sourceVars.map((v) => (
          <Chip
            key={v}
            tone={varsMatch ? 'accent' : 'error'}
            title={
              varsMatch
                ? 'Placeholder present in both languages'
                : 'This placeholder is missing from the translation'
            }
          >
            {`{{${v}}}`}
          </Chip>
        ))}
        {!varsMatch && <Chip tone="error">mismatch</Chip>}
        {row.dupCount > 1 && row.dupGroup && (
          <Chip
            onClick={() => onFocusDupGroup(row.dupGroup as string)}
            title={`Show the ${row.dupCount} keys that share this English string`}
          >
            ×{row.dupCount} shared
          </Chip>
        )}
        {row.plural && <Chip title="i18next plural form">_{row.plural}</Chip>}
        {ratio !== null && ratio > 1.7 && (
          <Chip tone="warn" title="Much longer than the English — check it still fits">
            +{Math.round((ratio - 1) * 100)}%
          </Chip>
        )}
      </div>

      {/* Where used */}
      {showUsage && (
        <div className="text-muted flex flex-col gap-0.5 text-[0.84rem]">
          {usages === null ? (
            <span className="opacity-60">…</span>
          ) : usages.length === 0 ? (
            <span className="italic opacity-70" title="Keys built at runtime cannot be found statically">
              no static ref
            </span>
          ) : (
            <>
              {groupUsages(usages)
                .slice(0, 2)
                .map((g) => (
                  <span key={g.path} className="font-mono truncate" title={g.title}>
                    {g.area}
                    {g.hits > 1 && <span className="opacity-60"> ×{g.hits}</span>}
                  </span>
                ))}
              {groupUsages(usages).length > 2 && (
                <span className="opacity-70">+{groupUsages(usages).length - 2} more</span>
              )}
            </>
          )}
        </div>
      )}
    </div>
  )
}
