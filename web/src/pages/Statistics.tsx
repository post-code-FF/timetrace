import { useState } from 'react'
import { AppIcon } from '../components/AppIcon'
import { Filters } from '../components/Filters'
import { Activity } from '../components/Charts'
import { Change, Coverage, Devices, LoadState, Metric } from '../components/Metrics'
import { duration, rangeLabel, timestamp } from '../format'
import { type AppRow, type Query, type Summary, useRequest, useWorkspace } from '../workspace'

function Categories({ values, selected }: { values: Record<string, number>; selected: string | null }) {
  const { catalog, updateQuery } = useWorkspace()
  const items = Object.entries(values).filter(([, ms]) => ms > 0).sort((a, b) => b[1] - a[1])
  const total = items.reduce((sum, [, ms]) => sum + ms, 0)
  const categories = new Map(catalog.categories.map(c => [c.id, c]))
  return <section className="panel categories">
    <div className="panel-head"><h2>Категории</h2>
      {selected && <button onClick={() => updateQuery({ category: null })}>Все категории</button>}
    </div>
    {!total ? <p className="empty">Нет активности по категориям</p> : <>
      <div className="shares" aria-hidden="true">
        {items.map(([id, ms]) => <span key={id} style={{ flex: ms / total, backgroundColor: categories.get(id)?.color }} />)}
      </div>
      <div className="category-list">
        {items.map(([id, ms]) => <button key={id} aria-pressed={selected === id}
          onClick={() => updateQuery({ category: selected === id ? null : id })}>
          <i style={{ backgroundColor: categories.get(id)?.color }} />
          <span>{categories.get(id)?.name || id}</span>
          <b>{duration(ms)}</b><small>{Math.round(ms * 100 / total)}%</small>
        </button>)}
      </div>
    </>}
  </section>
}

type SortKey = 'appsMs' | 'lifetimeMs'
type Open = { onOpen: (appId: string) => void }

function ApplicationRow({ row, onOpen, compare }: Open & { row: AppRow; compare: boolean }) {
  const { catalog } = useWorkspace()
  const [expanded, setExpanded] = useState(false)
  const category = catalog.categories.find(c => c.id === row.category)
  const periodUnknown = row.coverage === 'none'
  return <div className="application-row">
    <div className="row-line">
      <button className="row-main columns" onClick={() => onOpen(row.id)} aria-label={row.label}>
        <span className="app-name">
          <AppIcon sourceId={row.sourceId} label={row.label} />
          <span>{row.label}</span>
        </span>
        <span className="category-name"><i style={{ backgroundColor: category?.color }} />{category?.name || row.category}</span>
        <b>{duration(periodUnknown ? null : row.appsMs)}{row.coverage === 'partial' && <small>Неполно</small>}</b>
        <span>{duration(row.lifetimeMs)}{row.lifetimeCoverage === 'partial' && <small>Неполно</small>}</span>
        {compare && <small className="delta"><Change previous={row.previous} /></small>}
      </button>
      <button className="expand" aria-label={'Устройства и ОС · ' + row.label}
        aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>⌄</button>
    </div>
    {expanded && <div className="breakdown"><Coverage report={row} /><Devices row={row} /></div>}
  </div>
}

function Library({ apps, compare, onOpen }: Open & { apps: AppRow[]; compare: boolean }) {
  const [search, setSearch] = useState('')
  const [library, setLibrary] = useState(false)
  const [order, setOrder] = useState<{ key: SortKey; desc: boolean }>({ key: 'appsMs', desc: true })
  const term = search.trim().toLocaleLowerCase()
  const rows = apps.filter(r => (term || library || r.appsMs !== 0) && r.label.toLocaleLowerCase().includes(term))
  rows.sort((a, b) => {
    const x = a[order.key], y = b[order.key]
    if (x == null || y == null) return Number(x == null) - Number(y == null)
    return order.desc ? y - x : x - y
  })
  function sort(key: SortKey, name: string) {
    return <button onClick={() => setOrder({ key, desc: order.key !== key || !order.desc })}>
      {name}{order.key === key ? order.desc ? ' ↓' : ' ↑' : ''}
    </button>
  }
  return <section className={'panel library' + (compare ? ' compare' : '')}>
    <div className="panel-head">
      <h2>Приложения</h2>
      <div className="toolbar">
        <input type="search" value={search} onChange={e => setSearch(e.target.value)}
          aria-label="Поиск по названию" placeholder="Поиск по названию" />
        <button aria-pressed={library} onClick={() => setLibrary(!library)}>Библиотека</button>
      </div>
    </div>
    <div className="columns row-head">
      <span>Название</span><span className="category-name">Категория</span>
      {sort('appsMs', 'За период')}{sort('lifetimeMs', 'За всё время')}
      {compare && <span className="delta">Изменение</span>}
    </div>
    {rows.map(row => <ApplicationRow key={row.id} row={row} compare={compare} onOpen={onOpen} />)}
    {!rows.length && <div className="empty">{term ? 'Приложения не найдены' : !apps.length ?
      'Нет истории по выбранным фильтрам' : 'В этом периоде нет активности. Откройте библиотеку, чтобы увидеть все приложения.'}</div>}
  </section>
}

export function Statistics({ query, onOpen }: Open & { query: Query }) {
  const { bridge, revision } = useWorkspace()
  const { data, ...load } = useRequest<Summary>(bridge, 'summary', query, revision)
  const compare = query.preset !== 'all'
  const starts = data?.apps.map(a => a.coverageStartMs).filter((v): v is number => v != null)
  return <>
    <header className="page-head"><h1>Статистика</h1><Filters query={query} /></header>
    {!data ? <LoadState {...load} /> : <>
      <div className="metrics">
        <Metric title="Время в приложениях" ms={data.appsMs}>
          {compare && data.previous ? <Change previous={data.previous} /> : rangeLabel(query)}
        </Metric>
        <Metric title="За устройствами" ms={data.presenceMs}>
          {query.category || query.tags.length ? 'Все категории' : 'Без пересечений'}
        </Metric>
        <Metric title="В среднем за день" ms={data.averageMs}>По приложениям</Metric>
      </div>
      <Coverage report={data} />
      {!!starts?.length && <small>Данные о запусках с {timestamp(Math.min(...starts))}</small>}
      <div className="overview">
        <Activity query={query} buckets={data.buckets} averageMs={data.averageMs} />
        <Categories values={data.categories} selected={query.category} />
      </div>
    </>}
    <div hidden={!data}>
      <Library apps={data?.apps || []} compare={compare} onOpen={onOpen} />
    </div>
  </>
}
