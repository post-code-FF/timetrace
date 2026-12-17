import logo from '../../../src/timetrace/assets/icon.png'
import { useWorkspace } from '../workspace'

const paths = {
  pulse:'M2 12h5l3-9 4 18 3-9h5',
  timeline:'M3 5h12v4H3z M9 15h12v4H9z M6 2v3m0 4v13',
  stats:'M4 20v-6m7 6V4m7 16V9',
  grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  sync:'M3 10a9 9 0 0 1 16-4l2 3m0-6v6h-6m6 5a9 9 0 0 1-16 4l-2-3m0 6v-6h6',
  settings:'M3 6h4m4 0h10M3 18h10m4 0h4M7 3h4v6H7zM13 15h4v6h-4z',
  calendar:'M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2M3 10h18M8 3v4m8-4v4',
  monitor:'M4 3h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V5q0-2 2-2M12 17v4m-5 0h10',
  laptop:'M4 16V5h16v11M2 17h20l-1 2H3z',
  all:'M13 16H2V4h16v4M8 16v4m-4 0h8M16 11h6v10h-6z',
  left:'M15 6l-6 6 6 6', right:'M9 6l6 6-6 6',
  search:'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0M15 15l6 6',
  game:'M8 6h8c4 0 4 1 6 11 0 3-3 3-5 1l-2-3H9l-2 3c-2 2-5 2-5-1C4 7 4 6 8 6M6 11h4m-2-2v4m7-1h.1m2-2h.1',
}
export function Icon({name}:{name:keyof typeof paths}) {
  return <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name]}/></svg>
}
export const sections = {timeline:'Таймлайн',game:'Игры',stats:'Статистика',grid:'Категории',sync:'Синхронизация',settings:'Настройки'}
export type Page = keyof typeof sections
export function Navigation({page,go,devices,choose}:{
  page:Page;go:(p:Page)=>void;devices:string[];choose:(d:string[])=>void
}) {
  const {catalog,status} = useWorkspace()
  return <aside>
    <div className="brand"><img src={logo} width="36" height="36" alt="TimeTrace"/><span aria-hidden="true">TimeTrace</span></div>
    <nav>{(Object.keys(sections) as Page[]).map(key=><button key={key} aria-label={sections[key]} aria-current={key===page?'page':undefined}
      onClick={()=>go(key)}><Icon name={key}/>{sections[key]}</button>)}</nav>
    <div className="sidebar-devices">
      <h3>Устройства</h3>
      <button onClick={()=>choose([])} aria-pressed={!devices.length}><Icon name="all"/>Все устройства</button>
      {catalog.devices.map(d=><button key={d.id} aria-pressed={devices.includes(d.id)} onClick={()=>choose([d.id])}>
        <Icon name={d.os==='macOS'?'laptop':'monitor'}/>{d.name}</button>)}
    </div>
    <div className="record">{status.mobile?'Центр синхронизации':status.recording?<><i className="active"/>Идёт запись</>:'Запись остановлена'}</div>
  </aside>
}
