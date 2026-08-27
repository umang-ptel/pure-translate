/** Typed access to the Python API. One place that knows about the wire format. */

export type Severity = 'error' | 'warn' | 'info'
export type RowStatus = 'missing' | 'placeholder' | 'same' | 'translated'

export interface Finding {
  key: string
  gate: string
  severity: Severity
  message: string
  hint: string
}

export interface Row {
  key: string
  ns: string
  source: string
  target: string | null
  status: RowStatus
  dupGroup: string | null
  dupCount: number
  sourceVars: string[]
  targetVars: string[]
  lengthRatio: number | null
  plural: string | null
}

export interface Counts {
  total: number
  missing: number
  placeholder: number
  same: number
  translated: number
  varMismatch: number
  duplicated: number
  orphans: number
  needsWork: number
}

export interface NamespaceStat {
  ns: string
  total: number
  missing: number
  placeholder: number
  same: number
  translated: number
  needsWork: number
  done: number
}

export interface GateInfo {
  severity: Severity
  title: string
  why: string
}

export interface RowsResponse {
  setId: string
  label: string
  baseRef: string
  baseSha: string
  sourceLocale: string
  targetLocale: string
  sourcePath: string
  targetPath: string
  counts: Counts
  namespaces: NamespaceStat[]
  orphans: string[]
  rows: Row[]
  draft: {
    values: Record<string, string>
    sourceValues: Record<string, string>
    updatedAt: string
    count: number
    stale: boolean
  }
  lastChange: { sha: string; author: string; date: string; subject: string } | null
  gates: Record<string, GateInfo>
}

export interface Health {
  ok: boolean
  repo: string
  baseRef: string
  baseSha?: string
  baseRefPresent?: boolean
  allowPush: boolean
  autoFetch: boolean
  author: { name: string | null; email: string | null }
  head?: { branch: string; sha: string }
  gh?: { available: boolean; account: string | null }
  warnings?: string[]
  error?: string
}

export interface SubmitResult {
  intent: string
  dryRun: boolean
  branch: string
  baseSha: string
  commitSha: string | null
  message: string
  files: string[]
  changed: number
  changedTarget: number
  changedSource: number
  replaced: string[]
  inserted: string[]
  diff: string
  diffstat: string
  commands: { command: string; ran: boolean; ok: boolean; output: string }[]
  pushed: boolean
  prUrl: string | null
  warnings: Finding[]
}

export interface Usage {
  path: string
  line: number
  area: string
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly detail?: unknown,
  ) {
    super(message)
  }
}

/** Pull a human sentence out of FastAPI's several detail shapes. */
function detailMessage(detail: unknown, fallback: string): string {
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object') {
    const d = detail as Record<string, unknown>
    if (typeof d['message'] === 'string') return d['message']
    if (Array.isArray(d['detail'])) return fallback
  }
  return fallback
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response
  try {
    res = await fetch(path, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    })
  } catch {
    throw new ApiError(0, 'Cannot reach the console server. Is it still running?')
  }
  if (!res.ok) {
    let detail: unknown
    try {
      detail = (await res.json())?.detail
    } catch {
      detail = await res.text().catch(() => '')
    }
    throw new ApiError(
      res.status,
      detailMessage(detail, `Request failed (${res.status})`),
      detail,
    )
  }
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

export const api = {
  health: () => call<Health>('/api/health'),

  rows: (setId: string, locale: string, refresh = false) =>
    call<RowsResponse>(
      `/api/rows?setId=${encodeURIComponent(setId)}&locale=${encodeURIComponent(locale)}` +
        (refresh ? '&refresh=true' : ''),
    ),

  validate: (
    setId: string,
    locale: string,
    changes: { key: string; value: string }[],
    sourceChanges: { key: string; value: string }[] = [],
  ) =>
    call<{ findings: Finding[]; blocking: number }>('/api/validate', {
      method: 'POST',
      body: JSON.stringify({ setId, locale, changes, sourceChanges }),
    }),

  fix: (locale: string, values: Record<string, string>) =>
    call<{ values: Record<string, string> }>('/api/fix', {
      method: 'POST',
      body: JSON.stringify({ locale, values }),
    }),

  saveDraft: (
    setId: string,
    locale: string,
    values: Record<string, string>,
    baseSha: string,
    sourceValues: Record<string, string> = {},
  ) =>
    call<{ count: number; updatedAt: string }>(
      `/api/drafts?setId=${encodeURIComponent(setId)}&locale=${encodeURIComponent(locale)}`,
      { method: 'PUT', body: JSON.stringify({ values, sourceValues, baseSha }) },
    ),

  clearDraft: (setId: string, locale: string) =>
    call<{ ok: boolean }>(
      `/api/drafts?setId=${encodeURIComponent(setId)}&locale=${encodeURIComponent(locale)}`,
      { method: 'DELETE' },
    ),

  whereUsed: () =>
    call<{ sha: string; scannedFiles: number; keysFound: number; keys: Record<string, Usage[]>; caveat: string }>(
      '/api/whereused',
    ),

  duplicates: (setId: string, locale: string) =>
    call<{
      total: number
      inconsistent: number
      groups: {
        group: string
        source: string
        keys: string[]
        count: number
        distinctTargets: string[]
        inconsistent: boolean
      }[]
    }>(`/api/duplicates?setId=${encodeURIComponent(setId)}&locale=${encodeURIComponent(locale)}`),

  submit: (body: {
    setId: string
    locale: string
    baseSha: string
    changes: { key: string; value: string }[]
    sourceChanges?: { key: string; value: string }[]
    note?: string
    message?: string
    intent: 'dry-run' | 'pull-request'
  }) => call<SubmitResult>('/api/submit', { method: 'POST', body: JSON.stringify(body) }),

  exportUrl: (setId: string, locale: string, status: string) =>
    `/api/export.csv?setId=${encodeURIComponent(setId)}&locale=${encodeURIComponent(locale)}&status=${encodeURIComponent(status)}`,
}
