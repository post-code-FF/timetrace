import { type ReactNode } from 'react'
import { duration, timestamp } from '../format'
import type { AppRow, Comparison, Summary } from '../workspace'

export function LoadState({ error, retry }: { error?: string; retry: () => void }) {
  return error ? <div role="alert" className="panel toolbar">{error} <button onClick={retry}>Повторить</button></div>
    : <div className="loading" role="status"><progress /> Загружаем данные…</div>
}

export function Metric({ title, ms, children }: { title: string; ms: number | null; children?: ReactNode }) {
  return <div className="metric panel">
    <span>{title}</span><strong>{duration(ms)}</strong><small>{children}</small>
  </div>
}

export function Change({ previous }: { previous: Comparison | null }) {
  if (!previous) return null
  const { deltaMs, label, percent } = previous
  if (label || deltaMs == null) return <span>{label || 'Нет данных'}</span>
  const sign = deltaMs > 0 ? '+' : deltaMs < 0 ? '−' : ''
  return <span title={'Предыдущий период · ' + duration(previous.appsMs)}>
    {sign}{duration(Math.abs(deltaMs))}{percent != null && ' (' + sign + Math.abs(percent).toLocaleString('ru', { maximumFractionDigits: 1 }) + ' %)'}
  </span>
}

export function Coverage({ report }: { report: Summary | AppRow }) {
  const start = 'coverageStartMs' in report && report.coverageStartMs
  if (report.coverage === 'full' && !start) return null
  return <div role="status" className="notice">
    {report.coverage === 'none' ? 'Нет данных о запусках за этот период. ' :
      report.coverage === 'partial' ? 'Неполные данные о запусках. Учтено только подтверждённое время. ' : ''}
    {start && <>Начало сбора · {timestamp(start)}</>}
  </div>
}

export function Devices({ row }: { row: AppRow }) {
  return <div className="device-list">
    <div className="device-line muted"><span>Устройство · ОС</span><span>За период</span><span>За всё время</span></div>
    {Object.entries(row.devices).map(([id, device]) =>
      <div key={id} className="device-line">
        <span>{device.name} · {device.os}</span>
        <b>{duration(row.appsMs == null ? null : device.appsMs)}</b>
        <span>{duration(row.lifetimeMs == null ? null : device.lifetimeMs)}</span>
      </div>)}
  </div>
}
