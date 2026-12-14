import { describe, expect, it, vi } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { DesignView, activeSubcct } from './DesignView'
import { fx } from '../test/fixtures'
import type { BoardStateSnapshot } from '../types/bench'
import type { DesignView as Design } from '../types/design'

function setup(design: Design | null, state: BoardStateSnapshot = fx.empty()) {
  const cb = {
    onImport: vi.fn(),
    onPlace: vi.fn(),
    onSettings: vi.fn(),
    onClear: vi.fn(),
    onDownloadDeck: vi.fn(async () => ({ name: 'x.cir', deck: '' })),
    onPartition: vi.fn(),
    onLoadSubcct: vi.fn(),
    onSimulateSubcct: vi.fn(),
    onDownloadSubcctDeck: vi.fn(),
    onProjectTiles: vi.fn(),
    onRegisterProjectTile: vi.fn(),
    onRemoveProjectTile: vi.fn(),
    onDownloadBuildSheet: vi.fn(),
  }
  render(<DesignView catalog={fx.catalog()} state={state} design={design} busy={false} {...cb} />)
  return cb
}

const partRow = (ref: string) => within(screen.getByTestId('design-parts')).getByText(ref).closest('tr')!

describe('Design tab (imported design, ADR-002)', () => {
  it('offers the import wizard when nothing is imported', async () => {
    const cb = setup(null)
    expect(screen.getByText('No design imported yet.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Import a design…' }))
    expect(cb.onImport).toHaveBeenCalledOnce()
  })

  it('shows the imported dual-fan design: name, sizes and the parts that need the bench', () => {
    const d = fx.designImported()
    setup(d)
    expect(screen.getByTestId('design-name')).toHaveTextContent('dual_fan_demo')
    expect(screen.getByText(new RegExp(`SPICE · ${d.summary.top_level_parts} top-level parts`))).toBeInTheDocument()
    expect(partRow('XB12.XU')).toHaveTextContent('TPS5430_BUCK')
    // "On the bench" hides parasitics; "All" shows every part
    const parasitic = d.map!.parts.find((p) => p.cls === 'PARASITIC')!.ref
    expect(within(screen.getByTestId('design-parts')).queryByText(parasitic)).toBeNull()
  })

  it('filters by part class', async () => {
    const d = fx.designImported()
    setup(d)
    await userEvent.click(screen.getByRole('tab', { name: /^All/ }))
    expect(within(screen.getByTestId('design-parts')).getAllByRole('row')).toHaveLength(d.map!.parts.length + 1)
    const blankTab = screen.getAllByRole('tab').find((t) => /BLANK|Blank/i.test(t.textContent ?? ''))!
    await userEvent.click(blankTab)
    expect(within(screen.getByTestId('design-parts')).getAllByRole('row')).toHaveLength(d.map!.summary.classes.BLANK + 1)
  })

  it('overriding a part class sends the new override set', async () => {
    const d = fx.designImported()
    const cb = setup(d)
    await userEvent.selectOptions(screen.getByLabelText('Class of XB12.L1'), 'PASSIVE')
    // the reference's blank-tile reservations stay; the new override is added
    expect(cb.onSettings).toHaveBeenCalledWith({ overrides: { ...d.overrides, 'XB12.L1': 'PASSIVE' } })
  })

  it('moving a part to another Sub-CCT re-checks the whole manual split', async () => {
    const d = fx.designPartitioned()
    const cb = setup(d)
    const ref = 'XB12.XU'
    const from = d.partition!.assign[ref]
    const to = from === 1 ? 2 : 1
    await userEvent.selectOptions(screen.getByLabelText(`Sub-CCT of ${ref}`), String(to))
    expect(cb.onPartition).toHaveBeenCalledWith({ ...d.partition!.assign, [ref]: to })
  })

  it('lists both Sub-CCTs and loads one on the board', async () => {
    const cb = setup(fx.designPartitioned())
    expect(screen.getByTestId('subcct-1')).toBeInTheDocument()
    expect(screen.getByTestId('subcct-2')).toBeInTheDocument()
    await userEvent.click(screen.getByTestId('subcct-2-load'))
    expect(cb.onLoadSubcct).toHaveBeenCalledWith(2)
  })

  it('locks placing and loading while energized', () => {
    setup(fx.designPartitioned(), fx.energized())
    expect(screen.getByTestId('design-place')).toBeDisabled()
    expect(screen.getByTestId('subcct-1-load')).toBeDisabled()
    expect(screen.getByTestId('project-tile-register-XINA')).toBeDisabled()
  })

  it('setting an unknown rail level sends only that rail', async () => {
    const d = fx.designImported()
    const cb = setup(d)
    const rail = d.map!.nets.find((n) => n.kind === 'rail' || n.kind === 'power')!
    const input = screen.getByLabelText(`Voltage of ${rail.name}`)
    await userEvent.clear(input)
    await userEvent.type(input, '4.2')
    await userEvent.tab()
    expect(cb.onSettings).toHaveBeenCalledWith({ rail_voltages: { ...d.rail_voltages, [rail.name]: 4.2 } })
  })

  it('knows which Sub-CCT of this design is on the board', () => {
    expect(activeSubcct('dual_fan_demo · S2', 'dual_fan_demo')).toBe(2)
    expect(activeSubcct('other · S2', 'dual_fan_demo')).toBeNull()
    expect(activeSubcct(null, 'dual_fan_demo')).toBeNull()
  })
})
