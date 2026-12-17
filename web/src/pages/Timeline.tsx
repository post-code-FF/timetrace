import { useState } from 'react'
import { Calendar, Popup } from '../components/Filters'
import { AppIcon } from '../components/AppIcon'
import { LoadState } from '../components/Metrics'
import { dateKey, daysAfter, duration, localDay, period, rangeLabel, type Period } from '../format'
import { type Query, type Library, useRequest, useWorkspace } from '../workspace'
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

export function Timeline({ query, range, onRange, onDay, onOpen }: {query: Query; range?:Period; onRange:(range?:Period)=>void; onDay:(day:Date)=>void; onOpen:(id:string)=>void}) {
  const {bridge, revision, catalog, updateQuery} = useWorkspace()
  const {startMs,endMs,tz,devices} = query
  const tracks = useRequest<{intervals:Interval[]}>(bridge,'timeline',{startMs,endMs,tz,devices},revision)
  const report = useRequest<Library>(bridge,'summary',{...query,...range,view:'list'},revision)
  const [selected,highlight] = useState<string>()
  const [search,find] = useState('')
  const [sort,setSort] = useState<'appsMs'|'lifetimeMs'|'category'>('appsMs')
  const [desc,setDesc] = useState(true)
  const today = period('today').startMs===startMs
  const day = new Date(startMs)
  const data = report.data
  const [category, filter] = useState('')
  const categories = new Map(catalog.categories.map(c=>[c.id,c]))
  const categoryName = (id:string) => categories.get(id)?.name || 'Без категории'
  const rows = (data?.apps || []).filter(r=>r.appsMs && (!category || category===r.category)
    && r.label.toLowerCase().includes(search.trim().toLowerCase()))
  rows.sort((a,b)=>{
    const delta = sort==='category' ? categoryName(a.category).localeCompare(categoryName(b.category),'ru') :
      (a[sort] ?? 0)-(b[sort] ?? 0)
    return delta*(desc?-1:1) || (b.appsMs ?? 0)-(a.appsMs ?? 0)
  })
  const palette = new Map(catalog.apps.map((app,i)=>[app.id,colors[i%colors.length]]))
  const color = (id:string)=>palette.get(id) || colors[0]
  function order(key:typeof sort,title:string) {
    return <button onClick={()=>{setDesc(key!==sort ? key!=='category' : !desc);setSort(key)}}>{title}{sort===key && (desc?' ↓':' ↑')}</button>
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
    </section>
    <section className="panel daily-list">
      {data && <div className="day-totals">
        <span><Icon name="monitor"/>За устройствами <b>{duration(data.presenceMs)}</b></span>
        <span><Icon name="grid"/>В приложениях <b>{duration(data.appsMs)}</b></span>
      </div>}
      <div className="panel-head"><h2>Приложения</h2>
        <div className="toolbar">
          <div className="period">
            <Popup label="Период" title={range?rangeLabel(range):'За день'}>{close=><>
              <button className="use-day" onClick={()=>{onRange();close()}}>День на таймлайне</button>
              <Calendar query={range || query} apply={next=>{onRange(next);close()}}/>
            </>}</Popup>
          </div>
          <select aria-label="Категория" value={category} onChange={e=>filter(e.target.value)}>
            <option value="">Все категории</option>
            {catalog.categories.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          <label className="quick-search"><Icon name="search"/><input type="search" aria-label="Поиск программ" placeholder="Поиск" value={search} onChange={e=>find(e.target.value)}/></label>
        </div>
      </div>
      {!data ? <LoadState {...report}/> : <>
        <div className="daily-row daily-labels"><span>Приложение</span>{order('category','Категория')}<span>Доля</span>
          {order('appsMs',range?'За период':'За день')}{order('lifetimeMs','За всё время')}<span/></div>
        {rows.map(r=>{
          const share = data.appsMs && r.appsMs!=null ? r.appsMs*100/data.appsMs : null
          return <button key={r.id} aria-label={r.label} className={'daily-row'+(selected===r.id?' highlight':'')}
            onMouseEnter={()=>highlight(r.id)} onMouseLeave={()=>highlight(undefined)} onFocus={()=>highlight(r.id)} onBlur={()=>highlight(undefined)} onClick={()=>onOpen(r.id)}>
            <span className="app-name"><AppIcon sourceId={r.sourceId} label={r.label}/>{r.label}</span>
            <span className="category-name"><i style={{background:categories.get(r.category)?.color}}/>{categoryName(r.category)}</span>
            <span className="share"><span><em style={{width:(share || 0)+'%',background:color(r.id)}}/></span>
              {share==null?'—':share.toFixed(1).replace('.',',')+'%'}</span>
            <b>{exact(r.appsMs)}</b>
            <span>{duration(r.lifetimeMs)}</span>
            <Icon name="right"/>
          </button>
        })}
        {!rows.length && <p className="empty">{search?'Приложения не найдены':'Нет активности приложений'}</p>}
      </>}
    </section>
  </>
}
