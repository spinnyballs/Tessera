/**
 * Whole-app flows: the real App, the real API client, and a fake daemon that answers with
 * responses captured from the simulated BenchBackend.
 */
import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import App from './App'
import { fx } from './test/fixtures'
import { HttpError, installFakeBackend, type FakeBackend } from './test/fakeBackend'
import dualFanDeck from '../../../docs/designs/dual-fan-demo/dual_fan_demo.cir?raw'
import type { BoardStateSnapshot } from './types/bench'
import type { DesignView } from './types/design'

async function start(state: BoardStateSnapshot, design: DesignView | null = null): Promise<FakeBackend> {
  const be = installFakeBackend({ state, design })
  render(<App />)
  await screen.findByTestId('transport-bar')
  await screen.findAllByTestId(/^bay-card-/)
  return be
}

const pill = () => screen.getByTestId('system-status-pill')

describe('Studio app', () => {
  it('connects to the daemon and shows the 24-bay floorplan, de-energized', async () => {
    const be = await start(fx.empty())
    expect(be.called('GET /api/catalog')).toHaveLength(1)
    expect(screen.getAllByTestId(/^bay-card-/)).toHaveLength(24)
    expect(pill()).toHaveTextContent('DE-ENERGIZED')
    expect(screen.getByTestId('energize-btn')).toHaveTextContent('Place a tile first')
  })

  it('says so when the daemon is not running', async () => {
    installFakeBackend()
    ;(globalThis.fetch as unknown as { mockImplementation: (f: () => Promise<never>) => void }).mockImplementation(() =>
      Promise.reject(new TypeError('Failed to fetch')),
    )
    render(<App />)
    expect(await screen.findByTestId('error-banner')).toHaveTextContent('Unable to connect to BenchBackend daemon (Failed to fetch)')
  })

  describe('safety and ENERGIZE gating', () => {
    it('energizes a clean bench, then locks the board until de-energized', async () => {
      const be = await start(fx.ready())
      be.on('POST /api/energize', () => ({ result: { energized: true }, state: fx.energized() }))
      be.on('POST /api/de-energize', () => ({ result: {}, state: fx.ready() }))

      await userEvent.click(screen.getByTestId('energize-btn'))
      expect(be.called('POST /api/energize')).toHaveLength(1)
      await waitFor(() => expect(pill()).toHaveTextContent('ENERGIZED — RAILS LIVE'))
      expect(screen.queryByTitle(/^Remove tile from/)).toBeNull()

      await userEvent.click(screen.getByTestId('de-energize-btn'))
      await waitFor(() => expect(pill()).toHaveTextContent('DE-ENERGIZED'))
      expect(screen.getAllByTitle(/^Remove tile from/).length).toBeGreaterThan(0)
    })

    it('never sends Energize while ERC has errors', async () => {
      const be = await start(fx.ercFault())
      expect(pill()).toHaveTextContent(/ERC BLOCKED\s*· 10 ERRORS/)
      const btn = screen.getByTestId('energize-btn')
      expect(btn).toBeDisabled()
      fireEvent.click(btn)
      expect(be.called('POST /api/energize')).toHaveLength(0)
    })

    it('shows the daemon’s reason when it refuses to energize', async () => {
      const be = await start(fx.ready())
      be.on('POST /api/energize', () => {
        throw new HttpError(409, 'PROJECT_TILE_UNREGISTERED: XINA is not registered')
      })
      await userEvent.click(screen.getByTestId('energize-btn'))
      expect(await screen.findByTestId('error-banner')).toHaveTextContent('PROJECT_TILE_UNREGISTERED: XINA is not registered')
      expect(pill()).toHaveTextContent('DE-ENERGIZED')
    })

    it('Shift+Esc fires the E-STOP from anywhere, even while typing in a field', async () => {
      const be = await start(fx.energized())
      be.on('POST /api/estop', () => ({ result: {}, state: fx.estop() }))
      be.on('POST /api/estop/clear', () => ({ state: fx.ready() }))
      const field = document.createElement('input')
      field.addEventListener('keydown', (e) => e.stopPropagation()) // a widget that swallows keys
      document.body.appendChild(field)
      field.focus()
      await userEvent.keyboard('{Shift>}{Escape}{/Shift}')
      expect(be.called('POST /api/estop')).toEqual([{ method: 'POST', path: '/api/estop', body: { reason: 'operator_estop' } }])
      await waitFor(() => expect(pill()).toHaveTextContent('E-STOP LATCHED'))
      expect(screen.getByTestId('energize-btn')).toBeDisabled()

      await userEvent.click(screen.getByTestId('clear-estop-btn'))
      await waitFor(() => expect(pill()).toHaveTextContent('DE-ENERGIZED'))
      field.remove()
    })

    it('the E-STOP button works even while another action is running', async () => {
      const be = await start(fx.ready())
      let release!: () => void
      be.on('POST /api/route', () => new Promise((r) => (release = () => r({ state: fx.ready() }))))
      be.on('POST /api/estop', () => ({ result: {}, state: fx.estop() }))
      await userEvent.click(screen.getByRole('button', { name: /Route all/ }))
      expect(screen.getByTestId('energize-btn')).toBeDisabled() // busy
      await userEvent.click(screen.getByTestId('estop-btn'))
      expect(be.called('POST /api/estop')).toHaveLength(1)
      release()
    })
  })

  describe('design import pipeline', () => {
    it('imports the dual-fan SPICE deck, then opens it in the Design tab', async () => {
      const be = await start(fx.empty())
      be.on('POST /api/design/import', () => ({ design: fx.designImported() }))

      await userEvent.click(screen.getByTestId('import-btn'))
      const wizard = await screen.findByTestId('import-wizard')
      const file = new File([dualFanDeck], 'dual_fan_demo.cir', { type: 'text/plain' })
      await userEvent.upload(within(wizard).getByTestId('import-file'), file)

      await within(wizard).findByTestId('import-design')
      const [req] = be.called('POST /api/design/import')
      expect(req.body).toEqual({ main: 'dual_fan_demo.cir', files: { 'dual_fan_demo.cir': dualFanDeck }, kind: 'spice' })

      await userEvent.click(within(wizard).getByTestId('import-open-design'))
      expect(screen.queryByTestId('import-wizard')).toBeNull()
      expect(await screen.findByTestId('design-name')).toHaveTextContent('dual_fan_demo')
      expect(screen.getByTestId('project-tiles')).toBeInTheDocument()
    })

    it('shows the import error from the daemon in the wizard', async () => {
      const be = await start(fx.empty())
      be.on('POST /api/design/import', () => {
        throw new HttpError(400, 'Line 12: unknown element "Q9"')
      })
      await userEvent.click(screen.getByTestId('import-btn'))
      const wizard = await screen.findByTestId('import-wizard')
      await userEvent.upload(within(wizard).getByTestId('import-file'), new File(['Q9 a b c'], 'bad.cir'))
      expect(await within(wizard).findByText(/unknown element "Q9"/)).toBeInTheDocument()
    })

    it('Escape closes the wizard but Shift+Escape is still the E-STOP', async () => {
      const be = await start(fx.empty())
      await userEvent.click(screen.getByTestId('import-btn'))
      await screen.findByTestId('import-wizard')
      await userEvent.keyboard('{Shift>}{Escape}{/Shift}')
      expect(be.called('POST /api/estop')).toHaveLength(1)
      expect(screen.getByTestId('import-wizard')).toBeInTheDocument()
      await userEvent.keyboard('{Escape}')
      expect(screen.queryByTestId('import-wizard')).toBeNull()
    })

    it('places the whole design and reports nets that did not route', async () => {
      const be = await start(fx.empty(), fx.designImported())
      be.on('POST /api/design/place', () => ({
        placement: {},
        routing: { success: false, failed: [['VFAN2', 'no free ABUS'], ['TACH1', 'no free OD_BUS']], routed: 40 },
        state: fx.ready(),
        design: fx.designImported(),
      }))
      await userEvent.click(screen.getByRole('tab', { name: /Design/ }))
      await userEvent.click(await screen.findByTestId('design-place'))
      expect(be.called('POST /api/design/place')[0].body).toEqual({ refs: null, apply: true })
      expect(await screen.findByTestId('error-banner')).toHaveTextContent('Placed, but 2 net(s) did not route: VFAN2, TACH1')
    })

    it('splits into Sub-CCTs and loads S1 on the board', async () => {
      const be = await start(fx.empty(), fx.designImported())
      be.on('POST /api/design/partition', () => ({ design: fx.designPartitioned() }))
      be.on('POST /api/design/subcct/*', () => ({ state: { ...fx.ready(), active_design: 'dual_fan_demo · S1' }, design: fx.designPartitioned() }))
      await userEvent.click(screen.getByRole('tab', { name: /Design/ }))
      await userEvent.click(await screen.findByRole('button', { name: 'Split into Sub-CCTs' }))
      expect(be.called('POST /api/design/partition')[0].body).toMatchObject({ assign: null, verify: true })
      await userEvent.click(await screen.findByTestId('subcct-1-load'))
      expect(be.called('POST /api/design/subcct/1/load')).toHaveLength(1)
      // loading a Sub-CCT switches to the floorplan, with S1 marked in the stepper
      const stepper = await screen.findByTestId('subcct-stepper')
      expect(within(stepper).getByRole('button', { name: 'S1' }).className).toMatch(/border-signal-500/)
    })

    it('registers a project tile through the daemon and refreshes the tile library', async () => {
      const be = await start(fx.empty(), fx.designPartitioned())
      be.on('POST /api/design/project-tiles', () => ({ record: {}, design: fx.designMismatch() }))
      await userEvent.click(screen.getByRole('tab', { name: /Design/ }))
      await userEvent.click(await screen.findByTestId('project-tile-register-XINA'))
      await userEvent.type(screen.getByLabelText('Built value of XINA.RG'), '330')
      await userEvent.type(screen.getByLabelText('Height of the XINA project tile'), '12')
      await userEvent.click(screen.getByTestId('project-tile-submit-XINA'))
      await waitFor(() => expect(be.called('POST /api/design/project-tiles')).toHaveLength(1))
      expect(be.called('POST /api/design/project-tiles')[0].body).toEqual({
        group: 'XINA',
        values: { 'XINA.RG': 330 },
        height_mm: 12,
        board: 'preset_cell',
      })
      expect(await screen.findByTestId('project-tile-problems-XINA')).toHaveTextContent('XINA.RG was built as 330')
      expect(be.called('GET /api/catalog')).toHaveLength(2)
    })
  })
})
