// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest'
import { afterEach, expect, test } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createBridge } from './bridge'
import { App } from './App'

afterEach(cleanup)
function setup(mobile = false, grouped = false) {
  const settings = { gameMode: 'screen', theme: 'dark', accent: '#916aff', gapMinutes: 10 }
  const devices = [{ id:'pc', name:'Дом', os:'Linux' }, { id:'mac', name:'Ноутбук', os:'macOS' }]
  const game = { id:'g', label:'Игра', category:'games', sourceId:'src', tags:[], sources:grouped ? ['a','b'] : ['g'] }
  const bridge = createBridge(async ({id, method, params}) => {
    const { startMs, gameMode, icon } = params as Record<string,any>
    const runtime = gameMode === 'runtime'
    if (method === 'edit' && (params as any).field === 'label') game.label = (params as any).value
    const today = new Date().setHours(0,0,0,0)
    const appsMs = runtime ? 7200000 : 3600000
    if (method === 'updates') return {id,result:{busy:true,version:'1.1.0',message:'Проверяем GitHub…'}}
    const result = {
      sync: (params as any).action==='invite' ? {code:'123456'.repeat(4),addresses:['192.0.2.10']} : (params as any).action==='previewTransfer' ? {id:'x',records:12,devices:['pc']} : {host:mobile,linked:!mobile,archives:['old']},
      conflicts: [{id:'conflict',entity:'g',field:'label',variants:[{value:'Вариант 1'},{value:'Вариант 2'}]}],
      settings: Object.assign(settings, method === 'settings' ? params : {}),
      status: { updates: {version:'1.1.0',busy:false}, recording: !mobile, mobile, localDevice:'pc' },
      catalog: icon ? {dataUrl:null} : (params as any).previewSplit ? {
        group:game, sources:['a','b'].map(id => ({id, label:'Источник '+id, category:'games', tags:['ПК']}))
      } : {apps:[game], tags:[], devices, categories:[{id:'games',name:'Игры'}]},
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

test('таймлайн открывается первым, связывает полоски и список, фильтрует экранное время по категориям', async () => {
  const user = setup()
  const segment = await screen.findByRole('button',{name:/Игра · 00:02/})
  expect(screen.getByLabelText(/Простой · /)).toBeVisible()
  expect(screen.getByLabelText(/Сон · /)).toBeVisible()
  await user.hover(segment)
  expect(screen.getByRole('tooltip')).toHaveTextContent('01:02:00')
  expect(screen.getByRole('button',{name:'Игра'})).toHaveClass('highlight')
  expect(screen.getByText('100,0%')).toBeVisible()
  expect(screen.queryByLabelText('Время в играх')).toBeNull()
  expect(await screen.findByText('1:00:00')).toBeVisible()
  await user.selectOptions(screen.getByLabelText('Категория'), 'games')
  expect(screen.getByRole('button',{name:'Игра'})).toBeVisible()
  expect(screen.getByText('10 ч')).toBeVisible()
  expect(screen.getByLabelText(/Игра · 00:02/)).toBeVisible()
  await user.click(screen.getByRole('button',{name:'Все устройства'}))
  expect((await screen.findAllByLabelText(/^Дорожки · /))).toHaveLength(2)
  await user.click(screen.getByLabelText('Предыдущий день'))
  expect(await screen.findByText('За этот день нет записей')).toBeVisible()
})

test('режим статистики не меняет таймлайн', async () => {
  const user = setup()
  await user.click(await screen.findByRole('button',{name:'Настройки'}))
  await user.selectOptions(screen.getByLabelText('Тема'),'light')
  await user.selectOptions(screen.getByLabelText('Время в играх'),'runtime')
  await user.click(screen.getByRole('button',{name:'Таймлайн'}))
  expect(await screen.findByText('1:00:00')).toBeVisible()
  expect(screen.getByRole('main').parentElement).toHaveAttribute('data-theme','light')
  expect(screen.queryByLabelText('Время в играх')).toBeNull()
})

test('категория и название меняются без изменения длительности', async () => {
  const user = setup()
  await user.click(await screen.findByRole('button',{name:'Категории'}))
  await user.click(await screen.findByRole('button',{name:'Игра'}))
  const name = screen.getByLabelText('Название приложения')
  await user.clear(name)
  await user.type(name,'Шахматы')
  await user.click(screen.getByRole('button',{name:'Сохранить'}))
  await user.click(screen.getByRole('button',{name:'Таймлайн'}))
  expect(await screen.findByRole('button',{name:'Шахматы'})).toHaveTextContent('1:00:00')
})

test('перенос истории требует отдельного подтверждения, конфликт можно отложить', async () => {
  const user = setup()
  await user.click(await screen.findByRole('button',{name:'Синхронизация'}))
  await user.click(await screen.findByRole('button',{name:'Решить позже'}))
  expect(screen.queryByText('Вариант 1')).toBeNull()
  await user.click(screen.getByText('Просмотреть архив'))
  expect(await screen.findByText(/Записей в архиве · 12/)).toBeVisible()
  expect(screen.getByText('Подтвердить перенос')).toBeVisible()
  await user.click(screen.getByText('Отмена'))
  expect(screen.queryByText('Подтвердить перенос')).toBeNull()
})

test('проверяет HEX и сохраняет акцент с клавиатуры', async () => {
  const user = setup()
  await user.click(await screen.findByRole('button',{name:'Настройки'}))
  const input = screen.getByLabelText('Цвет акцента')
  await user.clear(input)
  await user.type(input, '#00000z{Enter}')
  expect(screen.getByRole('main').parentElement).toHaveStyle('--accent: #916aff')
  await user.clear(input)
  await user.type(input, '#000000{Enter}')
  expect(screen.getByRole('main').parentElement).toHaveStyle('--on-accent: #fff')
})

test('на телефоне доступны оба счётчика, скрыты запись ПК и подключение к другому центру', async () => {
  const user = setup(true)
  expect(await screen.findByText('1:00:00')).toBeVisible()
  expect(screen.getByText('10 ч')).toBeVisible()
  await user.click(screen.getByRole('button',{name:'Настройки'}))
  expect(screen.queryByLabelText('Порог простоя, мин')).toBeNull()
  expect(screen.getByLabelText('Время в играх')).toBeVisible()
  await user.click(screen.getByRole('button',{name:'Синхронизация'}))
  expect(await screen.findByRole('button',{name:'Получить код'})).toBeVisible()
  expect(screen.queryByLabelText('Код подключения')).toBeNull()
})

test('разделение показывает три режима и выбор источников до подтверждения', async () => {
  const user = setup(false, true)
  await user.click(await screen.findByRole('button',{name:'Категории'}))
  await user.click(await screen.findByRole('button',{name:'Игра'}))
  await user.click(screen.getByText('Разделить'))
  const mode = await screen.findByLabelText('Назначения после разделения')
  expect(mode).toHaveValue('restore')
  await user.selectOptions(mode,'inherit')
  expect(screen.getByText(/Настройки группы/)).toBeVisible()
  await user.selectOptions(mode,'custom')
  expect(screen.getAllByLabelText('Название приложения')).toHaveLength(2)
  await user.click(screen.getByLabelText('Отделить Источник a'))
  expect(screen.getAllByLabelText('Название приложения')).toHaveLength(1)
  await user.click(screen.getByText('Отмена'))
  expect(screen.queryByText('Подтвердить разделение')).toBeNull()
})

test('в навигации используется логотип приложения', async () => {
  setup()
  expect(await screen.findByRole('img', {name:'TimeTrace'})).toHaveAttribute('src', expect.stringContaining('icon.png'))
})

test('центр показывает адрес и одноразовый код в прежнем формате', async () => {
  const user = setup(true)
  await user.click(await screen.findByRole('button',{name:'Синхронизация'}))
  await user.click(await screen.findByText('Получить код'))
  expect(await screen.findByText('123456 123456 123456 123456')).toBeVisible()
  expect(screen.getByText(/192\.0\.2\.10/)).toBeVisible()
})

test('период списка и сортировка не меняют выбранный день дорожек', async () => {
  const user = setup()
  await user.click(await screen.findByRole('button',{name:'Период'}))
  await user.click(screen.getByRole('button',{name:'Последние 7 дней'}))
  expect(await screen.findByRole('button',{name:/За период/})).toBeVisible()
  expect(screen.getByLabelText(/Игра · 00:02/)).toBeVisible()
  await user.click(screen.getByRole('button',{name:'Категория'}))
  expect(screen.getByRole('button',{name:'Категория ↑'})).toBeVisible()
  await user.click(screen.getByRole('button',{name:'Предыдущий день'}))
  expect(await screen.findByRole('button',{name:/За день/})).toBeVisible()
})

test('назначение категории всем найденным приложениям', async () => {
  const user = setup()
  await user.click(await screen.findByRole('button',{name:'Категории'}))
  await user.click(screen.getByRole('button',{name:'Выбрать все'}))
  await user.selectOptions(screen.getByLabelText('Общая категория'), 'games')
  await user.click(screen.getByRole('button',{name:'Применить к выбранным'}))
  expect(await screen.findByText(/Категория назначена/)).toBeVisible()
})

test('настройка обновлений на компьютере', async () => {
  const user = setup()
  await user.click(await screen.findByRole('button',{name:'Настройки'}))
  expect(screen.getByText(/Версия 1.1.0/)).toBeVisible()
  await user.selectOptions(screen.getByLabelText('Автоматическая проверка'), '6')
  expect(screen.getByLabelText('Автоматическая проверка')).toHaveValue('6')
  await user.click(screen.getByRole('button',{name:'Проверить обновления'}))
  expect(await screen.findByText('Проверяем GitHub…')).toBeVisible()
})
