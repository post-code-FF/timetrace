import { invoke, isTauri } from '@tauri-apps/api/core'
import { useEffect } from 'react'
import { createRoot } from 'react-dom/client'

function Shell() {
  useEffect(() => {
    if (isTauri()) void invoke('ui_ready')
  }, [])
  return <main><h1>TimeTrace</h1></main>
}

createRoot(document.getElementById('root')!).render(<Shell />)
