// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest'
import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createBridge } from './bridge'
import { App } from './App'

afterEach(cleanup)

const hour = 3600000
const device = { id: 'pc', name: 'Дом', os: 'Linux' }
const game = { id: 'g', label: 'Игра', category: 'games', sourceId: 's', tags: ['Дома'] }
const browser = { id: 'b', label: 'Браузер', category: 'web', sourceId: 'b', tags: [] }
const idle = { ...browser, id: 'i', label: 'Архив' }
const previous = { appsMs: hour, deltaMs: 2 * hour, percent: 200, label: '' }

async function setup() {
  const calls = vi.fn()
  const settings = { gameMode: 'screen', theme: 'dark', accent: '#9063ff', gapMinutes: 10 }
  const bridge = createBridge(async ({ id, method, params }) => {
    calls(method, params)
    const { gameMode, endMs, cursor, category, icon } = params as Record<string, any>
    const runtime = gameMode === 'runtime'
    const day = new Date(endMs - 1).toLocaleDateString('sv-SE')
    const row = { ...game, previous, coverage: 'full', coverageStartMs: null,
      appsMs: (runtime ? 5 : 3) * hour, lifetimeMs: 12 * hour,
      devices: { pc: { ...device, appsMs: 3 * hour, lifetimeMs: 12 * hour } } }
    const result = {
      settings: Object.assign(settings, method === 'settings' ? params : {}),
      status: { recording: true, mobile: false },
      catalog: icon ? { dataUrl: null } : {
        apps: [game, browser, idle], devices: [device], tags: ['Дома'],
        categories: [{ id: 'games', name: 'Игры', color: '#765aff' },
          { id: 'web', name: 'Интернет', color: '#ffaa55' }] },
      summary: { appsMs: (runtime ? 6 : 4) * hour, presenceMs: 4 * hour, averageMs: hour,
        previous, coverage: runtime ? 'partial' : 'full', categories: { games: row.appsMs, web: hour },
        buckets: [{ day, categories: { games: row.appsMs }, appsMs: row.appsMs }],
        apps: [row, { ...row, ...browser, appsMs: hour }, { ...row, ...idle, appsMs: 0 },
          ...(runtime ? [{ ...row, id: 'old', label: 'Старая игра', appsMs: null, lifetimeMs: null,
            previous: null, coverage: 'none' }] : [])].filter(a => !category || a.category === category) },
      app: { ...row, firstMs: endMs - 3 * hour, lastMs: endMs, heatmap: { [day]: row.appsMs },
        hours: Array(24).fill(0), weekdays: Array(7).fill(0), activeDays: 1, bestDay: day,
        streak: 1, bestStreak: 1, sessionCount: 2, lifetimeLongestMs: 8 * hour,
        longestMs: 2 * hour, averageSessionMs: 1.5 * hour },
      sessions: { items: [{ device: 'pc', startMs: endMs - (cursor ? 3 : 1) * hour, endMs,
        elapsedMs: cursor ? 2.5 * hour : hour, activeMs: hour, crossesBoundary: !!cursor }],
        nextCursor: cursor ? null : 1 },
    }[method]
    return { id, result }
  })
  render(<App bridge={bridge} />)
  await userEvent.click(await screen.findByRole('button', { name: 'Статистика' }))
  return { calls, user: userEvent.setup() }
}

test('два итога и игровая настройка', async () => {
  const { user, calls } = await setup()
  const metric = (name: string) => screen.getByText(name).parentElement
  await screen.findByText('За устройствами')
  expect(metric('Время в приложениях')).toHaveTextContent('4 ч')
  expect(metric('За устройствами')).toHaveTextContent('4 ч')
  await user.selectOptions(screen.getByLabelText('Время в играх'), 'runtime')
  expect(await screen.findByText('Старая игра')).toBeVisible()
  expect(calls).toHaveBeenCalledWith('settings', { gameMode: 'runtime' })
  expect(metric('Время в приложениях')).toHaveTextContent('6 ч')
  expect(metric('За устройствами')).toHaveTextContent('4 ч')
  expect(screen.getAllByText('Нет данных').length).toBeGreaterThan(0)
  expect(screen.getByText(/Неполные данные/)).toBeVisible()
})

test('возврат сохраняет фильтры, позицию и сортировку', async () => {
  const { user, calls } = await setup()
  await screen.findByText('Игра')
  await user.selectOptions(screen.getByLabelText('Категория'), 'games')
  await user.click(screen.getByRole('button', { name: 'Дом' }))
  await user.click(screen.getByRole('button', { name: /За всё время/ }))
  await user.type(screen.getByRole('searchbox'), 'Игр')
  const main = screen.getByRole('main')
  main.scrollTop = 320
  await user.click(screen.getByText('Игра'))
  expect(await screen.findByRole('heading', { name: 'Игра' })).toBeVisible()
  expect(main.scrollTop).toBe(0)
  expect(calls).toHaveBeenCalledWith('app', expect.objectContaining({ category: 'games', devices: ['pc'] }))
  await user.click(screen.getByRole('button', { name: /Назад/ }))
  expect(screen.getByRole('searchbox')).toHaveValue('Игр')
  expect(screen.getByLabelText('Категория')).toHaveValue('games')
  expect(screen.getByRole('button', { name: /За всё время/ })).toHaveTextContent('↓')
  expect(main.scrollTop).toBe(320)
})

test('карточка, распределение, графики и история сессий', async () => {
  const { user, calls } = await setup()
  await user.click(await screen.findByText('Игра'))
  const details = await screen.findByRole('article', { name: 'Игра' })
  const card = within(details)
  expect(card.getAllByText('3 ч').length).toBeGreaterThan(0)
  expect(card.getAllByText('12 ч').length).toBeGreaterThan(0)
  expect(card.getByText(/Дом · Linux/)).toBeVisible()
  expect(card.getByText(/\+200/)).toBeVisible()
  expect(card.getByLabelText('Тепловая карта')).toBeVisible()
  const chart = card.getByLabelText('Активность по дням')
  await user.hover(within(chart).getAllByRole('button').pop()!)
  expect(card.getByRole('tooltip')).toHaveTextContent('3 ч')
  await user.click(await card.findByRole('button', { name: 'Следующая страница' }))
  expect(await card.findByText('2 ч 30 м')).toBeVisible()
  expect(calls).toHaveBeenCalledWith('sessions', expect.objectContaining({ appId: 'g', cursor: 1 }))
})

test('библиотека и поиск включают приложения с нулём за период', async () => {
  const { user } = await setup()
  await screen.findByText('Игра')
  expect(screen.queryByText('Архив')).toBeNull()
  await user.type(screen.getByRole('searchbox'), 'арх')
  expect(screen.getByText('Архив')).toBeVisible()
  await user.clear(screen.getByRole('searchbox'))
  await user.click(screen.getByRole('button', { name: 'Библиотека' }))
  expect(screen.getByText('Архив')).toBeVisible()
})

test('игры показывают только часы запуска за всё время без дорожек и фильтров статистики', async () => {
  const { user, calls } = await setup()
  await user.selectOptions(await screen.findByLabelText('Категория'), 'web')
  await user.click(screen.getByRole('button', {name:'Игры'}))
  expect(await screen.findByRole('button', {name:'Игра'})).toHaveTextContent('12 ч')
  expect(screen.queryByText('Браузер')).toBeNull()
  expect(screen.queryByLabelText('Время в играх')).toBeNull()
  expect(screen.queryByLabelText(/Дорожки · /)).toBeNull()
  expect(calls).toHaveBeenCalledWith('summary', expect.objectContaining({
    preset:'all', startMs:0, gameMode:'runtime', category:'games', tags:[],
  }))
  await user.click(screen.getByRole('button', {name:'Игра'}))
  expect(await screen.findByRole('heading', {name:'Игра'})).toBeVisible()
  expect(screen.queryByLabelText('Время в играх')).toBeNull()
  await user.click(screen.getByRole('button', {name:/Назад/}))
  await user.click(screen.getByRole('button', {name:'Дом'}))
  expect(screen.getByRole('heading',{name:'Игры'})).toBeVisible()
})
