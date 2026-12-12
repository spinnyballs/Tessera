import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { BoardCanvas, type BoardFocus } from './BoardCanvas'
import { LockProvider } from '../lib/lock'
import { fx } from '../test/fixtures'
import { installFakeBackend } from '../test/fakeBackend'
import type { BoardStateSnapshot } from '../types/bench'

/** onAction as App wires it: run the action, report errors. */
function setup(state: BoardStateSnapshot, focus?: BoardFocus, onHistory?: (v: 'undo' | 'redo') => void) {
  const be = installFakeBackend({ state })
  const onAction = vi.fn(async (_label: string, fn: () => Promise<void>) => {
    await fn()
  })
  const block = vi.fn()
  const locked = state.power_enabled || state.estop_latched
  const ui = (f?: BoardFocus) => (
    <LockProvider value={{ locked, reason: 'Locked while energized', block }}>
      <BoardCanvas catalog={fx.catalog()} state={state} onAction={onAction} focus={f} onHistory={onHistory} />
    </LockProvider>
  )
  const r = render(ui(focus))
  return { be, onAction, block, rerender: (f?: BoardFocus) => r.rerender(ui(f)) }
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

  it('locks the board while energized: clicks send nothing and explain the lock instead', async () => {
    const s = fx.energized()
    const [bay] = Object.keys(s.seated_tiles)
    const { be, block } = setup(s)
    const card = screen.getByTestId(`bay-card-${bay}`)
    expect(within(card).queryByTitle(`Remove tile from ${bay}`)).toBeNull()
    // a pin click is refused with a reason that points at the pin
    await userEvent.click(card.querySelector<HTMLElement>(`[data-pin="${bay}.P1"]`)!)
    expect(block).toHaveBeenLastCalledWith(`wire ${bay}.P1 into a new net`, { pins: [`${bay}.P1`], bays: [bay] })
    const tile = fx.catalog().tiles[0]
    await userEvent.click(screen.getAllByText(tile.part_id)[0])
    expect(block).toHaveBeenLastCalledWith(`place ${tile.part_id} on the board`)
    await userEvent.click(screen.getByTestId('bay-card-D5'))
    expect(be.called('POST /api/tiles')).toHaveLength(0)
    expect(be.called('POST /api/nets')).toHaveLength(0)
    // the rail editor is covered by a lock shield that explains itself
    await userEvent.click(screen.getAllByTestId('lock-shield')[0])
    expect(block).toHaveBeenCalledTimes(3)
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
    s.seated_tiles.A0 = {
      ...t,
      part_id: 'PRJ-ABC123',
      project_tile: 'PRJ-ABC123',
      pins: { ...t.pins, '6': { ...t.pins['6'], label: 'Photo V' } },
    }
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

  describe('right-click menu', () => {
    it('opens on a bay and removes its tile', async () => {
      const s = fx.ready()
      const [bay, tile] = Object.entries(s.seated_tiles)[0]
      const { be } = setup(s)
      be.on('DELETE /api/tiles/*', () => ({ state: s }))
      fireEvent.contextMenu(screen.getByTestId(`bay-card-${bay}`), { clientX: 200, clientY: 200 })
      const menu = screen.getByTestId('context-menu')
      expect(menu).toHaveTextContent(`Bay ${bay}`)
      await userEvent.click(within(menu).getByRole('menuitem', { name: `Remove ${tile.part_id}` }))
      expect(be.called(`DELETE /api/tiles/${bay}`)).toHaveLength(1)
      expect(screen.queryByTestId('context-menu')).toBeNull()
    })

    it('shows locked entries while energized; choosing one explains the lock and sends nothing', async () => {
      const s = fx.energized()
      const [bay] = Object.keys(s.seated_tiles)
      const { be, block } = setup(s)
      fireEvent.contextMenu(screen.getByTestId(`bay-card-${bay}`))
      const item = within(screen.getByTestId('context-menu')).getByRole('menuitem', { name: /^Remove/ })
      expect(within(item).getByLabelText('locked')).toBeInTheDocument()
      await userEvent.click(item)
      expect(block).toHaveBeenCalledWith(`remove the tile from ${bay}`, { bays: [bay] })
      expect(be.called(`DELETE /api/tiles/${bay}`)).toHaveLength(0)
    })

    it('probes a pin: starts a new net from the pin to a free scope channel', async () => {
      const s = fx.ready()
      const [bay] = Object.keys(s.seated_tiles)
      setup(s)
      const pin = document.querySelector(`[data-pin="${bay}.P1"]`) as HTMLElement
      fireEvent.contextMenu(pin)
      const menu = screen.getByTestId('context-menu')
      expect(menu).toHaveTextContent(`${bay}.P1`)
      await userEvent.click(within(menu).getByRole('menuitem', { name: /^Probe with SCOPE_CH/ }))
      expect(screen.getByDisplayValue(`PROBE_${bay}_P1`)).toBeInTheDocument()
      expect(screen.getByRole('button', { name: /Connect/ })).toBeInTheDocument()
    })

    it('lists the nets on a pin, and disconnects one', async () => {
      const s = fx.ready()
      const net = s.nets.find((n) => n.endpoints.some((ep) => typeof ep[1] === 'number'))!
      const [b, p] = net.endpoints.find((ep) => typeof ep[1] === 'number')!
      const { be } = setup(s)
      be.on('DELETE /api/nets/*', () => ({ state: s }))
      fireEvent.contextMenu(document.querySelector(`[data-pin="${b}.P${p}"]`) as HTMLElement)
      const menu = screen.getByTestId('context-menu')
      expect(menu).toHaveTextContent(net.name)
      await userEvent.click(within(menu).getAllByRole('menuitem', { name: 'Disconnect net' })[0])
      expect(be.calls.some((c) => c.method === 'DELETE' && c.path.startsWith('/api/nets/'))).toBe(true)
    })

    it('offers Undo of the last edit on the board, locked while energized', async () => {
      const onHistory = vi.fn()
      setup(fx.ready(), undefined, onHistory)
      fireEvent.contextMenu(screen.getByText('Routing overlay'))
      await userEvent.click(within(screen.getByTestId('context-menu')).getByRole('menuitem', { name: /^Undo “Load preset/ }))
      expect(onHistory).toHaveBeenCalledWith('undo')
      expect(within(screen.queryByTestId('context-menu') ?? document.body).queryByRole('menuitem', { name: /^Redo/ })).toBeNull()
    })

    it('an Undo that would change the energized board explains the lock instead', async () => {
      const onHistory = vi.fn()
      const { block } = setup(fx.energized(), undefined, onHistory)
      fireEvent.contextMenu(screen.getByText('Routing overlay'))
      await userEvent.click(within(screen.getByTestId('context-menu')).getByRole('menuitem', { name: /^Undo/ }))
      expect(onHistory).not.toHaveBeenCalled()
      expect(block).toHaveBeenCalledWith(expect.stringMatching(/^undo “Load preset/), undefined)
    })

    it('closes on Escape', async () => {
      setup(fx.ready())
      fireEvent.contextMenu(screen.getByTestId('bay-card-D5'))
      expect(screen.getByTestId('context-menu')).toBeInTheDocument()
      await userEvent.keyboard('{Escape}')
      expect(screen.queryByTestId('context-menu')).toBeNull()
    })
  })

  describe('show on board', () => {
    it('ERC entries carry a suggested fix and highlight what they are about', async () => {
      setup(fx.ercFault())
      const item = screen.getAllByTestId('erc-item-OVERVOLTAGE_RAIL')[0]
      expect(within(item).getByTestId('erc-hint')).toHaveTextContent(/Lower the rail/)
      await userEvent.click(item)
      expect(screen.getByTestId('bay-card-D1')).toHaveAttribute('data-flash', 'true')
    })

    it('a focus request flashes the pin and its bay', () => {
      const { rerender } = setup(fx.ready())
      const s = fx.ready()
      const [bay] = Object.keys(s.seated_tiles)
      rerender({ bays: [], pins: [`${bay}.P2`], nets: [], nonce: 1 })
      expect(document.querySelector(`[data-pin="${bay}.P2"]`)).toHaveAttribute('data-flash', 'true')
      expect(screen.getByTestId(`bay-card-${bay}`)).toHaveAttribute('data-flash', 'true')
    })
  })
})

describe('rail editor drafts (audit FE-05)', () => {
  it('keeps a typed rail value when an unrelated snapshot arrives, and follows a real change', async () => {
    const s = fx.empty()
    installFakeBackend({ state: s })
    const ui = (st: BoardStateSnapshot) => (
      <LockProvider value={{ locked: false, reason: '', block: vi.fn() }}>
        <BoardCanvas catalog={fx.catalog()} state={st} onAction={vi.fn()} />
      </LockProvider>
    )
    const r = render(ui(s))
    const input = () => screen.getByTestId<HTMLInputElement>('rail-input-D1-VDD_DIG')
    expect(input().value).toBe('3.3')
    await userEvent.clear(input())
    await userEvent.type(input(), '2.5')
    expect(input()).toHaveAttribute('data-dirty', 'true')

    // a snapshot about something else (new object, same rails) must not wipe the draft
    r.rerender(ui({ ...structuredClone(s), recent_events: [] }))
    expect(input().value).toBe('2.5')

    // the daemon's value for this rail changes (Apply, undo, another tab): the editor follows it
    const changed = structuredClone(s)
    changed.bay_rails = { ...changed.bay_rails, D1: { VDD_DIG: 1.8 } }
    r.rerender(ui(changed))
    expect(input().value).toBe('1.8')
    expect(input()).not.toHaveAttribute('data-dirty')
  })
})
