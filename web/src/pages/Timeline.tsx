import { useState } from 'react'
import { AppIcon } from '../components/AppIcon'
import { Coverage, LoadState } from '../components/Metrics'
import { dateKey, daysAfter, duration, localDay, period } from '../format'
import { type Query, type Summary, useRequest, useWorkspace } from '../workspace'
import { Icon } from '../components/Navigation'

type State = 'active' | 'idle' | 'sleep'
type Interval = {device: string; startMs: number; endMs: number; appId?: string; state?: State}
const states = {active:'Активность', idle:'Простой', sleep:'Сон'}
const colors = ['#a78bfa','#ff9761','#5bb5ff','#f472ab','#55d5c6','#ffc657','#8089ff','#a5d672']
const clock = (ms: number) => new Date(ms).toLocaleTimeString('ru', {hour:'2-digit', minute:'2-digit', second:'2-digit'})
const two = (n: number) => String(n).padStart(2,'0')
function exact(ms: number | null) {
  if (ms == null) return 'Нет данных'
  const sec = Math.floor(ms/1000)
  return Math.floor(sec/3600) + ':' + two(Math.floor(sec/60)%60) + ':' + two(sec%60)
}

function Tracks({ intervals, query, color, selected, highlight, open }: {
  intervals: Interval[]; query: Query; color: (id:string)=>string; selected?: string
  highlight: (id?: string)=>void; open: (id:string)=>void
}) {
  const {catalog} = useWorkspace()
  const [tip, setTip] = useState<Interval>()
  const devices = catalog.devices.filter(d=>!query.devices.length || query.devices.includes(d.id))
  const labels = new Map(catalog.apps.map(a=>[a.id,a.label]))
  if (!intervals.length) return <p className="empty">За этот день нет записей</p>
  const start = intervals.reduce((a,b)=>Math.min(a,b.startMs),query.endMs)
  const end = intervals.reduce((a,b)=>Math.max(a,b.endMs),query.startMs)
  const span = Math.max(1,end-start)
  const position = (ms:number)=>(ms-start)*100/span
  const step = [1,5,10,15,30,60,120,180,240].find(n=>span<=n*60000*11) || 240
  const ticks: number[] = []
  const first = new Date(start)
  first.setMinutes(Math.ceil(first.getMinutes()/step)*step,0,0)
  for(let t=+first;t<end;t+=step*60000) if(position(t)>=0 && position(t)<94) ticks.push(t)
  const now = Date.now()
  const name = (s:Interval) => (s.state ? states[s.state] : labels.get(s.appId!) || 'Приложение')
    + ' · ' + clock(s.startMs) + ' – ' + clock(s.endMs)
  function show(s?:Interval) { setTip(s); highlight(s?.appId) }
  return <div className="tracks">
    <div className="axis">{ticks.map(t=><small key={t} style={{left:position(t)+'%'}}>{clock(t).slice(0,5)}</small>)}</div>
    {devices.map(device=><div key={device.id} aria-label={'Дорожки · '+device.name} className="pair">
      {devices.length>1 && <b>{device.name}</b>}
      {[true,false].map(presence=><div className="lane" key={String(presence)}>
        <span><Icon name={presence?'pulse':'grid'}/>{presence?'Активность':'Приложения'}</span>
        <div className="strip">
          {intervals.filter(s=>s.device===device.id && !!s.state===presence).map((s,i)=>
            <button key={i} aria-label={name(s)} className={s.state || (selected && selected!==s.appId?'dim':'')}
              style={{left:position(s.startMs)+'%', width:(s.endMs-s.startMs)*100/span+'%',
                backgroundColor:s.appId ? color(s.appId) : undefined}}
              onMouseEnter={()=>show(s)} onMouseLeave={()=>show()} onFocus={()=>show(s)} onBlur={()=>show()}
              onClick={()=>s.appId ? open(s.appId) : show(s)} />)}
          {ticks.map(t=><em key={t} style={{left:position(t)+'%'}}/>)}
        </div>
      </div>)}
    </div>)}
    {now>=start && now<=end+90000 && <div className="marker" style={{left:Math.min(100,position(now))+'%'}}><small>{clock(now).slice(0,5)}</small></div>}
    {tip && <div role="tooltip" className="chart-tip">{name(tip)} · {duration(tip.endMs-tip.startMs)}</div>}
  </div>
}

export function Timeline({ query, onDay, onOpen }: {query: Query; onDay:(day:Date)=>void; onOpen:(id:string)=>void}) {
  const {bridge, revision, catalog, saveSettings, updateQuery} = useWorkspace()
  const {startMs,endMs,tz,devices} = query
  const tracks = useRequest<{intervals:Interval[]}>(bridge,'timeline',{startMs,endMs,tz,devices},revision)
  const report = useRequest<Summary>(bridge,'summary',query,revision)
  const [selected,highlight] = useState<string>()
  const [search,find] = useState('')
  const [sort,setSort] = useState<'appsMs'|'lifetimeMs'>('appsMs')
  const [desc,setDesc] = useState(true)
  const today = period('today').startMs===startMs
  const day = new Date(startMs)
  const data = report.data
  const rows = (data?.apps || []).filter(r=>r.appsMs!==0 && r.label.toLowerCase().includes(search.trim().toLowerCase()))
  rows.sort((a,b)=>a[sort]==null || b[sort]==null ? Number(a[sort]==null)-Number(b[sort]==null) :
    (a[sort]!-b[sort]!)*(desc?-1:1))
  const palette = new Map(catalog.apps.map((app,i)=>[app.id,colors[i%colors.length]]))
  const color = (id:string)=>palette.get(id) || colors[0]
  function order(key:typeof sort,title:string) {
    return <button onClick={()=>{setDesc(key!==sort || !desc);setSort(key)}}>{title}{sort===key && (desc?' ↓':' ↑')}</button>
  }
  return <>
    <header className="page-head daily-head">
      <h1>Таймлайн</h1>
      <div className="toolbar">
        {!today && <button onClick={()=>onDay(new Date())}>Сегодня</button>}
        <div className="day-picker">
          <button aria-label="Предыдущий день" onClick={()=>onDay(daysAfter(day,-1))}><Icon name="left"/></button>
          <label><Icon name="calendar"/>{today?'Сегодня, ':''}{day.toLocaleDateString('ru',{day:'numeric',month:'long',year:today?undefined:'numeric'})}
            <input aria-label="Дата" type="date" value={dateKey(day)} max={dateKey(new Date())}
              onChange={e=>e.target.value && onDay(localDay(e.target.value))}/></label>
          <button disabled={today} aria-label="Следующий день" onClick={()=>onDay(daysAfter(day,1))}><Icon name="right"/></button>
        </div>
      </div>
      <select className="mobile-device" aria-label="Устройство" value={devices[0] || ''} onChange={e=>updateQuery({devices:e.target.value?[e.target.value]:[]})}>
        <option value="">Все устройства</option>{catalog.devices.map(d=><option key={d.id} value={d.id}>{d.name}</option>)}
      </select>
    </header>
    <section className="panel timeline">
      <div className="panel-head"><h2>Активность за день</h2><div className="legend">
        <span><i className="active"/>За компьютером</span><span><i className="idle"/>Простой</span><span><i className="sleep"/>Сон</span>
      </div></div>
      {tracks.data ? <Tracks query={query} intervals={tracks.data.intervals} color={color} selected={selected}
        highlight={highlight} open={onOpen}/> : <LoadState {...tracks}/>}
      {data && <div className="day-totals">
        <span><Icon name="monitor"/>За устройствами <b>{duration(data.presenceMs)}</b></span>
        <span><Icon name="grid"/>В приложениях <b>{duration(data.appsMs)}</b></span>
      </div>}
    </section>
    <section className="panel daily-list">
      <div className="panel-head"><h2>Приложения</h2>
        <div className="toolbar">
          <label className="game-mode"><Icon name="game"/>Игры
            <select aria-label="Время в играх" value={query.gameMode}
              onChange={e=>saveSettings({gameMode:e.target.value as Query['gameMode']})}>
              <option value="screen">На экране</option><option value="runtime">Общее время запуска</option>
            </select>
          </label>
          <label className="quick-search"><Icon name="search"/><input type="search" aria-label="Поиск программ" placeholder="Поиск" value={search} onChange={e=>find(e.target.value)}/></label>
        </div>
      </div>
      {!data ? <LoadState {...report}/> : <>
        <Coverage report={data}/>
        <div className="daily-row daily-labels"><span>Приложение</span><span>Доля</span>
          {order('appsMs','За день')}{order('lifetimeMs','За всё время')}<span/></div>
        {rows.map(r=>{
          const share = data.appsMs && r.appsMs!=null ? r.appsMs*100/data.appsMs : null
          return <button key={r.id} aria-label={r.label} className={'daily-row'+(selected===r.id?' highlight':'')}
            onMouseEnter={()=>highlight(r.id)} onMouseLeave={()=>highlight(undefined)} onFocus={()=>highlight(r.id)} onBlur={()=>highlight(undefined)} onClick={()=>onOpen(r.id)}>
            <span className="app-name"><AppIcon sourceId={r.sourceId} label={r.label}/>{r.label}</span>
            <span className="share"><span><em style={{width:(share || 0)+'%',background:color(r.id)}}/></span>
              {share==null?'—':share.toFixed(1).replace('.',',')+'%'}</span>
            <b>{exact(r.appsMs)}{r.coverage==='partial' && <small>Неполно</small>}</b>
            <span>{duration(r.lifetimeMs)}{r.lifetimeCoverage==='partial' && <small>Неполно</small>}</span>
            <Icon name="right"/>
          </button>
        })}
        {!rows.length && <p className="empty">{search?'Приложения не найдены':'Нет активности приложений'}</p>}
      </>}
    </section>
  </>
}
