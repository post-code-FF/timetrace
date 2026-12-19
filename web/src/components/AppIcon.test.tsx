// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest'
import { expect, test } from 'vitest'
import { render, waitFor } from '@testing-library/react'
import { createBridge } from '../bridge'
import { WorkspaceContext } from '../workspace'
import { AppIcon } from './AppIcon'
import type { ContextType } from 'react'

test('открытый список получает значок, пришедший после истории', async () => {
  let dataUrl: string | null = null
  let calls = 0
  const bridge = createBridge(async ({ id }) => {
    calls++
    return { id, result: { dataUrl } }
  })
  function row(iconRevision: string) {
    const value: ContextType<typeof WorkspaceContext> = {
      bridge, catalog: { iconRevision, apps: [], tags: [], devices: [], categories: [] },
      settings: { theme: 'dark', accent: '#916aff', gapMinutes: 10, gameMode: 'screen' },
      status: { recording: true, mobile: false }, revision: 0,
      saveSettings: async () => {}, updateQuery: () => {}, refresh: () => {},
    }
    return <WorkspaceContext.Provider value={value}>
      <AppIcon sourceId="source" label="Safari" />
    </WorkspaceContext.Provider>
  }
  const view = render(row('first'))
  await waitFor(() => expect(calls).toBe(1))
  expect(view.getByText('S')).toBeInTheDocument()
  dataUrl = 'data:image/png;base64,iVBORw0KGgo='
  view.rerender(row('second'))
  await waitFor(() => expect(view.container.querySelector('img')).toHaveAttribute('src', dataUrl))
  view.rerender(row('second'))
  expect(calls).toBe(2)
  view.unmount()
})
