import { useState } from 'react'
import { dateKey, dateLabel, daysAfter, duration, localDay } from '../format'
import { type Bucket, type Query, useWorkspace } from '../workspace'

type Scale = 'day' | 'week' | 'month'
const scales: Record<Scale, string> = { day: 'По дням', week: 'По неделям', month: 'По месяцам' }
const labels = { day: 'Активность по дням', week: 'Активность по неделям', month: 'Активность по месяцам' }
const weekday = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']

// Iterate calendar dates locally. Days across a clock change need not last 24 hours.
function calendar(query: Query, first: string) {
  const start = query.preset === 'all' ? localDay(first) : new Date(query.startMs)
  const end = Math.min(query.endMs, Date.now())
  const days: string[] = []
  for (let d = start; +d < end; d = daysAfter(d, 1)) days.push(dateKey(d))
  return days
}

function aggregate(days: string[], buckets: Bucket[], scale: Scale) {
  const byDay = new Map(buckets.map(b => [b.day, b]))
  const groups = new Map<string, Bucket>()
  for (const day of days) {
    const d = localDay(day)
    const key = scale === 'month' ? day.slice(0, 7) + '-01'
      : scale === 'week' ? dateKey(daysAfter(d, -((d.getDay() + 6) % 7))) : day
    const bucket = groups.get(key) || { day: key, categories: {}, appsMs: 0 } as Bucket
    for (const [id, ms] of Object.entries(byDay.get(day)?.categories || {})) {
      bucket.categories[id] = (bucket.categories[id] || 0) + ms
      bucket.appsMs += ms
    }
    groups.set(key, bucket)
  }
  return Array.from(groups.values())
}

function shortLabel(day: string, scale: Scale, dense: boolean) {
  if (scale === 'month') return localDay(day).toLocaleDateString('ru', { month: 'short', year: '2-digit' })
  return dense || scale === 'week' ? dateLabel(day, false) : String(localDay(day).getDate())
}

export function Activity({ query, buckets, averageMs }: {
  query: Query; buckets: Bucket[]; averageMs: number | null
}) {
  const { catalog } = useWorkspace()
  const [picked, setPicked] = useState<Scale>()
  const [hover, setHover] = useState<string>()
  const days = calendar(query, buckets[0]?.day)
  const scale = picked || (days.length > 180 ? 'month' : days.length > 31 ? 'week' : 'day')
  const rows = aggregate(days, buckets, scale)
  const categories = new Map(catalog.categories.map(c => [c.id, c]))
  const selected = rows.find(row => row.day === hover)
  const peak = rows.reduce((max, row) => Math.max(max, row.appsMs), 0)
  const unit = peak > 3 * 3600000 ? 3600000 : 60000
  const step = Math.max(1, Math.ceil(peak / (unit * 3))) * unit
  const max = step * 3
  const interval = Math.max(1, Math.ceil(rows.length / 14))
  const description = (row: Bucket) => {
    const title = scale === 'week' ? 'Неделя с ' + dateLabel(row.day) :
      scale === 'month' ? localDay(row.day).toLocaleDateString('ru', { month: 'long', year: 'numeric' }) :
        dateLabel(row.day)
    return title + ' · ' + duration(row.appsMs)
  }
  return <section className="panel activity" aria-label={labels[scale]}>
    <div className="panel-head">
      <h2>{labels[scale]}</h2>
      <select aria-label="Группировка" value={scale} onChange={e => setPicked(e.target.value as Scale)}>
        {(Object.keys(scales) as Scale[]).map(k => <option value={k} key={k}>{scales[k]}</option>)}
      </select>
    </div>
    {!peak ? <p className="empty">{averageMs == null ? 'Нет данных' : 'Нет активности за период'}</p> :
      <div className="plot">
        {[0, 1, 2, 3].map(n => <div key={n} className="grid-line" style={{ bottom: n * 100 / 3 + '%' }}>
          <small>{duration(n * step)}</small>
        </div>)}
        <div className="bar-scroll">
          <div className="bars" style={{ minWidth: rows.length * (scale === 'day' ? 19 : 54) }}>
            {rows.map((row, i) => <button key={row.day} aria-label={description(row)}
              onMouseEnter={() => setHover(row.day)} onMouseLeave={() => setHover(undefined)}
              onFocus={() => setHover(row.day)} onBlur={() => setHover(undefined)} onClick={() => setHover(row.day)}>
              {Object.entries(row.categories).map(([id, ms]) => <span key={id}
                style={{ backgroundColor: categories.get(id)?.color || 'var(--accent)', height: ms / max * 100 + '%' }} />)}
              {i % interval === 0 && <small>{shortLabel(row.day, scale, rows.length > 14)}</small>}
            </button>)}
          </div>
        </div>
        {selected && <div role="tooltip" className="chart-tip">
          <b>{description(selected)}</b>
          {Object.entries(selected.categories).map(([id, ms]) => <div key={id}>
            <i style={{ backgroundColor: categories.get(id)?.color }} />{categories.get(id)?.name || id} · {duration(ms)}
          </div>)}
        </div>}
      </div>}
    {averageMs != null && <small>В среднем {duration(averageMs)} в день</small>}
  </section>
}

function Cells({ values, labels, className }: { values: number[]; labels: string[]; className: string }) {
  const [current, select] = useState<number>()
  const max = values.reduce((a, b) => Math.max(a, b), 1)
  const describe = (i: number) => labels[i] + ' · ' + duration(values[i])
  return <>
    <div className={className}>
      {values.map((v, i) => <button key={i} aria-label={describe(i)}
        onFocus={() => select(i)} onBlur={() => select(undefined)}
        onMouseEnter={() => select(i)} onMouseLeave={() => select(undefined)} onClick={() => select(i)}>
        <span style={{ opacity: v ? 0.22 + 0.78 * v / max : 0 }} />
        {className !== 'heat' && <small>{labels[i]}</small>}
      </button>)}
    </div>
    <small aria-live="polite">{current != null && current < values.length ? describe(current) : 'Чем ярче цвет, тем больше времени'}</small>
  </>
}

export function Patterns({ query, heatmap, hours, weekdays }: {
  query: Query; heatmap: Record<string, number>; hours: number[]; weekdays: number[]
}) {
  const days = calendar(query, Object.keys(heatmap).sort()[0])
  const offset = days.length ? (localDay(days[0]).getDay() + 6) % 7 : 0
  return <div className="patterns">
    <section className="panel stack" aria-label="Тепловая карта">
      <h2>Тепловая карта</h2>
      <div className="heat-wrap">
        <div className="week-labels">{weekday.map(d => <small key={d}>{d}</small>)}</div>
        <div className="heat-scroll" style={{ '--offset': offset + 1 } as React.CSSProperties}>
          <Cells className="heat" labels={days.map(day => dateLabel(day))} values={days.map(day => heatmap[day] || 0)} />
        </div>
      </div>
    </section>
    <section className="panel stack">
      <h2>Часы суток</h2>
      <Cells className="hours" labels={hours.map((_, i) => String(i).padStart(2, '0'))} values={hours} />
      <h2>Дни недели</h2>
      <Cells className="weekdays" labels={weekday} values={weekdays} />
    </section>
  </div>
}
