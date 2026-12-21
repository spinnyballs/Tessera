/**
 * Fixes from the December 2026 Studio audit (frontend code + UX lenses): Sub-CCT load confirm,
 * header title, E-STOP feedback, skip links, keyboard tile placement, rail drafts.
 */
import { describe, expect, it } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import App from './App'
import { buildProject } from './lib/project'
import { fx } from './test/fixtures'
import { HttpError, installFakeBackend, type FakeBackend } from './test/fakeBackend'
import type { BoardStateSnapshot } from './types/bench'
import type { DesignView } from './types/design'

async function start(state: BoardStateSnapshot, design: DesignView | null = null): Promise<FakeBackend> {
  const be = installFakeBackend({ state, design })
  render(<App />)
  await screen.findByTestId('transport-bar')
  await screen.findAllByTestId(/^bay-card-/)
  return be
}

describe('audit 2026-12 fixes', () => {
  it('asks before a Sub-CCT replaces a preset on the board, then loads it and names it in the header (UX-09)', async () => {
    const be = await start(fx.ready(), fx.designPartitioned())
    be.on('POST /api/design/subcct/*', () => ({
      state: { ...fx.ready(), active_preset: null, active_design: 'dual_fan_demo · S1' },
      design: fx.designPartitioned(),
    }))
    const title = screen.getByTestId('bench-title')
    expect(title).not.toHaveTextContent('Untitled bench')

    await userEvent.click(screen.getByRole('tab', { name: /Design/ }))
    await userEvent.click(await screen.findByTestId('subcct-1-load'))
    const dialog = await screen.findByTestId('issue-dialog')
    expect(dialog).toHaveAttribute('data-code', 'CONFIRM_REPLACE_BOARD')
    expect(dialog).toHaveTextContent(/Undo/)
    expect(be.called('POST /api/design/subcct/1/load')).toHaveLength(0)

    await userEvent.click(within(dialog).getByRole('button', { name: 'Replace with S1' }))
    await waitFor(() => expect(be.called('POST /api/design/subcct/1/load')).toHaveLength(1))
    await waitFor(() => expect(screen.getByTestId('bench-title')).toHaveTextContent('dual_fan_demo › S1'))
  })

  it('loads a Sub-CCT straight away on an empty board', async () => {
    const be = await start(fx.empty(), fx.designPartitioned())
    be.on('POST /api/design/subcct/*', () => ({
      state: { ...fx.ready(), active_design: 'dual_fan_demo · S1' },
      design: fx.designPartitioned(),
    }))
    await userEvent.click(screen.getByRole('tab', { name: /Design/ }))
    await userEvent.click(await screen.findByTestId('subcct-1-load'))
    await waitFor(() => expect(be.called('POST /api/design/subcct/1/load')).toHaveLength(1))
    expect(screen.queryByTestId('issue-dialog')).toBeNull()
  })

  it('says so when the daemon leaves saved results out of an opened project (ADR-005)', async () => {
    const be = await start(fx.empty())
    be.on('POST /api/supply', () => ({ state: be.state }))
    be.on('PUT /api/design/workspace', () => ({ design: fx.designPartitioned(), notices: ['Left out the saved Δ audit: no record.'] }))
    const project = buildProject(fx.empty(), 'bait', undefined, { format: 'tessera.design_workspace' })
    const file = new File([JSON.stringify(project)], 'bait.tessera.json', { type: 'application/json' })
    await userEvent.upload(screen.getByTestId('open-project'), file)
    const banner = await screen.findByTestId('error-banner')
    expect(banner).toHaveAttribute('data-code', 'PROJECT_NOTICE')
    expect(banner).toHaveTextContent('Left out the saved Δ audit: no record.')
  })

  it('the Design tab badge says whether a design is imported', async () => {
    await start(fx.empty())
    expect(screen.getByRole('tab', { name: /Design/ })).toHaveTextContent('none')
  })

  it('says so when the E-STOP is not confirmed by the daemon', async () => {
    const be = await start(fx.ready())
    be.on('POST /api/estop', () => {
      throw new HttpError(500, 'boom')
    })
    await userEvent.click(screen.getByTestId('estop-btn'))
    const banner = await screen.findByTestId('error-banner')
    expect(banner).toHaveAttribute('data-code', 'ESTOP_UNCONFIRMED')
    expect(banner).toHaveTextContent(/switch the bench supply off/i)
  })

  it('has skip links, first in the tab order, that jump to E-STOP and the transport bar (UX-07)', async () => {
    await start(fx.ready())
    await userEvent.tab()
    const first = document.activeElement as HTMLElement
    expect(first).toHaveTextContent('Skip to E-STOP and safety controls')
    await userEvent.keyboard('{Enter}')
    expect(document.activeElement).toBe(screen.getByTestId('estop-btn'))
    await userEvent.click(screen.getByText('Skip to Route, Energize and Run'))
    expect(document.activeElement).toBe(screen.getByTestId('transport-bar'))
  })

  it('places a tile with the keyboard only: tile card, then the bay button (UX-02)', async () => {
    const be = await start(fx.empty())
    const tile = fx.catalog().tiles.find((t) => t.preferred_zone === 'ANALOG' && !t.project_tile)!
    const card = screen.getByTestId(`tile-card-${tile.part_id}`)
    card.focus()
    await userEvent.keyboard('{Enter}')
    expect(card).toHaveAttribute('aria-pressed', 'true')
    const bay = screen.getByTestId('bay-select-A2')
    expect(bay).toHaveAccessibleName(`Place ${tile.part_id} in bay A2`)
    bay.focus()
    await userEvent.keyboard('{Enter}')
    await waitFor(() =>
      expect(be.called('POST /api/tiles')).toEqual([{ method: 'POST', path: '/api/tiles', body: { bay_id: 'A2', part_id: tile.part_id } }]),
    )
  })

  it('names pins for screen readers (UX-16)', async () => {
    const s = fx.ready()
    await start(s)
    const [bay] = Object.keys(s.seated_tiles)
    const pin = document.querySelector<HTMLElement>(`[data-pin="${bay}.P1"]`)!
    expect(pin.getAttribute('aria-label')).toMatch(new RegExp(`^Bay ${bay} pin 1, `))
  })
})
