import { Preferences } from './pages/Settings'
import { CatalogPage } from './pages/Catalog'
import { Sync } from './pages/Sync'
import { Games } from './pages/Games'
import { Timeline } from './pages/Timeline'
import { Navigation, type Page } from './components/Navigation'
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from 'react'
import { type Bridge } from './bridge'
import { period, type Period } from './format'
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
  const [page, setPage] = useState<Page>('timeline')
  const [detail, setDetail] = useState<string>()
  const [day, setDay] = useState(() => period('today'))
  const [range, setRange] = useState<Period>()
  const [gameDevices, setGameDevices] = useState<string[]>([])
  const [chosen,setChosen] = useState<string[]>()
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
    setDetail(id)
  }
  function back() { setDetail(undefined) }
  function go(next:Page) {
    if (page !== next) { scroll.current = 0; source.current = null }
    setPage(next)
    back()
  }
  useLayoutEffect(() => {
    if (!main.current) return
    if (!detail) {
      source.current?.focus({ preventScroll: true })
      main.current.scrollTop = scroll.current
    } else {
      main.current.scrollTop = 0
      main.current.focus({ preventScroll: true })
    }
  }, [detail,page])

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
  const daily: Query = { ...query, ...day, gameMode:'screen', category:null, tags:[],
    devices: chosen ?? (status.localDevice ? [status.localDevice] : []) }
  const games: Query = { ...query, ...period('all'), gameMode:'runtime', category:'games', tags:[], devices:gameDevices }
  const current = page === 'timeline' ? { ...daily, ...range } : page === 'game' ? games : query
  const change = (patch:Partial<Query>) => {
    if (page === 'timeline' && patch.devices) setChosen(patch.devices)
    else if (page === 'game' && patch.devices) setGameDevices(patch.devices)
    else updateQuery(patch)
  }
  const chooseDevice = (devices: string[]) => {
    change({devices})
    go(page === 'timeline' || page === 'game' ? page : 'stats')
  }
  return <WorkspaceContext.Provider value={{ bridge, revision, refresh, settings, saveSettings, catalog, status, updateQuery:change }}>
    <div className="shell" data-theme={settings.theme} style={accentStyle(settings.accent)}>
      <Navigation page={page} go={go} choose={chooseDevice} devices={current.devices}/>
      <main ref={main} tabIndex={-1} onKeyDown={e => {
        if (detail && e.key === 'Escape' && !e.defaultPrevented) back()
      }}>
        <div className="content stack">
          {error && <div role="alert" className="notice">{error} <button onClick={() => setError('')}>Закрыть</button></div>}
          {!status.mobile && !status.recording && <div className="notice">Запись активности остановлена</div>}
          {status.mobile && !catalog.devices.length && <div className="notice">Подключите первый компьютер в разделе синхронизации</div>}
          {status.incomplete && <div className="notice">Синхронизация ещё не завершена</div>}
          {status.progress != null && status.progress < 1 &&
            <div role="status">Обработка истории <progress max={1} value={status.progress} /></div>}
          <div className="stack" hidden={!!detail}>
            {page === 'timeline' ? <Timeline query={daily} range={range} onRange={setRange} onOpen={openApp}
              onDay={date=>{setRange(undefined); setDay(period('custom',date))}}/> :
              page === 'game' ? <Games query={games} onOpen={openApp}/> :
              page === 'stats' ? <Statistics query={query} onOpen={openApp}/> :
              page === 'grid' ? <CatalogPage/> : page === 'sync' ? <Sync/> : <Preferences/>}
          </div>
          {detail && <AppDetails appId={detail} query={current} onBack={back} daily={page==='timeline'} game={page==='game'} />}
        </div>
      </main>
    </div>
  </WorkspaceContext.Provider>
}
