import { useState } from 'react'
import { AppIcon } from '../components/AppIcon'
import { LoadState } from '../components/Metrics'
import { Icon } from '../components/Navigation'
import { duration, timestamp } from '../format'
import { type Query, type Library, useRequest, useWorkspace } from '../workspace'

export function Games({query, onOpen}: {query: Query; onOpen: (id:string)=>void}) {
  const {bridge, revision, catalog, updateQuery} = useWorkspace()
  const report = useRequest<Library>(bridge, 'summary', {...query,view:'list'}, revision)
  const [search, find] = useState('')
  const games = report.data?.apps ?? []
  const rows = games.filter(game => game.label.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()))
    .sort((a,b) => (b.lifetimeMs ?? -1) - (a.lifetimeMs ?? -1) || a.label.localeCompare(b.label,'ru'))
  return <>
    <header className="page-head">
      <h1>Игры</h1>
      <select className="mobile-device" aria-label="Устройство" value={query.devices[0] || ''}
        onChange={e=>updateQuery({devices:e.target.value?[e.target.value]:[]})}>
        <option value="">Все устройства</option>
        {catalog.devices.map(d=><option key={d.id} value={d.id}>{d.name}</option>)}
      </select>
    </header>
    <section className="panel daily-list games">
      <div className="panel-head">
        <h2>За всё время</h2>
        <label className="quick-search"><Icon name="search"/><input type="search" aria-label="Поиск игр"
          value={search} placeholder="Поиск игр" onChange={e=>find(e.target.value)}/></label>
      </div>
      <p className="muted">Учитывается время с запуска до выхода из игры, даже когда окно свёрнуто. Сон компьютера не входит в итог.</p>
      {!report.data ? <LoadState {...report}/> : <>
        {games.length > 0 && <div className="daily-row daily-labels">
          <span>Игра</span><span>Последний сеанс</span><span>Наиграно ↓</span><span/>
        </div>}
        {rows.map(game=><button key={game.id} aria-label={game.label} className="daily-row" onClick={()=>onOpen(game.id)}>
          <span className="app-name"><AppIcon sourceId={game.sourceId} label={game.label}/>{game.label}</span>
          <span className="muted">{timestamp(game.lifetimeLastMs ?? null)}</span>
          <b>{duration(game.lifetimeMs)}</b>
          <Icon name="right"/>
        </button>)}
        {!rows.length && <p className="empty">{search ? 'Игры не найдены' :
          'Пока нет игр. Запустите игру или назначьте ей категорию «Игры» в разделе «Категории».'}</p>}
        {games.length > 0 && <small className="game-note">Только запуски, записанные TimeTrace. Часы из Steam не импортируются.</small>}
      </>}
    </section>
  </>
}
