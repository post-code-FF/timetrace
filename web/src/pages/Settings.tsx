import { invoke, isTauri } from '@tauri-apps/api/core'
import { useState } from 'react'
import { type Settings, useAction, useWorkspace } from '../workspace'

const palette = ['#9979ff', '#5789ff', '#22b8a5', '#f7a350', '#e06295', '#ea5d52']

function Threshold({ field, label, min, max }: {
  field: 'idleMinutes' | 'gapMinutes'; label: string; min: number; max: number
}) {
  const { settings, saveSettings } = useWorkspace()
  const value = settings[field] ?? 5
  return <form className="toolbar" onSubmit={event => {
    event.preventDefault()
    void saveSettings({ [field]: Number(new FormData(event.currentTarget).get('minutes')) })
  }}>
    <label>{label}<input key={value} type="number" name="minutes" min={min} max={max} required defaultValue={value}/></label>
    <button>Применить</button>
  </form>
}

export function Preferences() {
  const { settings, saveSettings, status } = useWorkspace()
  const { busy, error, run } = useAction()
  const [started, setStarted] = useState(false)
  return <>
    <h1>Настройки</h1>
    <section className="panel stack controls">
      <h2>Оформление</h2>
      <label>Тема<select aria-label="Тема" value={settings.theme}
        onChange={e => saveSettings({ theme: e.target.value as Settings['theme'] })}>
        <option value="system">Системная</option><option value="light">Светлая</option><option value="dark">Тёмная</option>
      </select></label>
      <div className="toolbar">
        {palette.map(color => <button key={color} className="swatch" aria-pressed={settings.accent === color}
          aria-label={'Цвет ' + color} style={{ backgroundColor: color }} onClick={() => saveSettings({ accent: color })}/>)}
      </div>
      <form className="toolbar" onSubmit={e => {
        e.preventDefault()
        const accent = String(new FormData(e.currentTarget).get('accent'))
        if (/^#[0-9a-f]{6}$/i.test(accent)) void saveSettings({ accent })
      }}>
        <label>Цвет акцента<input key={settings.accent} name="accent" required pattern="#[a-fA-F0-9]{6}"
          title="HEX в формате #9979ff" defaultValue={settings.accent} /></label>
        <button className="primary">Применить цвет</button>
      </form>
    </section>
    <section className="panel stack controls">
      <h2>Статистика</h2>
      <label>Время в играх<select aria-label="Время в играх" value={settings.gameMode}
        onChange={e => saveSettings({ gameMode: e.target.value as Settings['gameMode'] })}>
        <option value="screen">На экране</option><option value="runtime">Общее время запуска</option>
      </select></label>
      <p className="muted">Только для раздела «Статистика». На таймлайне всегда показано экранное время, в «Играх» — время запуска.</p>
      <Threshold field="gapMinutes" label="Перерыв между сессиями, мин" min={0} max={525600}/>
      <small>Порог сессий синхронизируется между устройствами.</small>
      <div className="toolbar"><button disabled={busy || status.progress != null} onClick={() =>
        run('rebuild', { tz: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC' }, () => setStarted(true))
      }>Пересчитать сводки</button>
        {started && <span role="status">Запрос на пересчёт принят</span>}
        {error && <span role="alert">{error}</span>}
      </div>
    </section>
    {!status.mobile && <section className="panel stack controls">
      <h2>Этот компьютер</h2>
      <span>{status.recording ? 'Запись активности включена' : 'Запись остановлена'}</span>
      {status.unavailable && <div className="notice">Определение активного окна недоступно</div>}
      {status.notice && <div className="notice">{status.notice}</div>}
      {settings.autostart != null && <label className="check"><input type="checkbox" checked={settings.autostart}
        onChange={e => saveSettings({ autostart: e.target.checked })}/>Запускать при входе в систему</label>}
      <Threshold field="idleMinutes" label="Порог простоя, мин" min={1} max={1440}/>
      {isTauri() && <div><button onClick={() => invoke('quit')}>Выйти из TimeTrace</button></div>}
    </section>}
  </>
}
