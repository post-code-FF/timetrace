import { useEffect, useRef, useState } from 'react'
import { useWorkspace } from '../workspace'

export function AppIcon({ sourceId, label }: { sourceId: string; label: string }) {
  const { bridge, catalog } = useWorkspace()
  const icon = useRef<HTMLSpanElement>(null)
  const [image, setImage] = useState<{ id: string; url: string }>()
  useEffect(() => {
    let active = true
    function load() {
      if (!sourceId) return
      bridge.call<{ dataUrl: string | null }>('catalog', { icon: sourceId }).then(({ dataUrl }) => {
        if (active && dataUrl && /^data:image\/(png|webp|jpeg|x-icon);base64,/i.test(dataUrl)) {
          setImage({ id: sourceId, url: dataUrl })
        }
      }).catch(() => { /* Keep the local fallback when the device is unavailable. */ })
    }
    let observer: IntersectionObserver | undefined
    if (typeof IntersectionObserver !== 'undefined') {
      observer = new IntersectionObserver(entries => {
        if (entries.some(e => e.isIntersecting)) { observer?.disconnect(); load() }
      }, { rootMargin: '100px' })
      observer.observe(icon.current!)
    } else load()
    return () => { active = false; observer?.disconnect() }
  }, [bridge, sourceId, catalog.iconRevision])

  return <span ref={icon} aria-hidden="true" className="app-icon">
    {image?.id === sourceId ? <img src={image.url} alt="" onError={() => setImage(undefined)} />
      : Array.from(label.trim())[0]?.toLocaleUpperCase() || '?'}
  </span>
}
