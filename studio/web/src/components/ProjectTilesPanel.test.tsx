import { describe, expect, it, vi } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ProjectTilesPanel, fmtPart } from './ProjectTilesPanel'
import { fx } from '../test/fixtures'
import type { ProjectTilesView } from '../types/design'

function setup(view: ProjectTilesView | undefined, opts: { busy?: boolean; locked?: boolean } = {}) {
  const cb = { onRegister: vi.fn(), onRemove: vi.fn(), onDownloadSheet: vi.fn(), onToggle: vi.fn() }
  render(<ProjectTilesPanel view={view} busy={opts.busy ?? false} locked={opts.locked ?? false} {...cb} />)
  return cb
}

describe('ProjectTilesPanel (ADR-003 loop tiles)', () => {
  it('lists the dual-fan loop ICs as still to build, with the ENERGIZE warning', () => {
    setup(fx.designImported().project_tiles)
    expect(screen.getByText('Project tiles · 2')).toBeInTheDocument()
    for (const g of ['XINA', 'XTIA'])
      expect(within(screen.getByTestId(`project-tile-${g}`)).getByText('build and register')).toBeInTheDocument()
    expect(screen.getByText(/ENERGIZE stays blocked .* \(2 to do\)/)).toBeInTheDocument()
  })

  it('prints the build sheet: XINA gain resistor at 150 Ω and the expected gain of about 666', () => {
    setup(fx.designImported().project_tiles)
    const ina = screen.getByTestId('project-tile-XINA')
    const rg = within(ina).getByText('XINA.RG').closest('tr')!
    expect(rg).toHaveTextContent('150 Ω')
    expect(ina).toHaveTextContent(/IN\+→OUT gain 665\.9/)
  })

  it('registers the assembled tile with the as-built values (SPICE suffixes understood)', async () => {
    const cb = setup(fx.designImported().project_tiles)
    await userEvent.click(screen.getByTestId('project-tile-register-XINA'))
    await userEvent.type(screen.getByLabelText('Built value of XINA.RG'), '330')
    await userEvent.type(screen.getByLabelText('Built value of XINA.RD1'), '9.9k')
    await userEvent.type(screen.getByLabelText('Height of the XINA project tile'), '12')
    await userEvent.selectOptions(screen.getByLabelText('Loop board'), 'blade')
    await userEvent.click(screen.getByTestId('project-tile-submit-XINA'))
    expect(cb.onRegister).toHaveBeenCalledWith('XINA', { 'XINA.RG': 330, 'XINA.RD1': 9900 }, 12, 'blade')
  })

  it('registers with no values when the tile matches the sheet', async () => {
    const cb = setup(fx.designImported().project_tiles)
    await userEvent.click(screen.getByTestId('project-tile-register-XTIA'))
    await userEvent.click(screen.getByTestId('project-tile-submit-XTIA'))
    expect(cb.onRegister).toHaveBeenCalledWith('XTIA', {}, undefined, 'preset_cell')
  })

  it('shows why a registered tile fails its check (wrong RG), and offers to register again', () => {
    setup(fx.designMismatch().project_tiles)
    const ina = screen.getByTestId('project-tile-XINA')
    expect(within(ina).getByText('registered · check fails')).toBeInTheDocument()
    const problems = screen.getByTestId('project-tile-problems-XINA')
    expect(problems).toHaveTextContent('XINA.RG was built as 330, the design has 150')
    expect(problems).toHaveTextContent(/-54\.4 %, limit ±4 %/)
    expect(screen.getByTestId('project-tile-register-XINA')).toHaveTextContent('Register again (parts changed)')
  })

  it('removes a registration and downloads the build sheet', async () => {
    const cb = setup(fx.designMismatch().project_tiles)
    const id = fx.designMismatch().project_tiles!.groups.find((g) => g.group === 'XINA')!.record!.id
    await userEvent.click(within(screen.getByTestId('project-tile-XINA')).getByTitle('Remove this registration'))
    expect(cb.onRemove).toHaveBeenCalledWith(id)
    await userEvent.click(screen.getByTestId('build-sheet-download'))
    expect(cb.onDownloadSheet).toHaveBeenCalledOnce()
  })

  it('locks registering and the loop toggle while the bench is live', () => {
    setup(fx.designMismatch().project_tiles, { locked: true })
    expect(screen.getByTestId('project-tile-register-XINA')).toBeDisabled()
    expect(screen.getByRole('checkbox', { name: /keep loops on the tile/ })).toBeDisabled()
    expect(within(screen.getByTestId('project-tile-XINA')).getByTitle('Remove this registration')).toBeDisabled()
  })

  it('toggling "keep loops on the tile" re-splits with project tiles off', async () => {
    const cb = setup(fx.designImported().project_tiles)
    await userEvent.click(screen.getByRole('checkbox', { name: /keep loops on the tile/ }))
    expect(cb.onToggle).toHaveBeenCalledWith(false)
  })

  it('renders nothing before a design is imported', () => {
    const { container } = render(
      <ProjectTilesPanel
        view={undefined}
        busy={false}
        locked={false}
        onRegister={vi.fn()}
        onRemove={vi.fn()}
        onDownloadSheet={vi.fn()}
        onToggle={vi.fn()}
      />,
    )
    expect(container).toBeEmptyDOMElement()
  })

  it('formats part values with engineering prefixes', () => {
    expect(fmtPart(49900, 'R')).toBe('49.9 kΩ')
    expect(fmtPart(1e-9, 'C')).toBe('1 nF')
    expect(fmtPart(null, 'R')).toBe('?')
  })
})
