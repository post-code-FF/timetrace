export type Request = { id: number; v: 1; method: string; params: object }
export type Reply =
  | { id: number; result: unknown }
  | { id: number | null; error: { code: string; message: string } }
export type Event = {
  event: 'status' | 'progress' | 'changed' | 'conflict'
  revision: number
}
type Listener = (event: Event) => void

export interface Bridge {
  call<T>(method: string, params: object): Promise<T>
  subscribe(listener: Listener): () => void
}

export function createBridge(send: (request: Request) => Promise<Reply>): Bridge & {
  emit(event: Event): void
} {
  const listeners = new Set<Listener>()
  let sequence = 0
  return {
    async call<T>(method: string, params: object) {
      const id = ++sequence
      const reply = await send({ id, v: 1, method, params })
      if (!reply || typeof reply !== 'object' || reply.id !== id ||
          ('error' in reply) === ('result' in reply) ||
          ('error' in reply && (!reply.error || typeof reply.error.code !== 'string' ||
            typeof reply.error.message !== 'string'))) {
        throw Object.assign(new Error('Некорректный ответ'), { code: 'invalid_reply' })
      }
      if ('error' in reply) {
        throw Object.assign(new Error(reply.error.message), { code: reply.error.code })
      }
      return reply.result as T
    },
    subscribe(listener) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    emit(event) {
      for (const listener of listeners) listener(event)
    },
  }
}

// Keep one loader per independently filtered view. Mutations never cancel each other.
export function latestCall(bridge: Bridge) {
  let latest = 0
  return async function load<T>(method: string, params: object): Promise<T> {
    const current = ++latest
    try {
      return await bridge.call<T>(method, params)
    } finally {
      if (current !== latest) {
        throw new DOMException('Фильтр изменился', 'AbortError')
      }
    }
  }
}
