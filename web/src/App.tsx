import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from 'react'
import { type Bridge } from './bridge'
import { period } from './format'
import { type Catalog, type Query, type Settings, type Status, useRequest, WorkspaceContext } from './workspace'
import { LoadState } from './components/Metrics'
import { AppDetails } from './pages/AppDetails'
import { Statistics } from './pages/Statistics'

function accentStyle(value: string) {
  const accent = /^#[a-f0-9]{6}$/i.test(value) ? value : '#9575ff'
  const rgb = [1, 3, 5].map(i => parseInt(accent.slice(i, i + 2), 16))
  const [r, g, b] = rgb.map(channel => {
    const s = channel / 255
    return s <= .04045 ? s / 12.92 : Math.pow((s + .055) / 1.055, 2.4)
  })
  const light = .2126 * r + .7152 * g + .0722 * b > .179
  return {
    '--accent': accent, '--on-accent': light ? '#000' : '#fff',
    '--active': 'rgba(' + rgb.join(',') + ',.14)',
    '--tint': light ? 'rgba(255,255,255,.32)' : 'rgba(0,0,0,.24)',
  } as CSSProperties
}

export function App({ bridge }: { bridge: Bridge }) {
  const [revision, setRevision] = useState(0)
  const [statusVersion, setStatusVersion] = useState(0)
  const [route, setRoute] = useState<'stats' | `app/${string}`>('stats')
  const [filters, setFilters] = useState(() => ({
    ...period('last14'), devices: [] as string[], category: null as string | null, tags: [] as string[],
    tz: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
  }))
  const [error, setError] = useState('')
  const main = useRef<HTMLElement>(null)
  const scroll = useRef(0)
  const source = useRef<HTMLElement | null>(null)
  const catalogResult = useRequest<Catalog>(bridge, 'catalog', {}, revision)
  const settingsResult = useRequest<Settings>(bridge, 'settings', {}, revision)
  const statusResult = useRequest<Status>(bridge, 'status', {}, statusVersion + revision)
  const { data: catalog } = catalogResult
  const { data: settings } = settingsResult
  const { data: status } = statusResult
  const refresh = () => setRevision(n => n + 1)

  useEffect(() => bridge.subscribe(event => {
    if (event.event === 'status' || event.event === 'progress') setStatusVersion(n => n + 1)
    else refresh()
  }), [bridge])

  function openApp(id: string) {
    scroll.current = main.current?.scrollTop || 0
    source.current = document.activeElement as HTMLElement
    setRoute(`app/${id}`)
  }
  function back() { setRoute('stats') }
  useLayoutEffect(() => {
    if (!main.current) return
    if (route === 'stats') {
      source.current?.focus({ preventScroll: true })
      main.current.scrollTop = scroll.current
    } else {
      main.current.scrollTop = 0
      main.current.focus({ preventScroll: true })
    }
  }, [route])

  if (!catalog || !settings || !status) {
    const failed = [catalogResult, settingsResult, statusResult].find(r => r.error)
    return <main className="startup"><LoadState retry={refresh} {...failed} /></main>
  }
  const query: Query = { ...filters, gameMode: settings.gameMode, gapMinutes: settings.gapMinutes }
  const updateQuery = (patch: Partial<Query>) => setFilters(prev => ({ ...prev, ...patch }))
  async function saveSettings(patch: Partial<Settings>) {
    setError('')
    try {
      await bridge.call('settings', patch)
      refresh()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Не удалось сохранить настройку')
    }
  }
  const chooseDevice = (devices: string[]) => { updateQuery({ devices }); back() }
  return <WorkspaceContext.Provider value={{ bridge, revision, refresh, settings, saveSettings, catalog, status, updateQuery }}>
    <div className="shell" data-theme={settings.theme} style={accentStyle(settings.accent)}>
      <aside>
        <div className="brand">
          <svg width="34" height="34" viewBox="0 0 34 34" aria-hidden="true">
            <rect width="34" height="34" rx="10" fill="var(--accent)" />
            <path d="M7 18h5l3-9 5 16 2-10 2 3h3" stroke="var(--on-accent)" fill="none" strokeWidth="2.6"
              strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          TimeTrace
        </div>
        <nav><button aria-current="page" onClick={back}>Статистика</button></nav>
        <div className="sidebar-devices">
          <h3>Устройства</h3>
          <button onClick={() => chooseDevice([])} aria-pressed={!query.devices.length}><i />Все устройства</button>
          {catalog.devices.map(device => <button key={device.id} onClick={() => chooseDevice([device.id])}
            aria-pressed={query.devices.includes(device.id)}><i />{device.name}</button>)}
        </div>
      </aside>
      <main ref={main} tabIndex={-1} onKeyDown={e => {
        if (route !== 'stats' && e.key === 'Escape' && !e.defaultPrevented) back()
      }}>
        <div className="content stack">
          {error && <div role="alert" className="notice">{error} <button onClick={() => setError('')}>Закрыть</button></div>}
          {!status.mobile && !status.recording && <div className="notice">Запись активности остановлена</div>}
          {status.mobile && !catalog.devices.length && <div className="notice">Подключите первый компьютер в разделе синхронизации</div>}
          {status.incomplete && <div className="notice">Синхронизация ещё не завершена</div>}
          {status.progress != null && status.progress < 1 &&
            <div role="status">Обработка истории <progress max={1} value={status.progress} /></div>}
          <div className="stack" hidden={route !== 'stats'}>
            <Statistics query={query} onOpen={openApp} />
          </div>
          {route !== 'stats' && <AppDetails appId={route.slice(4)} query={query} onBack={back} />}
        </div>
      </main>
    </div>
  </WorkspaceContext.Provider>
}
