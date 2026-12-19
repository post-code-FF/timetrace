import { useState } from 'react'
import { AppIcon } from '../components/AppIcon'
import { LoadState } from '../components/Metrics'
import { duration } from '../format'
import { type Application, type Category, useAction, useRequest, useWorkspace } from '../workspace'

type Fields = Pick<Application, 'label' | 'category' | 'tags'>
type Source = Fields & { id: string; device?: string }
type Close = { close: () => void }

function newId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, '0')).join('')
}

function FieldsForm({ initial, prefix = '', categoryChanged }: {
  initial: Fields; prefix?: string; categoryChanged?: (id: string) => void
}) {
  const { catalog } = useWorkspace()
  return <div className="fields">
    <label>Название приложения<input required maxLength={256} name={prefix+'label'} defaultValue={initial.label}/></label>
    <label>Категория<select name={prefix+'category'} defaultValue={initial.category} onChange={e => categoryChanged?.(e.target.value)}>
      {catalog.categories.map(c => <option value={c.id} key={c.id}>{c.name}</option>)}
    </select></label>
    <label>Теги через запятую<input name={prefix+'tags'} defaultValue={initial.tags.join(', ')}/></label>
  </div>
}

function readFields(data: FormData, prefix = ''): Fields {
  const read = (key: string) => String(data.get(prefix+key)).trim()
  return { label: read('label'), category: read('category'),
    tags: [...new Set(read('tags').split(',').map(t => t.trim()).filter(Boolean))].sort() }
}

function Actions({ label, close, busy, error, disabled }: Close & {
  label: string; busy: boolean; error: string; disabled?: boolean
}) {
  return <>
    {error && <span role="alert">{error}</span>}
    <div className="toolbar">
      <button className="primary" disabled={busy || disabled}>{label}</button>
      <button type="button" disabled={busy} onClick={close}>Отмена</button>
    </div>
  </>
}

function Split({ app, close }: Close & { app: Application }) {
  const { bridge, catalog } = useWorkspace()
  const action = useAction()
  const [mode, change] = useState('restore')
  const [excluded, exclude] = useState<string[]>([])
  const { data, ...load } = useRequest<{ sources: Source[]; group: Application }>(bridge, 'catalog', { previewSplit: app.id })
  if (!data) return <LoadState {...load}/>
  const sources = data.sources.filter(s => !excluded.includes(s.id)).map(s => s.id)
  return <form className="panel stack controls" onSubmit={e => {
    e.preventDefault()
    const form = new FormData(e.currentTarget)
    const custom = mode === 'custom' ? Object.fromEntries(sources.map(id => [id, readFields(form, id)])) : undefined
    void action.run('edit', {entity: app.id, field: 'split', value: {mode, sources, custom}}, close)
  }}>
    <h2>Разделение · {app.label}</h2>
    <label>Назначения после разделения<select aria-label="Назначения после разделения" value={mode} onChange={e => change(e.target.value)}>
      <option value="restore">Восстановить прежние</option><option value="inherit">Применить текущие ко всем выбранным</option>
      <option value="custom">Настроить отдельно</option>
    </select></label>
    {mode === 'inherit' && <p>Настройки группы · {[data.group.label, catalog.categories.find(c => c.id === data.group.category)?.name, ...data.group.tags].join(' · ')}</p>}
    {data.sources.map(s => <div key={s.id} className="stack">
      <label className="check"><input type="checkbox" aria-label={'Отделить '+s.label} checked={sources.includes(s.id)}
        onChange={e => exclude(e.target.checked ? excluded.filter(id => id !== s.id) : [...excluded, s.id])}/>
        {[s.label, catalog.devices.find(d => d.id === s.device)?.name, catalog.categories.find(c => c.id === s.category)?.name,
          ...s.tags].filter(Boolean).join(' · ')}
      </label>
      {mode === 'custom' && sources.includes(s.id) && <FieldsForm prefix={s.id} initial={s}/>}
    </div>)}
    <Actions {...action} disabled={!sources.length} label="Подтвердить разделение" close={close}/>
  </form>
}

function Merge({ app, close }: Close & { app: Application }) {
  const { catalog, bridge } = useWorkspace()
  const action = useAction()
  const [other, select] = useState('')
  const [category, choose] = useState(app.category)
  const peer = catalog.apps.find(a => a.id === other)
  const sources = [app.id, other]
  return <form className="panel stack controls" onSubmit={e => {
    e.preventDefault()
    void action.run('edit', {entity:newId(), field:'merge', value:{sources, ...readFields(new FormData(e.currentTarget))}}, close)
  }}>
    <h2>Объединение · {app.label} · {catalog.devices.find(d => d.id === app.device)?.name}</h2>
    <label>Второй источник<select required value={other} onChange={e => { select(e.target.value); choose(app.category) }}>
      <option value="">Выберите приложение</option>
      {catalog.apps.filter(a => a.id !== app.id && a.id === a.sourceId).map(a =>
        <option value={a.id} key={a.id}>{a.label} · {catalog.devices.find(d => d.id === a.device)?.name}</option>)}
    </select></label>
    {peer && <>
      <FieldsForm key={other} initial={{...app, tags:[...new Set([...app.tags, ...peer.tags])]}} categoryChanged={choose}/>
      <MergePreview sources={sources} category={category} close={close} action={action} bridge={bridge}/>
    </>}
    {!peer && <button type="button" onClick={close}>Отмена</button>}
  </form>
}

function MergePreview({ sources, category, action, bridge, close }: Close & {
  sources: string[]; category: string; action: ReturnType<typeof useAction>; bridge: ReturnType<typeof useWorkspace>['bridge']
}) {
  const { data, ...load } = useRequest<{ lifetimeMs:number|null; partial:boolean }>(bridge,'catalog',{previewMerge:{sources,category}})
  return <>
    {data ? <p>После объединения за всё время · {duration(data.lifetimeMs)} {data.partial && '· Неполные данные'}</p> : <LoadState {...load}/>}
    <Actions {...action} disabled={!data} label="Подтвердить объединение" close={close}/>
  </>
}

export function Editor({ app, close }: Close & { app: Application }) {
  const action = useAction()
  const [mode, change] = useState<'merge'|'split'>()
  if (mode === 'split') return <Split app={app} close={close}/>
  if (mode === 'merge') return <Merge app={app} close={close}/>
  return <form className="panel stack controls" onSubmit={e => {
    e.preventDefault()
    const fields = readFields(new FormData(e.currentTarget))
    const changes = (Object.keys(fields) as (keyof Fields)[])
      .filter(field => JSON.stringify(fields[field]) !== JSON.stringify(app[field]))
      .map(field => ({ entity:app.id, field, value:fields[field] }))
    if (changes.length) void action.run('edit', changes.length === 1 ? changes[0] : {changes}, close)
    else close()
  }}>
    <div className="panel-head"><h2>{app.label}</h2>
      {app.sources && app.sources.length > 1 ?
        <button type="button" onClick={() => change('split')}>Разделить</button> :
        <button type="button" onClick={() => change('merge')}>Объединить</button>}
    </div>
    <FieldsForm initial={app}/>
    <Actions {...action} label="Сохранить" close={close}/>
  </form>
}

const symbols: Record<string,string> = {
  gamepad:'🎮', globe:'🌐', code:'〈/〉', file:'📄', message:'💬', play:'▶', brush:'🎨', wrench:'🔧',
  settings:'⚙', book:'📚', layers:'▤', box:'□', star:'★', music:'♫', work:'💼',
}

function CategoryEditor({ item, close }: Close & { item?: Category }) {
  const action = useAction()
  const [deleting, remove] = useState(false)
  return <form className="panel controls stack" onSubmit={e => {
    e.preventDefault()
    const data = new FormData(e.currentTarget)
    const value = deleting ? null : { name:String(data.get('name')).trim(), color:data.get('color'), icon:data.get('icon') }
    void action.run('edit', {entity:item?.id || newId(), field:'definition', value}, close)
  }}>
    <h2>{item ? item.name : 'Новая категория'}</h2>
    {deleting ? <p>Все приложения из этой категории перейдут в «Без категории».</p> : <>
      <div className="fields">
        <label>Название категории<input required name="name" maxLength={80} defaultValue={item?.name}/></label>
        <label>Цвет<input type="color" name="color" defaultValue={item?.color || '#9979ff'}/></label>
        <label>Значок<select name="icon" defaultValue={item?.icon || 'star'}>
          {Object.entries(symbols).map(([id, symbol]) => <option key={id} value={id}>{symbol}</option>)}
        </select></label>
      </div>
      {item?.system === false && <div><button type="button" onClick={() => remove(true)}>Удалить категорию</button></div>}
    </>}
    <Actions {...action} label={deleting ? 'Подтвердить удаление' : 'Сохранить'} close={close}/>
  </form>
}

export function CatalogPage() {
  const { catalog } = useWorkspace()
  const [app, edit] = useState<string>()
  const [category, select] = useState<string>()
  const [search, find] = useState('')
  const [device, filter] = useState('')
  const [checked, check] = useState<string[]>([])
  const [bulk, choose] = useState('')
  const [notice, notify] = useState('')
  const action = useAction()
  const devices = (a: Application) => a.devices ?? (a.device ? [a.device] : [])
  const toggle = (id: string) => {
    notify('')
    check(checked.includes(id) ? checked.filter(i => i !== id) : [...checked, id])
  }
  const selected = catalog.apps.find(a => a.id === app)
  const matches = catalog.apps.filter(a => (!device || devices(a).includes(device)) && a.label.toLowerCase().includes(search.trim().toLowerCase()))
  return <>
    <header className="page-head"><h1>Категории</h1>
      <button className="primary" onClick={() => select('')}>Добавить категорию</button>
    </header>
    {category != null && <CategoryEditor key={category} item={catalog.categories.find(c => c.id === category)} close={() => select(undefined)}/>}
    <div className="panel toolbar">{catalog.categories.map(c =>
      <button key={c.id} onClick={() => select(c.id)} aria-pressed={category === c.id}>
        <i style={{ backgroundColor:c.color }}/>{symbols[c.icon]} {c.name}
      </button>)}</div>
    {selected && <Editor key={selected.id} app={selected} close={() => edit(undefined)}/>}
    <section className="panel stack">
      <div className="panel-head"><h2>Приложения</h2>
        <select aria-label="Устройство в каталоге" value={device} onChange={e => filter(e.target.value)}>
          <option value="">Все устройства</option>
          {catalog.devices.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
        </select>
        <input type="search" aria-label="Поиск программ" placeholder="Поиск" value={search} onChange={e => find(e.target.value)}/>
      </div>
      <div className="toolbar">
        <button disabled={!matches.length || action.busy} onClick={() => {
          notify('')
          check([...new Set([...checked, ...matches.map(a => a.id)])])
        }}>Выбрать все</button>
        {!!checked.length && <>
          <button onClick={() => check([])}>Снять выбор ({checked.length})</button>
          <select aria-label="Общая категория" value={bulk} onChange={e => choose(e.target.value)}>
            <option value="">Выберите категорию</option>
            {catalog.categories.map(c => <option value={c.id} key={c.id}>{c.name}</option>)}
          </select>
          <button className="primary" disabled={action.busy || !bulk} onClick={() =>
            action.run('edit', {apps:checked, category:bulk}, () => {
              notify('Категория назначена · ' + checked.length)
              check([])
              choose('')
              edit(undefined)
            })}>Применить к выбранным</button>
        </>}
        {notice && <span role="status">{notice}</span>}
        {action.error && <span role="alert">{action.error}</span>}
      </div>
      <small>Выбор сохраняется при поиске и смене устройства. Назначения синхронизируются через общий центр.</small>
      <div>{matches.map(a => <div className="catalog-choice" key={a.id}>
        <input type="checkbox" aria-label={'Выбрать ' + a.label} checked={checked.includes(a.id)}
          onChange={() => toggle(a.id)}/>
        <button className="catalog-row" aria-label={a.label} aria-pressed={a.id === app} onClick={() => edit(a.id)}>
        <AppIcon sourceId={a.sourceId} label={a.label}/>
        <span>{a.label}<small>{[...devices(a).map(id => catalog.devices.find(d => d.id === id)?.name), ...a.tags].filter(Boolean).join(' · ')}</small></span>
        <span>{a.review && 'Проверьте · '}{catalog.categories.find(c => c.id === a.category)?.name}</span>
      </button></div>)}
      {!matches.length && <p className="muted">Нет приложений</p>}</div>
    </section>
  </>
}
