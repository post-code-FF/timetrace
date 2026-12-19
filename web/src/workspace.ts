import { createContext, useContext, useEffect, useState } from 'react'
import type { Bridge } from './bridge'
import type { Period } from './format'

export type Device = { id: string; name: string; os: string }
export type Category = { system?: boolean; id: string; name: string; color: string; icon: string }
export type Application = { devices?: string[]; device?: string; sources?: string[]; review?: boolean; id: string; label: string; sourceId: string; category: string; tags: string[] }
export type Catalog = {
  iconRevision?: string
  categories: Category[]
  apps: Application[]
  devices: Device[]
  tags: string[]
}
export type Settings = {
  updateHours?: number
  autoInstall?: boolean
  idleMinutes?: number
  autostart?: boolean
  gameMode: 'screen' | 'runtime'
  gapMinutes: number
  theme: 'dark' | 'light' | 'system'
  accent: string
}
export type UpdateState = {
  version: string; preview?: boolean; available?: string; busy: boolean; message?: string; checked?: number
}
export type Status = { updates?: UpdateState; unavailable?: boolean; notice?: string; localDevice?: string; recording: boolean; mobile: boolean; progress?: number; incomplete?: boolean }
export type Query = Period & Pick<Settings, 'gameMode' | 'gapMinutes'> & {
  devices: string[]
  category: string | null
  tags: string[]
  tz: string
}
export type Comparison = {
  appsMs: number
  deltaMs: number | null
  percent: number | null
  label: string
}
type Coverage = 'none' | 'partial' | 'full'
type Totals = {
  appsMs: number | null
  lifetimeMs: number | null
  previous: Comparison | null
  coverage: Coverage
}
export type AppRow = Application & Totals & {
  lifetimeLastMs?: number | null
  coverageStartMs: number | null
  lifetimeCoverage?: Coverage
  devices: Record<string, Pick<Device, 'name' | 'os'> & Pick<Totals, 'appsMs' | 'lifetimeMs'>>
}
export type Library = {
  appsMs: number
  presenceMs: number
  apps: Pick<AppRow,'id'|'sourceId'|'label'|'category'|'appsMs'|'lifetimeMs'|'lifetimeLastMs'>[]
}
export type Bucket = { day: string; categories: Record<string, number>; appsMs: number }
export type Summary = Totals & {
  presenceMs: number
  averageMs: number | null
  buckets: Bucket[]
  categories: Record<string, number>
  apps: AppRow[]
}
export type Details = AppRow & {
  firstMs: number | null
  lastMs: number | null
  lifetimeFirstMs: number | null
  lifetimeLastMs: number | null
  averageMs: number | null
  heatmap: Record<string, number>
  hours: number[]
  weekdays: number[]
  activeDays: number
  bestDay: string | null
  streak: number
  bestStreak: number
  sessionCount: number
  lifetimeLongestMs: number
  longestMs: number
  averageSessionMs: number
}
export type Sessions = {
  items: {
    device: string
    startMs: number
    endMs: number
    elapsedMs: number
    activeMs: number
    crossesBoundary: boolean
  }[]
  nextCursor: number | null
}

type Workspace = {
  bridge: Bridge
  catalog: Catalog
  settings: Settings
  status: Status
  saveSettings: (patch: Partial<Settings>) => Promise<void>
  updateQuery: (patch: Partial<Query>) => void
  revision: number
  refresh: () => void
}
export const WorkspaceContext = createContext<Workspace | null>(null)
export function useWorkspace() {
  const workspace = useContext(WorkspaceContext)
  if (!workspace) throw new Error('Нет подключения к ядру')
  return workspace
}

// JSON is the wire format. Keep the last view during background refreshes only
// when the method and filters match. Clean up even when the host cannot cancel.
export function useRequest<T>(bridge: Bridge, method: string, params: object, revision = 0) {
  const key = JSON.stringify(params)
  const [attempt, retry] = useState(0)
  const [response, setResponse] = useState<{
    method: string; key: string; data?: T; error?: string
  }>()
  useEffect(() => {
    let active = true
    bridge.call<T>(method, JSON.parse(key)).then(
      data => { if (active) setResponse({ method, key, data }) },
      reason => { if (active) setResponse({ method, key, error: reason?.message || 'Нет связи с ядром' }) },
    )
    return () => { active = false }
  }, [bridge, method, key, revision, attempt])
  const current = response?.key === key && response.method === method ? response : undefined
  return {
    data: current?.data, error: current?.error,
    retry() { setResponse(undefined); retry(n => n + 1) },
  }
}

export function useAction() {
  const { bridge, refresh } = useWorkspace()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function run<T>(method: string, params: object, success?: (data: T) => void, reload = true) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const result = await bridge.call<T>(method, params)
      success?.(result)
      if (reload) refresh()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Нет связи с ядром')
    } finally {
      setBusy(false)
    }
  }
  return { busy, error, run }
}
