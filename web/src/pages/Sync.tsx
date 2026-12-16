import { useEffect, useState } from 'react'
import { ConflictDialog, type Conflict } from '../components/ConflictDialog'
import { LoadState } from '../components/Metrics'
import { useAction, useRequest, useWorkspace } from '../workspace'

type Invitation = {code:string; addresses?:string[]}
type Link = { pairing?: boolean; host: boolean; linked: boolean; message: string; archives: string[] }
type Preview = { id: string; devices: string[]; records: number }

export function Sync() {
  const { bridge, revision, catalog, status } = useWorkspace()
  const { data: link, ...load } = useRequest<Link>(bridge, 'sync', {}, revision)
  const conflicts = useRequest<Conflict[]>(bridge, 'conflicts', {}, revision)
  const { run, busy, error } = useAction()
  const [invitation, invite] = useState<Invitation>()
  const [preview, show] = useState<Preview>()
  const [confirm, ask] = useState(false)
  const [transferred, done] = useState(false)
  useEffect(() => {
    if (!invitation) return
    const timer = setTimeout(() => invite(undefined), 300000)
    return () => clearTimeout(timer)
  }, [invitation])
  if (!link) return <LoadState {...load}/>
  const connected = link.linked || link.host
  return <>
    <h1>Синхронизация</h1>
    <section className="panel stack controls">
      <h2>{link.host ? 'Центр синхронизации' : link.linked ? 'Компьютер подключён к центру' : 'Подключение устройств'}</h2>
      <p className="muted" role="status">{link.message || 'Для обмена историей устройства должны быть в одной локальной сети.'}</p>
      {link.host && <div className="toolbar">
        <button className="primary" disabled={busy} onClick={() =>
          run<Invitation>('sync', {action:'invite'}, invite, false)}>Получить код</button>
        {invitation && <div><output className="pin">{invitation.code.match(/.{1,6}/g)?.join(' ')}</output>
          {!!invitation.addresses?.length && <p>IPv4 · {invitation.addresses.join(', ')}</p>}
          <p>Одноразовый код действует 5 минут.</p></div>}
      </div>}
      {!connected && <>
        <p>Подключённые к центру устройства увидят экранное время и названия приложений.</p>
        {!status.mobile && <form className="toolbar" onSubmit={e => {
          e.preventDefault()
          const fields = new FormData(e.currentTarget)
          void run('sync', {action:'pair', code:fields.get('code'), address:String(fields.get('address')).trim()})
        }}>
          <label>Код подключения<input required name="code" inputMode="numeric" placeholder="24 цифры" maxLength={64}/></label>
          <label>IPv4-адрес центра<input name="address" placeholder="Автоматически" maxLength={15}/></label>
          <button className="primary" disabled={busy || link.pairing}>Подключиться</button>
        </form>}
        <div><button disabled={busy || link.pairing} onClick={() => run('sync',{action:'host'})}>Запустить центр</button></div>
      </>}
      {connected && <div className="toolbar">
        {confirm ? <>
          <span>История останется на устройстве.</span>
          <button disabled={busy} onClick={() => run('sync',{action:'disconnect'}, () => {
            ask(false); invite(undefined); show(undefined)
          })}>Подтвердить отключение</button>
          <button disabled={busy} onClick={() => ask(false)}>Отмена</button>
        </> : <button onClick={() => ask(true)}>{link.host ? 'Остановить центр' : 'Отключиться'}</button>}
      </div>}
      {error && <div role="alert">{error}</div>}
    </section>
    {conflicts.error && <LoadState {...conflicts}/>}
    {conflicts.data?.map(item => <ConflictDialog key={item.id} conflict={item}/>)}
    <section className="panel stack">
      <h2>Устройства в истории</h2>
      {catalog.devices.map(d => <div key={d.id} className="panel-head"><b>{d.name}</b><span className="muted">{d.os}</span></div>)}
      {!catalog.devices.length && <span className="muted">Нет подключённых компьютеров</span>}
    </section>
    {connected && !!link.archives?.length && <section className="panel stack">
      <h2>Архивы прежних центров</h2>
      <p>В текущий центр можно перенести интервалы активности и активных окон. Запуски игр и правки в перенос пока не входят.</p>
      {!preview ? link.archives.map(from => <div className="panel-head" key={from}>
        <span>Центр · {from.slice(0,12)}</span>
        <button disabled={busy} onClick={() => {
          done(false)
          void run<Preview>('sync', {action:'previewTransfer', from}, show, false)
        }}>Просмотреть архив</button>
      </div>) : <>
        <strong>Записей в архиве · {preview.records}</strong>
        {preview.devices.map(id => <span key={id}>{catalog.devices.find(d => d.id === id)?.name || id}</span>)}
        <div className="toolbar">
          <button className="primary" disabled={busy || !preview.records} onClick={() =>
            run('sync',{action:'transfer', id:preview.id}, () => { show(undefined); done(true) })}>Подтвердить перенос</button>
          <button disabled={busy} onClick={() => show(undefined)}>Отмена</button>
        </div>
      </>}
      {transferred && <span role="status">Архив добавлен в очередь обмена</span>}
    </section>}
  </>
}
