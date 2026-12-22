import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { TransportBar } from './TransportBar'
import { fx } from '../../test/fixtures'
import type { BoardStateSnapshot } from '../../types/bench'

function setup(state: BoardStateSnapshot | null, busyAction: string | null = null) {
  const props = { onRoute: vi.fn(), onEnergize: vi.fn(), onDeEnergize: vi.fn(), onRunAudit: vi.fn() }
  render(<TransportBar state={state} linkUp busyAction={busyAction} auditRunning={false} {...props} />)
  return props
}

describe('TransportBar: the Energize control', () => {
  it('is disabled with the reason shown when ERC has errors, and a click sends nothing', async () => {
    const p = setup(fx.ercFault())
    const btn = screen.getByTestId('energize-btn')
    expect(btn).toBeDisabled()
    expect(btn).toHaveTextContent('Blocked by 10 ERC errors')
    await userEvent.click(btn)
    expect(p.onEnergize).not.toHaveBeenCalled()
    expect(screen.getByTestId('step-check')).toHaveAttribute('data-state', 'blocked')
  })

  it('is enabled on a clean, routed bench', async () => {
    const p = setup(fx.ready())
    await userEvent.click(screen.getByTestId('energize-btn'))
    expect(p.onEnergize).toHaveBeenCalledOnce()
    expect(screen.getByTestId('step-energize')).toHaveAttribute('data-state', 'active')
  })

  it('is disabled while another action is running', () => {
    setup(fx.ready(), 'route')
    expect(screen.getByTestId('energize-btn')).toBeDisabled()
  })

  it('turns into De-energize when live, and Route all is locked', async () => {
    const p = setup(fx.energized())
    expect(screen.queryByTestId('energize-btn')).toBeNull()
    await userEvent.click(screen.getByTestId('de-energize-btn'))
    expect(p.onDeEnergize).toHaveBeenCalledOnce()
    expect(screen.getByRole('button', { name: /Route all/ })).toBeDisabled()
  })

  it('stays blocked after an E-STOP until it is cleared', () => {
    setup(fx.estop())
    expect(screen.getByTestId('energize-btn')).toBeDisabled()
    expect(screen.getByTestId('energize-btn')).toHaveTextContent('Clear the E-STOP first')
    expect(screen.getByRole('button', { name: /Route all/ })).toBeDisabled()
  })
})
