/** Small shared presentational pieces. */

import type { ReactNode } from 'react'
import type { RowStatus, Severity } from '../api'

export const STATUS_LABEL: Record<RowStatus, string> = {
  missing: 'Missing',
  placeholder: 'Untranslated',
  same: 'Same as EN',
  translated: 'Translated',
}

const STATUS_CLASS: Record<RowStatus, string> = {
  missing: 'bg-bad-soft text-bad',
  placeholder: 'bg-warn-soft text-warn',
  same: 'bg-raised text-muted border border-line',
  translated: 'bg-good-soft text-good',
}

export const STATUS_STRIPE: Record<RowStatus, string> = {
  missing: 'bg-bad',
  placeholder: 'bg-warn',
  same: 'bg-muted',
  translated: 'bg-good',
}

export function StatusPill({ status }: { status: RowStatus }) {
  return (
    <span
      className={`eyebrow inline-block rounded px-1.5 py-0.5 leading-4 whitespace-nowrap ${STATUS_CLASS[status]}`}
    >
      {STATUS_LABEL[status]}
    </span>
  )
}

export function EditedPill({ label = 'edited' }: { label?: string }) {
  return (
    <span className="eyebrow bg-accent text-surface inline-block rounded px-1.5 py-0.5 leading-4">
      {label}
    </span>
  )
}

const SEVERITY_CLASS: Record<Severity, string> = {
  error: 'text-bad border-bad bg-bad-soft',
  warn: 'text-warn border-warn bg-warn-soft',
  info: 'text-muted border-line bg-surface',
}

export function Chip({
  children,
  tone = 'neutral',
  title,
  onClick,
}: {
  children: ReactNode
  tone?: Severity | 'neutral' | 'accent'
  title?: string
  onClick?: () => void
}) {
  const cls =
    tone === 'neutral'
      ? 'text-muted border-line bg-surface'
      : tone === 'accent'
        ? 'text-accent border-accent bg-accent-soft'
        : SEVERITY_CLASS[tone]
  const Tag = onClick ? 'button' : 'span'
  return (
    <Tag
      {...(onClick ? { type: 'button' as const, onClick } : {})}
      title={title}
      className={`font-mono inline-flex items-center gap-1 rounded border px-1.5 py-px text-[0.78rem] whitespace-nowrap ${cls} ${
        onClick ? 'cursor-pointer hover:brightness-95' : ''
      }`}
    >
      {children}
    </Tag>
  )
}

export function Button({
  children,
  onClick,
  variant = 'ghost',
  disabled,
  title,
  type = 'button',
}: {
  children: ReactNode
  onClick?: () => void
  variant?: 'primary' | 'ghost' | 'danger'
  disabled?: boolean
  title?: string
  type?: 'button' | 'submit'
}) {
  const base =
    'rounded-md px-3 py-1.5 text-sm font-semibold whitespace-nowrap transition-colors disabled:opacity-45 disabled:cursor-not-allowed'
  const styles = {
    primary: 'bg-accent text-surface hover:brightness-110 border border-accent',
    ghost: 'bg-surface text-ink2 border border-line hover:border-muted hover:text-ink',
    danger: 'bg-surface text-bad border border-line hover:border-bad',
  }[variant]
  return (
    <button type={type} onClick={onClick} disabled={disabled} title={title} className={`${base} ${styles}`}>
      {children}
    </button>
  )
}

export function Kbd({ children }: { children: ReactNode }) {
  return (
    <kbd className="font-mono border-line text-ink2 bg-surface rounded border border-b-2 px-1 text-[0.80rem]">
      {children}
    </kbd>
  )
}

export function ProgressBar({ done, total }: { done: number; total: number }) {
  const pct = total ? Math.round((done / total) * 100) : 0
  return (
    <div className="bg-raised h-1 w-full overflow-hidden rounded-full" title={`${pct}% done`}>
      <div
        className={pct === 100 ? 'bg-good h-full' : 'bg-accent h-full'}
        style={{ width: `${pct}%` }}
      />
    </div>
  )
}

export function Spinner({ label }: { label: string }) {
  return (
    <div className="text-muted flex h-full items-center justify-center gap-3 text-sm">
      <span className="border-line border-t-accent size-4 animate-spin rounded-full border-2" />
      {label}
    </div>
  )
}
