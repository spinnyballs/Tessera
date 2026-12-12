import { afterEach, describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { FabricPanel, NetPathsSelect } from './FabricPanel'
import { installFakeBackend } from '../test/fakeBackend'
import { fx } from '../test/fixtures'
import { issueFromErc } from '../lib/issues'

const run = (_label: string, fn: () => Promise<void>) => void fn()

afterEach(() => vi.unstubAllGlobals())

describe('FabricPanel (path stacking + calibration)', () => {
  it('shows the stacked DC feed, the datasheet badge and spare lanes', () => {
    const st = fx.forceSense()
    render(<FabricPanel state={st} onAction={run} />)
    expect(screen.getByLabelText('Path stacking')).toHaveValue('dc')
    expect(screen.getByTestId('fabric-stack-summary')).toHaveTextContent('V3V3×2')
    expect(screen.getByTestId('fabric-stack-summary')).toHaveTextContent(/Spare lanes: .*local/)
    expect(screen.getByTestId('calibration-badge')).toHaveTextContent('Datasheet')
  })

  it('changes the stacking preset through the daemon', async () => {
    const be = installFakeBackend({ state: fx.forceSense() })
    be.on('PUT /api/routing/stacking', () => ({ stack_policy: {}, state: be.state }))
    render(<FabricPanel state={fx.forceSense()} onAction={run} />)
    await userEvent.selectOptions(screen.getByLabelText('Path stacking'), 'off')
    await waitFor(() => expect(be.called('PUT /api/routing/stacking')).toHaveLength(1))
    expect(be.called('PUT /api/routing/stacking')[0].body).toEqual({ preset: 'off' })
  })

  it('loads a calibration file and offers to go back to datasheet values', async () => {
    const be = installFakeBackend({ state: fx.forceSense() })
    be.on('PUT /api/calibration', () => ({ calibration: {}, state: be.state }))
    render(<FabricPanel state={fx.forceSense()} onAction={run} />)
    const table = { profile_id: 'tessera-24', board_serial: 'SN-1', switch_r_on: { CH446Q_PASS: 72 } }
    const file = new File([JSON.stringify(table)], 'cal.json', { type: 'application/json' })
    await userEvent.upload(screen.getByTestId('calibration-file'), file)
    await waitFor(() => expect(be.called('PUT /api/calibration')).toHaveLength(1))
    expect(be.called('PUT /api/calibration')[0].body).toEqual({ table })

    const measured = fx.forceSense()
    measured.calibration = { ...measured.calibration!, source: 'measured', board_serial: 'SN-1', switches: 1 }
    render(<FabricPanel state={measured} onAction={run} />)
    expect(screen.getByText('Measured · SN-1')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Use datasheet' })).toBeInTheDocument()
  })

  it('locks every control while energized', () => {
    const st = fx.forceSense()
    st.power_enabled = true
    render(<FabricPanel state={st} onAction={run} />)
    expect(screen.getByLabelText('Path stacking')).toBeDisabled()
    expect(screen.getByRole('button', { name: /Load calibration/ })).toBeDisabled()
    expect(screen.getByRole('button', { name: /Re-route from scratch/ })).toBeDisabled()
  })

  it('sets one net to a fixed number of paths, or back to Auto', async () => {
    const be = installFakeBackend({ state: fx.forceSense() })
    be.on('PUT /api/nets/V3V3/stack', () => ({ result: {}, state: be.state }))
    render(<NetPathsSelect state={fx.forceSense()} net={{ name: 'V3V3', stack: null }} onAction={run} />)
    await userEvent.selectOptions(screen.getByLabelText('Parallel paths for V3V3'), '3')
    await waitFor(() => expect(be.called('PUT /api/nets/V3V3/stack')).toHaveLength(1))
    expect(be.called('PUT /api/nets/V3V3/stack')[0].body).toEqual({ paths: 3 })
  })
})

describe('force/sense ERC finding', () => {
  it('carries its own hint (feed from the bay pad) and a one-click stack action', () => {
    const w = fx.forceSense().erc.warnings.find((x) => x.code === 'FORCE_SENSE_SHARED')!
    expect(w.fix?.options[0].id).toBe('rail_pad')
    const i = issueFromErc(w)
    expect(i.title).toBe('Current and measurement share switches')
    expect(i.hint).toMatch(/VPOS/)
    expect(i.severity).toBe('warning')
    expect(i.refs.nets).toContain('V3V3')
    expect(i.actions).toContainEqual({ id: 'stack_net', label: 'Stack V3V3 on 3 paths', arg: 'V3V3', paths: 3 })
  })
})
