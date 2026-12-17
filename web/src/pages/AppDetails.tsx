import { Editor } from './Catalog'
import { useState, type ReactNode } from 'react'
import { type Details, type Query, type Sessions, useRequest, useWorkspace } from '../workspace'
import { dateLabel, duration, rangeLabel, timestamp } from '../format'
import { AppIcon } from '../components/AppIcon'
import { Activity, Patterns } from '../components/Charts'
import { Filters } from '../components/Filters'
import { Change, Coverage, Devices, LoadState, Metric } from '../components/Metrics'

function History({ query, app }: { query: Query; app: Details }) {
  const { bridge, revision } = useWorkspace()
  const [offsets, setOffsets] = useState([0])
  const cursor = offsets[offsets.length - 1]
  const { data, ...load } = useRequest<Sessions>(bridge, 'sessions', { ...query, appId: app.id, cursor }, revision)
  const next = data?.nextCursor
  return <section className="panel stack">
    <div className="panel-head">
      <h2>История сессий</h2>
      <div className="toolbar">
        <button aria-label="Предыдущая страница" disabled={!cursor}
          onClick={() => setOffsets(offsets.slice(0, -1))}>‹</button>
        <span>Страница {offsets.length}</span>
        <button aria-label="Следующая страница" disabled={next == null}
          onClick={() => next != null && setOffsets([...offsets, next])}>›</button>
      </div>
    </div>
    {!data ? <LoadState {...load} /> : !data.items.length ? <p className="empty">Сессий нет</p> :
      <div>
        <div className="session muted"><span>Устройство и границы</span><span>Активно</span><span>Длительность</span></div>
        {data.items.map((item, index) => <div className="session" key={index}>
          <div>
            <b>{app.devices[item.device]?.name || item.device}</b>
            <small>{timestamp(item.startMs)} — {timestamp(item.endMs)}</small>
            {item.crossesBoundary && <small>Выходит за границы периода</small>}
          </div>
          <b>{duration(item.activeMs)}</b>
          <span>{duration(item.elapsedMs)}</span>
        </div>)}
      </div>}
  </section>
}

function Facts({ app }: { app: Details }) {
  const best = app.bestDay
  const fields: [string, string | number][] = [
    ['Первое использование', timestamp(app.firstMs)],
    ['Последнее использование', timestamp(app.lastMs)],
    ['Активных дней', app.activeDays],
    ['Самый активный день', best ? dateLabel(best) + ' · ' + duration(app.heatmap[best]) : '—'],
    ['Текущая серия, дней', app.streak],
    ['Лучшая серия, дней', app.bestStreak],
    ['Сессий', app.sessionCount],
    ['В среднем за сессию', duration(app.averageSessionMs)],
    ['Рекорд сессии за период', duration(app.longestMs)],
  ]
  return <section className="panel stack">
    <h2>За период</h2>
    <dl>{fields.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
  </section>
}

export function AppDetails({ appId, query, onBack, daily, game, children }: {
  appId: string; query: Query; onBack: () => void; daily?: boolean; game?: boolean; children?: ReactNode
}) {
  const { bridge, revision, catalog } = useWorkspace()
  const [editing, edit] = useState(false)
  const entry = catalog.apps.find(a => a.id === appId)
  const { data: app, ...load } = useRequest<Details>(bridge, 'app', { ...query, appId }, revision)
  const category = catalog.categories.find(c => c.id === app?.category)
  const compare = query.preset !== 'all'
  return <>
    <header className="page-head">
      <button onClick={onBack}>‹ Назад {daily?'к таймлайну':game?'к играм':'к статистике'}</button>
      {!daily && !game && <Filters query={query} details />}
    </header>
    {!app ? <LoadState {...load} /> : <article className="stack" aria-label={app.label}>
      <div className="detail-title">
        <AppIcon sourceId={app.sourceId} label={app.label} />
        <div>
          <h1>{app.label}</h1>
          <span className="muted"><i style={{ backgroundColor: category?.color }} />
            {[category?.name || app.category, ...app.tags].join(' · ')}</span>
        </div>
      </div>
      <div className="metrics">
        {game ? <Metric title="Самая долгая игра" ms={app.lifetimeLongestMs}>За один сеанс</Metric> :
          <Metric title="За период" ms={app.appsMs}>{rangeLabel(query)}</Metric>}
        <Metric title="За всё время" ms={app.lifetimeMs}>
          {app.lifetimeCoverage === 'partial' ? 'Неполные данные' : 'Вся история'}
        </Metric>
        <Metric title="В среднем за день" ms={app.averageMs}>С учётом дней без активности</Metric>
      </div>
      <Coverage report={app} />
      {entry && (editing ? <Editor app={entry} close={() => edit(false)}/> :
        <div><button onClick={() => edit(true)}>Изменить приложение</button></div>)}
      {children}
      {compare && app.previous && <div className="panel-head panel">
        <h2>Сравнение с предыдущим периодом</h2>
        <Change previous={app.previous} />
      </div>}
      {app.appsMs != null && <>
        <Activity query={query} averageMs={app.averageMs} buckets={Object.entries(app.heatmap)
          .sort(([a], [b]) => a.localeCompare(b))
          .map(([day, appsMs]) => ({ day, appsMs, categories: { [app.category]: appsMs } }))} />
        <Facts app={app} />
        {!!app.activeDays && <Patterns query={query} heatmap={app.heatmap} hours={app.hours} weekdays={app.weekdays} />}
      </>}
      {app.lifetimeMs != null && <section className="panel stack">
        <h2>За всё время</h2>
        <dl>
          <div><dt>Первое использование</dt><dd>{timestamp(app.lifetimeFirstMs)}</dd></div>
          <div><dt>Последнее использование</dt><dd>{timestamp(app.lifetimeLastMs)}</dd></div>
          <div><dt>Рекорд сессии за всё время</dt><dd>{duration(app.lifetimeLongestMs)}</dd></div>
        </dl>
      </section>}
      <section className="panel stack"><h2>По устройствам</h2><Devices row={app} /></section>
      {app.appsMs != null && <History query={query} app={app} key={JSON.stringify(query)} />}
    </article>}
  </>
}
