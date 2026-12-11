import { describe, expect, it, vi } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { BoardCanvas } from './BoardCanvas'
import { fx } from '../test/fixtures'
import { installFakeBackend } from '../test/fakeBackend'
import type { BoardStateSnapshot } from '../types/bench'

/** onAction as App wires it: run the action, report errors. */
function setup(state: BoardStateSnapshot) {
  const be = installFakeBackend({ state })
  const onAction = vi.fn(async (_label: string, fn: () => Promise<void>) => {
    await fn()
  })
  render(<BoardCanvas catalog={fx.catalog()} state={state} onAction={onAction} />)
  return { be, onAction }
}

describe('BoardCanvas (floorplan)', () => {
  it('draws every bay of the 24-bay profile', () => {
    setup(fx.empty())
    const cards = screen.getAllByTestId(/^bay-card-/)
    expect(cards).toHaveLength(24)
    for (const id of ['D0', 'D8', 'A0', 'A8', 'P0', 'P5']) expect(screen.getByTestId(`bay-card-${id}`)).toBeInTheDocument()
  })

  it('places a tile: pick it in the library, click a bay, the daemon gets the request', async () => {
    const { be } = setup(fx.empty())
    const tile = fx.catalog().tiles.find((t) => t.preferred_zone === 'ANALOG' && !t.project_tile)!
    await userEvent.click(screen.getAllByText(tile.part_id)[0])
    expect(screen.getByText(`Click a bay to place ${tile.part_id}`)).toBeInTheDocument()
    await userEvent.click(screen.getByTestId('bay-card-A2'))
    expect(be.called('POST /api/tiles')).toEqual([{ method: 'POST', path: '/api/tiles', body: { bay_id: 'A2', part_id: tile.part_id } }])
  })

  it('shows seated tiles and lets them be removed while de-energized', async () => {
    const s = fx.ready()
    const [bay, tile] = Object.entries(s.seated_tiles)[0]
    const { be } = setup(s)
    be.on('DELETE /api/tiles/*', () => ({ state: s }))
    const card = screen.getByTestId(`bay-card-${bay}`)
    expect(card).toHaveTextContent(tile.part_id)
    await userEvent.click(within(card).getByTitle(`Remove tile from ${bay}`))
    expect(be.called(`DELETE /api/tiles/${bay}`)).toHaveLength(1)
  })

  it('locks the board while energized: no remove buttons, pins disabled, clicks send nothing', async () => {
    const s = fx.energized()
    const [bay] = Object.keys(s.seated_tiles)
    const { be } = setup(s)
    const card = screen.getByTestId(`bay-card-${bay}`)
    expect(within(card).queryByTitle(`Remove tile from ${bay}`)).toBeNull()
    within(card)
      .getAllByRole('button')
      .forEach((pin) => expect(pin).toBeDisabled())
    const tile = fx.catalog().tiles[0]
    await userEvent.click(screen.getAllByText(tile.part_id)[0])
    await userEvent.click(screen.getByTestId('bay-card-D5'))
    expect(be.called('POST /api/tiles')).toHaveLength(0)
  })

  it('names the ERC errors and flags the offending bays', () => {
    const s = fx.ercFault()
    setup(s)
    expect(screen.getByTestId('erc-status-card')).toHaveTextContent('ERC failed: 10 blocking errors')
    const bay = s.erc.errors.find((e) => e.bay_id)!.bay_id!
    expect(screen.getByTestId(`bay-card-${bay}`).className).toMatch(/border-safety-warn/)
  })

  it('says ERC passed on a clean bench', () => {
    setup(fx.ready())
    expect(screen.getByTestId('erc-status-card')).toHaveTextContent('ERC passed, safe to energize')
  })

  it('renames pins: shows the new name on the bay card, sends only changed pins, works while energized', async () => {
    const s = fx.energized()
    const { be } = setup(s)
    be.on('PUT /api/tiles/*', (body) => ({ state: { ...s, pin_labels: { A0: (body as { labels: Record<string, string> }).labels } } }))
    await userEvent.click(screen.getByTestId('bay-card-A0'))
    const editor = screen.getByTestId('pin-label-editor')
    const out = within(editor).getByLabelText('Name for A0 pin 6')
    expect(out).toHaveAttribute('placeholder', 'OUT')
    await userEvent.type(out, '  Vout ')
    await userEvent.click(within(editor).getByRole('button', { name: 'Save names' }))
    expect(be.called('PUT /api/tiles/A0/pin-labels').map((c) => c.body)).toEqual([{ labels: { '6': 'Vout' } }])
    // no ID-chip option for a catalog tile
    expect(within(editor).queryByRole('group', { name: 'Where to store pin names' })).toBeNull()
  })

  it('shows renamed pins on the bay card and in the net list, canonical name in the tooltip', () => {
    const s = fx.ready()
    s.pin_labels = { A0: { '6': 'Vout' } }
    setup(s)
    const card = screen.getByTestId('bay-card-A0')
    const pin = within(card).getByTitle(/^A0\.P6 Vout \(pin OUT,/)
    expect(pin).toHaveTextContent('Vout')
    expect(within(card).queryByText('OUT')).toBeNull()
  })

  it('stores names on a registered project tile when asked, and hands back the design', async () => {
    const s = fx.ready()
    const t = s.seated_tiles.A0
    s.seated_tiles.A0 = { ...t, part_id: 'PRJ-ABC123', project_tile: 'PRJ-ABC123', pins: { ...t.pins, '6': { ...t.pins['6'], label: 'Photo V' } } }
    const be = installFakeBackend({ state: s })
    const design = fx.designImported()
    be.on('PUT /api/design/project-tiles/*', () => ({ record: {}, design }))
    const onDesign = vi.fn()
    render(<BoardCanvas catalog={fx.catalog()} state={s} onAction={async (_l, fn) => fn()} onDesign={onDesign} />)
    await userEvent.click(screen.getByTestId('bay-card-A0'))
    const editor = screen.getByTestId('pin-label-editor')
    expect(within(screen.getByTestId('bay-card-A0')).getByTitle(/^A0\.P6 Photo V/)).toBeInTheDocument()
    await userEvent.click(within(editor).getByRole('button', { name: 'On tile PRJ-ABC123' }))
    const out = within(editor).getByLabelText('Name for A0 pin 6')
    expect(out).toHaveValue('Photo V')
    expect(within(editor).getByLabelText('Name for A0 pin 1')).toBeDisabled() // NC pins are not on the record
    await userEvent.clear(out)
    await userEvent.type(out, 'Detector')
    await userEvent.click(within(editor).getByRole('button', { name: 'Save names' }))
    expect(be.called('PUT /api/design/project-tiles/PRJ-ABC123/pin-labels').map((c) => c.body)).toEqual([{ labels: { '6': 'Detector' } }])
    expect(onDesign).toHaveBeenCalledWith(design)
    expect(be.called('PUT /api/tiles/A0/pin-labels')).toHaveLength(0)
  })

  it('rail voltage field can be cleared and retyped without a stuck 0', async () => {
    const { be } = setup(fx.empty())
    be.on('POST /api/rails', () => ({ state: fx.empty() }))
    await userEvent.click(screen.getByTestId('bay-card-A2'))
    const input = screen.getAllByTestId(/^rail-input-A2-/).find((el) => !/GND$/.test(el.getAttribute('data-testid')!)) as HTMLInputElement
    const rail = input.getAttribute('data-testid')!.replace('rail-input-A2-', '')
    await userEvent.clear(input)
    expect(input.value).toBe('')
    await userEvent.type(input, '5')
    expect(input.value).toBe('5')
    await userEvent.click(screen.getByTestId(`apply-rail-A2-${rail}`))
    expect(be.called('POST /api/rails')[0].body).toMatchObject({ bay_id: 'A2', rail_name: rail, voltage_v: 5 })
  })
})
