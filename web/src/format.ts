export const presets = {
  today: 'Сегодня', yesterday: 'Вчера', last7: 'Последние 7 дней',
  last14: 'Последние 14 дней', last30: 'Последние 30 дней', last90: 'Последние 90 дней',
  last6Months: 'Последние полгода', lastYear: 'Последний год',
  week: 'Неделя', month: 'Месяц', quarter: 'Квартал', halfYear: 'Полугодие',
  year: 'Год', all: 'Всё время', custom: 'Выбрать даты',
}
type Preset = keyof typeof presets
export type Period = { preset: Preset; startMs: number; endMs: number }
const months: Partial<Record<Preset, number>> = { month: 1, quarter: 3, halfYear: 6, year: 12 }

export function duration(ms: number | null) {
  if (ms == null) return 'Нет данных'
  if (ms > 0 && ms < 60000) return '< 1 м'
  const minutes = Math.round(ms / 60000)
  const h = Math.floor(minutes / 60)
  const m = minutes % 60
  return [h && h + ' ч', (m || !h) && m + ' м'].filter(Boolean).join(' ')
}

export function dateKey(date: Date) {
  const pad = (n: number) => String(n).padStart(2, '0')
  return [date.getFullYear(), pad(date.getMonth() + 1), pad(date.getDate())].join('-')
}

export function daysAfter(date: Date, count: number) {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() + count)
}

function monthsAfter(date: Date, count: number) {
  const target = new Date(date.getFullYear(), date.getMonth() + count + 1, 0)
  target.setDate(Math.min(date.getDate(), target.getDate()))
  return target
}

export function period(preset: Preset, anchor = new Date(), last = anchor): Period {
  const today = daysAfter(anchor, 0)
  let start = today
  let end = daysAfter(last, 1)
  const count = months[preset]
  if (count) {
    start = new Date(today.getFullYear(), today.getMonth() - today.getMonth() % count, 1)
    end = monthsAfter(start, count)
  } else if (preset === 'week') {
    start = daysAfter(today, -((today.getDay() + 6) % 7))
    end = daysAfter(start, 7)
  } else if (preset === 'yesterday') {
    start = daysAfter(today, -1)
    end = today
  } else if (preset === 'last6Months' || preset === 'lastYear') {
    start = monthsAfter(end, preset === 'lastYear' ? -12 : -6)
  } else if (preset.startsWith('last')) {
    start = daysAfter(end, -Number(preset.slice(4)))
  }
  return { preset, startMs: preset === 'all' ? 0 : +start, endMs: +end }
}

export function canShift(preset: Preset) {
  return !!months[preset] || preset === 'week'
}

export function shift({ preset, startMs, endMs }: Period, direction: -1 | 1) {
  return period(preset, direction < 0 ? new Date(startMs - 1) : new Date(endMs))
}

const short = new Intl.DateTimeFormat('ru', { day: 'numeric', month: 'short' })
const full = new Intl.DateTimeFormat('ru', { day: 'numeric', month: 'short', year: 'numeric' })
const clock = new Intl.DateTimeFormat('ru', { hour: '2-digit', minute: '2-digit' })
export function timestamp(ms: number | null) {
  return ms == null ? '—' : full.format(ms) + ' · ' + clock.format(ms)
}
export function localDay(day: string) {
  return new Date(day + 'T00:00:00')
}
export function dateLabel(day: string, year = true) {
  return (year ? full : short).format(localDay(day))
}
export function rangeLabel({ preset, startMs, endMs }: Period) {
  if (preset === 'all') return presets.all
  const a = new Date(startMs)
  const b = new Date(endMs - 1)
  const sameYear = a.getFullYear() === b.getFullYear()
  const first = !sameYear ? full.format(a) : a.getMonth() === b.getMonth() ? a.getDate() : short.format(a)
  const last = b.getFullYear() === new Date().getFullYear() ? short.format(b) : full.format(b)
  return dateKey(a) === dateKey(b) ? last : first + '–' + last
}
