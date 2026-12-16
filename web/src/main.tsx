import { invoke, isTauri } from '@tauri-apps/api/core'
import { listen } from '@tauri-apps/api/event'
import { useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './App'
import { createBridge, type Event, type Reply } from './bridge'
import './theme.css'
import './daily.css'

const bridge = createBridge(request => invoke<Reply>('request', { request }))

function Shell() {
  useEffect(() => {
    if (!isTauri()) return
    const unsub = listen<Event>('core-event', event => bridge.emit(event.payload))
    void invoke('ui_ready')
    return () => { void unsub.then(stop => stop()) }
  }, [])
  return <App bridge={bridge} />
}

createRoot(document.getElementById('root')!).render(<Shell />)
