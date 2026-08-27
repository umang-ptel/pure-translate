/** All console state in one hook, so the components stay presentational. */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ApiError, api } from './api'
import type { Finding, Health, Row, RowsResponse, Usage } from './api'

export type FilterId =
  | 'all'
  | 'needsWork'
  | 'missing'
  | 'placeholder'
  | 'same'
  | 'translated'
  | 'varMismatch'
  | 'duplicated'
  | 'edited'
  | 'blocked'

export const FILTERS: { id: FilterId; label: string }[] = [
  { id: 'needsWork', label: 'Needs work' },
  { id: 'all', label: 'All' },
  { id: 'missing', label: 'Missing' },
  { id: 'placeholder', label: 'Untranslated' },
  { id: 'same', label: 'Same as EN' },
  { id: 'varMismatch', label: 'Placeholder mismatch' },
  { id: 'duplicated', label: 'Shared English' },
  { id: 'edited', label: 'Edited' },
  { id: 'blocked', label: 'Blocked' },
]

export type SortId = 'needsWork' | 'key' | 'edited' | 'namespace'

const STATUS_RANK: Record<Row['status'], number> = {
  missing: 0,
  placeholder: 1,
  same: 2,
  translated: 3,
}

const SET_ID = 'react'
const LOCALE = 'fr-CA'

export interface ViewRow extends Row {
  /** The target value being edited, which may differ from what git holds. */
  value: string
  edited: boolean
  /** The English as it would be after the commit. */
  sourceValue: string
  sourceEdited: boolean
  findings: Finding[]
  blocked: boolean
}

function useDebounced<T extends (...args: never[]) => void>(fn: T, ms: number) {
  const timer = useRef<number | undefined>(undefined)
  const latest = useRef(fn)
  latest.current = fn
  return useCallback(
    (...args: Parameters<T>) => {
      window.clearTimeout(timer.current)
      timer.current = window.setTimeout(() => latest.current(...args), ms)
    },
    [ms],
  )
}

export function useConsole() {
  const [health, setHealth] = useState<Health | null>(null)
  const [data, setData] = useState<RowsResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  /** key -> value being edited. Absent means "unchanged from git". */
  const [edits, setEdits] = useState<Record<string, string>>({})
  /** The same, for the English file. Separate because it is a separate file. */
  const [sourceEdits, setSourceEdits] = useState<Record<string, string>>({})
  const [findings, setFindings] = useState<Record<string, Finding[]>>({})

  /** Editing English is off until asked for: it is the key's definition. */
  const [allowEnglish, setAllowEnglish] = useState<boolean>(() => {
    try {
      return localStorage.getItem('i18n-allow-english') === '1'
    } catch {
      return false
    }
  })

  const [filter, setFilter] = useState<FilterId>('needsWork')
  const [sort, setSort] = useState<SortId>('needsWork')
  const [query, setQuery] = useState('')
  const [namespace, setNamespace] = useState<string | null>(null)
  const [dupGroup, setDupGroup] = useState<string | null>(null)

  const [usages, setUsages] = useState<Record<string, Usage[]> | null>(null)
  const [draftSavedAt, setDraftSavedAt] = useState<string | null>(null)

  // -- loading -------------------------------------------------------------

  const load = useCallback(async (refresh = false) => {
    setLoading(true)
    setError(null)
    try {
      const [h, d] = await Promise.all([api.health(), api.rows(SET_ID, LOCALE, refresh)])
      setHealth(h)
      setData(d)
      // A draft taken against an older commit is still useful, but the user
      // must be told rather than silently rebased onto different English.
      setEdits(d.draft.values ?? {})
      setSourceEdits(d.draft.sourceValues ?? {})
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  // -- drafts + validation, both debounced ---------------------------------

  const persist = useDebounced(
    (next: Record<string, string>, nextSource: Record<string, string>) => {
      if (!data) return
      void api
        .saveDraft(SET_ID, LOCALE, next, data.baseSha, nextSource)
        .then((r) => setDraftSavedAt(r.updatedAt))
        .catch(() => setDraftSavedAt(null))
    },
    700,
  )

  const revalidate = useDebounced(
    (next: Record<string, string>, nextSource: Record<string, string>) => {
    if (!data) return
    const changes = Object.entries(next).map(([key, value]) => ({ key, value }))
    const sourceChanges = Object.entries(nextSource).map(([key, value]) => ({ key, value }))
    if (!changes.length && !sourceChanges.length) {
      setFindings({})
      return
    }
    void api
      .validate(SET_ID, LOCALE, changes, sourceChanges)
      .then((r) => {
        const grouped: Record<string, Finding[]> = {}
        for (const f of r.findings) (grouped[f.key] ??= []).push(f)
        setFindings(grouped)
      })
      .catch(() => {
        /* Validation is advisory in the client; submit re-checks server-side. */
      })
    },
    350,
  )

  useEffect(() => {
    if (!data) return
    persist(edits, sourceEdits)
    revalidate(edits, sourceEdits)
  }, [edits, sourceEdits, data, persist, revalidate])

  useEffect(() => {
    try {
      localStorage.setItem('i18n-allow-english', allowEnglish ? '1' : '0')
    } catch {
      /* private window; the preference just will not persist */
    }
  }, [allowEnglish])

  // -- editing -------------------------------------------------------------

  const baseValue = useCallback(
    (key: string) => data?.rows.find((r) => r.key === key)?.target ?? '',
    [data],
  )

  const setValue = useCallback(
    (key: string, value: string) => {
      setEdits((prev) => {
        const next = { ...prev }
        const original = data?.rows.find((r) => r.key === key)?.target ?? ''
        if (value === original) delete next[key]
        else next[key] = value
        return next
      })
    },
    [data],
  )

  const sourceBaseValue = useCallback(
    (key: string) => data?.rows.find((r) => r.key === key)?.source ?? '',
    [data],
  )

  const setSourceValue = useCallback(
    (key: string, value: string) => {
      setSourceEdits((prev) => {
        const next = { ...prev }
        const original = data?.rows.find((r) => r.key === key)?.source ?? ''
        if (value === original) delete next[key]
        else next[key] = value
        return next
      })
    },
    [data],
  )

  const revert = useCallback((key: string) => {
    setEdits((prev) => {
      if (!(key in prev)) return prev
      const next = { ...prev }
      delete next[key]
      return next
    })
  }, [])

  const revertSource = useCallback((key: string) => {
    setSourceEdits((prev) => {
      if (!(key in prev)) return prev
      const next = { ...prev }
      delete next[key]
      return next
    })
  }, [])

  const revertAll = useCallback(async () => {
    setEdits({})
    setSourceEdits({})
    setFindings({})
    await api.clearDraft(SET_ID, LOCALE).catch(() => {})
    setDraftSavedAt(null)
  }, [])

  const applyFix = useCallback(
    async (keys: string[]) => {
      const values: Record<string, string> = {}
      for (const k of keys) values[k] = edits[k] ?? baseValue(k)
      const res = await api.fix(LOCALE, values)
      if (Object.keys(res.values).length) {
        setEdits((prev) => ({ ...prev, ...res.values }))
      }
      return Object.keys(res.values).length
    },
    [edits, baseValue],
  )

  const loadUsages = useCallback(async () => {
    if (usages) return
    try {
      const r = await api.whereUsed()
      setUsages(r.keys)
    } catch {
      setUsages({})
    }
  }, [usages])

  // -- derived rows --------------------------------------------------------

  const viewRows = useMemo<ViewRow[]>(() => {
    if (!data) return []
    return data.rows.map((row) => {
      const edited = row.key in edits
      const sourceEdited = row.key in sourceEdits
      const value = edited ? (edits[row.key] as string) : (row.target ?? '')
      const sourceValue = sourceEdited ? (sourceEdits[row.key] as string) : row.source
      const rowFindings = edited || sourceEdited ? (findings[row.key] ?? []) : []
      return {
        ...row,
        value,
        edited,
        sourceValue,
        sourceEdited,
        // Placeholders are judged against the English as it would be *after*
        // the commit, so editing either side re-derives the row.
        sourceVars: sourceEdited ? extractVars(sourceValue) : row.sourceVars,
        findings: rowFindings,
        blocked: rowFindings.some((f) => f.severity === 'error'),
      }
    })
  }, [data, edits, sourceEdits, findings])

  const matches = useCallback(
    (row: ViewRow, id: FilterId) => {
      switch (id) {
        case 'all':
          return true
        case 'needsWork':
          return row.status !== 'translated' || row.edited || row.sourceEdited
        case 'varMismatch':
          return (
            row.sourceVars.join('|') !==
            (row.edited ? extractVars(row.value) : row.targetVars).join('|')
          )
        case 'duplicated':
          return row.dupCount > 1
        case 'edited':
          return row.edited || row.sourceEdited
        case 'blocked':
          return row.blocked
        default:
          return row.status === id
      }
    },
    [],
  )

  const counts = useMemo(() => {
    const out = {} as Record<FilterId, number>
    for (const f of FILTERS) out[f.id] = viewRows.filter((r) => matches(r, f.id)).length
    return out
  }, [viewRows, matches])

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase()
    const filtered = viewRows.filter((row) => {
      if (dupGroup) return row.dupGroup === dupGroup
      if (!matches(row, filter)) return false
      if (namespace && row.ns !== namespace) return false
      if (q) {
        const hay = `${row.key} ${row.sourceValue} ${row.value}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })

    return filtered.sort((a, b) => {
      if (sort === 'key') return a.key.localeCompare(b.key)
      if (sort === 'namespace')
        return a.ns.localeCompare(b.ns) || a.key.localeCompare(b.key)
      if (sort === 'edited') {
        const ae = a.edited || a.sourceEdited
        const be = b.edited || b.sourceEdited
        if (ae !== be) return ae ? -1 : 1
      }
      const rank = STATUS_RANK[a.status] - STATUS_RANK[b.status]
      return rank !== 0 ? rank : a.key.localeCompare(b.key)
    })
  }, [viewRows, filter, namespace, query, sort, dupGroup, matches])

  const pending = useMemo(
    () => Object.entries(edits).map(([key, value]) => ({ key, value })),
    [edits],
  )
  const pendingSource = useMemo(
    () => Object.entries(sourceEdits).map(([key, value]) => ({ key, value })),
    [sourceEdits],
  )
  const pendingTotal = pending.length + pendingSource.length
  const blockedCount = useMemo(
    () => viewRows.filter((r) => (r.edited || r.sourceEdited) && r.blocked).length,
    [viewRows],
  )
  const warningCount = useMemo(
    () =>
      viewRows.filter(
        (r) =>
          (r.edited || r.sourceEdited) &&
          r.findings.some((f) => f.severity === 'warn'),
      ).length,
    [viewRows],
  )

  const focusDupGroup = useCallback((group: string | null) => {
    setDupGroup(group)
    if (group) setQuery('')
  }, [])

  return {
    setId: SET_ID,
    locale: LOCALE,
    health,
    data,
    loading,
    error,
    reload: load,

    rows: visible,
    allRows: viewRows,
    counts,
    pending,
    pendingSource,
    pendingTotal,
    blockedCount,
    warningCount,

    edits,
    sourceEdits,
    setValue,
    setSourceValue,
    revert,
    revertSource,
    revertAll,
    applyFix,
    baseValue,
    sourceBaseValue,
    allowEnglish,
    setAllowEnglish,

    filter,
    setFilter,
    sort,
    setSort,
    query,
    setQuery,
    namespace,
    setNamespace,
    dupGroup,
    focusDupGroup,

    usages,
    loadUsages,
    draftSavedAt,
  }
}

const VAR_RE = /\{\{\s*([\w.-]+?)\s*(?:,[^}]*)?\}\}/g

export function extractVars(value: string): string[] {
  const out = new Set<string>()
  for (const m of value.matchAll(VAR_RE)) if (m[1]) out.add(m[1])
  return [...out].sort()
}
