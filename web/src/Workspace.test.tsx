// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest'
import { afterEach, expect, test } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createBridge } from './bridge'
import { App } from './App'

afterEach(cleanup)
function setup() {
  const settings = { gameMode: 'screen', theme: 'dark', accent: '#916aff', gapMinutes: 10 }
  const devices = [{ id:'pc', name:'Дом', os:'Linux' }, { id:'mac', name:'Ноутбук', os:'macOS' }]
  const game = { id:'g', label:'Игра', category:'games', sourceId:'src', tags:[] }
  const bridge = createBridge(async ({id, method, params}) => {
    const { startMs, gameMode, icon } = params as Record<string,any>
    const runtime = gameMode === 'runtime'
    const today = new Date().setHours(0,0,0,0)
    const appsMs = runtime ? 7200000 : 3600000
    const result = {
      settings: Object.assign(settings, method === 'settings' ? params : {}),
      status: { recording: true, mobile: false, localDevice:'pc' },
      catalog: icon ? {dataUrl:null} : {apps:[game], tags:[], devices, categories:[{id:'games',name:'Игры'}]},
      summary: { appsMs, presenceMs:3600000, coverage:'full', apps:[{...game, appsMs, lifetimeMs:36000000, coverage:'full'}] },
      timeline: { intervals: startMs !== today ? [] : [
        {device:'pc', state:'idle', startMs, endMs:startMs+60000},
        {device:'pc', state:'sleep', startMs:startMs+60000, endMs:startMs+120000},
        {device:'pc', state:'active', startMs:startMs+120000, endMs:startMs+3720000},
        {device:'pc', appId:'g', startMs:startMs+120000, endMs:startMs+3720000},
      ] },
    }[method]
    return {id,result}
  })
  render(<App bridge={bridge}/>)
  return userEvent.setup()
}

test('таймлайн открывается первым, связывает полоски и список, сохраняет экранный фокус при смене счётчика', async () => {
  const user = setup()
  const segment = await screen.findByRole('button',{name:/Игра · 00:02/})
  expect(screen.getByLabelText(/Простой · /)).toBeVisible()
  expect(screen.getByLabelText(/Сон · /)).toBeVisible()
  await user.hover(segment)
  expect(screen.getByRole('tooltip')).toHaveTextContent('01:02:00')
  expect(screen.getByRole('button',{name:'Игра'})).toHaveClass('highlight')
  expect(screen.getByText('100,0%')).toBeVisible()
  await user.selectOptions(screen.getByLabelText('Время в играх'), 'runtime')
  expect(await screen.findByText('2:00:00')).toBeVisible()
  expect(screen.getByText('10 ч')).toBeVisible()
  expect(screen.getByLabelText(/Игра · 00:02/)).toBeVisible()
  await user.click(screen.getByRole('button',{name:'Все устройства'}))
  expect((await screen.findAllByLabelText(/^Дорожки · /))).toHaveLength(2)
  await user.click(screen.getByLabelText('Предыдущий день'))
  expect(await screen.findByText('За этот день нет записей')).toBeVisible()
})
