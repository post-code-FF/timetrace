import { expect, test } from 'vitest'
import { createBridge, latestCall, type Reply, type Event } from './bridge'

test('a late response cannot overwrite the next filter', async () => {
  const pending = new Map<number, (reply: Reply) => void>()
  const bridge = createBridge(request => new Promise(resolve => pending.set(request.id, resolve)))
  const load = latestCall(bridge)
  const rendered: string[] = []
  const show = (filter: string) =>
    load<string>('summary', { category: filter }).then(value => rendered.push(value))
  const old = show('games')
  const current = show('all')
  pending.get(2)!({ id: 2, result: '84 h' })
  await current
  pending.get(1)!({ id: 1, result: '40 h' })
  await expect(old).rejects.toMatchObject({ name: 'AbortError' })
  expect(rendered).toEqual(['84 h'])
})

test('the bridge sends a versioned request and rejects mismatched replies', async () => {
  const bridge = createBridge(async request => {
    expect(request).toEqual({ id: 1, v: 1, method: 'status', params: {} })
    return { id: 2, result: 'wrong request' }
  })
  await expect(bridge.call('status', {})).rejects.toMatchObject({ code: 'invalid_reply' })
})

test('errors preserve their code', async () => {
  const bridge = createBridge(async ({ id }) =>
    ({ id, error: { code: 'conflict', message: 'Изменение устарело' } }))
  await expect(bridge.call('edit', {})).rejects.toMatchObject({
    code: 'conflict', message: 'Изменение устарело',
  })
})

test('only active listeners receive revisions', () => {
  const bridge = createBridge(async ({ id }) => ({ id, result: null }))
  const events: Event[] = []
  const unsubscribe = bridge.subscribe(event => events.push(event))
  bridge.emit({ event: 'changed', revision: 5 })
  unsubscribe()
  bridge.emit({ event: 'changed', revision: 6 })
  expect(events).toEqual([{ event: 'changed', revision: 5 }])
})

test.each([null, { id: 1, error: null }])('a malformed reply is invalid (%j)', async reply => {
  const bridge = createBridge(async () => reply as unknown as Reply)
  await expect(bridge.call('status', {})).rejects.toMatchObject({ code: 'invalid_reply' })
})
