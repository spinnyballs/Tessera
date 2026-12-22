/**
 * Whole-app flows: the real App, the real API client, and a fake daemon that answers with
 * responses captured from the simulated BenchBackend.
 */
import { describe, expect, it } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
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
    installFakeBackend().link.drop()
    ;(globalThis.fetch as unknown as { mockImplementation: (f: () => Promise<never>) => void }).mockImplementation(() =>
      Promise.reject(new TypeError('Failed to fetch')),
    )
    render(<App />)
    expect(await screen.findByTestId('error-banner')).toHaveTextContent('Unable to connect to BenchBackend daemon (Failed to fetch)')
    expect(pill()).toHaveTextContent('STATE UNKNOWN')
  })

  describe('when the link to the daemon drops', () => {
    it('shows an energized bench as unknown, not live and not off', async () => {
      const be = await start(fx.energized())
      expect(pill()).toHaveTextContent('ENERGIZED — RAILS LIVE')

      act(() => be.link.drop())
      expect(pill()).toHaveTextContent('STATE UNKNOWN')
      expect(pill()).not.toHaveTextContent('ENERGIZED')
      expect(screen.getByTestId('step-energize')).toHaveTextContent('unknown')
      const banner = screen.getByTestId('link-lost-banner')
      expect(banner).toHaveTextContent('Last seen: energized')
      // the bay cards stop showing currents as if they were being read
      for (const card of screen.getAllByTestId(/^bay-card-/)) expect(card).not.toHaveTextContent(/\dmA/)
    })

    it('never claims a de-energized bench is still off, and refuses to energize it', async () => {
      const be = await start(fx.ready())
      act(() => be.link.drop())
      expect(pill()).toHaveTextContent('STATE UNKNOWN')
      expect(screen.getByTestId('link-lost-banner')).toHaveTextContent('Last seen: de-energized')
      expect(screen.getByTestId('energize-btn')).toHaveTextContent('Link to the bench lost')
      await userEvent.click(screen.getByTestId('energize-btn'))
      expect(be.called('POST /api/energize')).toHaveLength(0)
    })

    it('tells the operator to cut the supply by hand only when real hardware is attached', async () => {
      const real = fx.energized()
      real.backend_mode = 'HARDWARE'
      const be = await start(real)
      act(() => be.link.drop())
      expect(screen.getByTestId('link-lost-banner')).toHaveTextContent('switch the bench supply off by hand')
      cleanup()

      const sim = await start(fx.energized())
      act(() => sim.link.drop())
      expect(screen.getByTestId('link-lost-banner')).toHaveTextContent('simulated bench')
      expect(screen.getByTestId('link-lost-banner')).not.toHaveTextContent('by hand')
    })

    it('still sends E-STOP, and shows the real state again once the daemon answers', async () => {
      const be = await start(fx.energized())
      act(() => be.link.drop())
      await userEvent.click(screen.getByTestId('estop-btn'))
      expect(be.called('POST /api/estop')).toHaveLength(1)
      expect(pill()).toHaveTextContent('STATE UNKNOWN')

      be.state = fx.estop()
      be.link.restore()
      await waitFor(() => expect(pill()).toHaveTextContent('E-STOP LATCHED'), { timeout: 4000 })
      expect(screen.queryByTestId('link-lost-banner')).toBeNull()
    })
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
      expect(btn).toHaveAttribute('aria-disabled', 'true')
      fireEvent.click(btn)
      expect(be.called('POST /api/energize')).toHaveLength(0)
      // the click explains what blocks it, one entry per ERC error, each with a suggested fix
      const dialog = await screen.findByTestId('issue-dialog')
      expect(dialog).toHaveTextContent('Energize blocked by 10 problems')
      expect(within(dialog).getAllByRole('listitem')).toHaveLength(10)
      expect(within(dialog).getByTestId('issue-finding-OVERVOLTAGE_RAIL')).toHaveTextContent(/Suggested|Lower the rail/)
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
      expect(screen.getByTestId('energize-btn')).toHaveAttribute('aria-disabled', 'true')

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

  describe('blocked actions and actionable errors', () => {
    const interlock = {
      code: 'INTERLOCK_ENERGIZED',
      title: 'Locked while the board is energized',
      message: 'Hardware interlock active: cannot call route_all() while bench is energized.',
      hint: 'De-energize the bench, make the change, then energize again.',
      refs: { bays: [], pins: [], nets: [] },
      actions: [
        { id: 'de_energize_retry', label: 'De-energize and retry' },
        { id: 'de_energize', label: 'De-energize' },
      ],
      blocking: true,
    }

    it('a refusal from the daemon opens a popup; "De-energize and retry" fixes it and runs the action again', async () => {
      const be = await start(fx.ready())
      let refuse = true
      be.on('POST /api/route', () => {
        if (refuse) throw new HttpError(409, interlock.message, interlock)
        return { state: fx.ready() }
      })
      be.on('POST /api/de-energize', () => {
        refuse = false
        return { result: {}, state: fx.ready() }
      })
      await userEvent.click(screen.getByRole('button', { name: /Route all/ }))
      const dialog = await screen.findByTestId('issue-dialog')
      expect(dialog).toHaveTextContent('Locked while the board is energized')
      expect(dialog).toHaveTextContent('You tried to route')
      expect(within(dialog).getByTestId('issue-hint')).toHaveTextContent('Suggested fix: De-energize the bench')
      expect(screen.queryByTestId('error-banner')).toBeNull()

      await userEvent.click(within(dialog).getByTestId('issue-action-de_energize_retry'))
      await waitFor(() => expect(be.called('POST /api/route')).toHaveLength(2))
      expect(be.called('POST /api/de-energize')).toHaveLength(1)
      expect(screen.queryByTestId('issue-dialog')).toBeNull()
    })

    it('a locked control explains itself instead of doing nothing', async () => {
      const be = await start(fx.energized())
      be.on('POST /api/de-energize', () => ({ result: {}, state: fx.ready() }))
      const shields = screen.getAllByRole('button', { name: /load a lab preset/ })
      await userEvent.click(shields[0])
      const dialog = await screen.findByTestId('issue-dialog')
      expect(dialog).toHaveTextContent("Can't load a lab preset while rails are live.")
      await userEvent.click(within(dialog).getByTestId('issue-action-de_energize'))
      await waitFor(() => expect(pill()).toHaveTextContent('DE-ENERGIZED'))
      expect(be.called('POST /api/de-energize')).toHaveLength(1)
      // unlocked: the shield is gone
      expect(screen.queryByRole('button', { name: /load a lab preset/ })).toBeNull()
    })

    it('Escape closes the popup', async () => {
      await start(fx.energized())
      await userEvent.click(screen.getAllByRole('button', { name: /route the board/ })[0])
      await screen.findByTestId('issue-dialog')
      await userEvent.keyboard('{Escape}')
      expect(screen.queryByTestId('issue-dialog')).toBeNull()
    })

    it('a request error shows its suggested fix and a chip that highlights the bay', async () => {
      const be = await start(fx.ready())
      be.on('POST /api/route', () => {
        throw new HttpError(400, "Bay 'A1' has no tile; seat one before renaming its pins.", {
          code: 'BAY_EMPTY',
          title: 'The bay is empty',
          message: "Bay 'A1' has no tile; seat one before renaming its pins.",
          hint: 'Seat a tile in the bay first.',
          refs: { bays: ['A1'], pins: [], nets: [] },
          actions: [],
          blocking: false,
        })
      })
      await userEvent.click(screen.getByRole('button', { name: /Route all/ }))
      const banner = await screen.findByTestId('error-banner')
      expect(banner).toHaveTextContent('The bay is empty:')
      expect(within(banner).getByTestId('error-banner-hint')).toHaveTextContent('Suggested fix: Seat a tile in the bay first.')
      await userEvent.click(within(banner).getByTestId('banner-ref-A1'))
      expect(screen.getByTestId('bay-card-A1')).toHaveAttribute('data-flash', 'true')
    })

    it('a refused Energize offers to undo the last edit', async () => {
      const be = await start(fx.ready())
      be.on('POST /api/energize', () => ({
        result: { energized: false, erc_errors: fx.ercFault().erc.errors.slice(0, 1) },
        state: fx.ready(),
      }))
      be.on('POST /api/history/undo', () => ({ undone: 'x', state: fx.empty(), design: null, history: fx.empty().history }))
      await userEvent.click(screen.getByTestId('energize-btn'))
      const dialog = await screen.findByTestId('issue-dialog')
      await userEvent.click(within(dialog).getByTestId('issue-action-undo'))
      await waitFor(() => expect(be.called('POST /api/history/undo')).toHaveLength(1))
    })

    it('Energize refused by the daemon lists each problem; Show jumps to it on the board', async () => {
      const be = await start(fx.ready())
      const errors = fx.ercFault().erc.errors
      be.on('POST /api/energize', () => ({
        result: { energized: false, erc_passed: false, erc_errors: errors, failed_nets: [] },
        state: fx.ready(),
      }))
      await userEvent.click(screen.getByTestId('energize-btn'))
      const dialog = await screen.findByTestId('issue-dialog')
      expect(dialog).toHaveTextContent('Energize blocked by 10 problems')
      const finding = within(dialog).getAllByTestId('issue-finding-PIN_OVERVOLTAGE')[0]
      expect(finding).toHaveTextContent('Net swings past a pin rating')
      await userEvent.click(within(finding).getByRole('button', { name: 'D0.P1' }))
      expect(screen.queryByTestId('issue-dialog')).toBeNull()
      expect(document.querySelector('[data-pin="D0.P1"]')).toHaveAttribute('data-flash', 'true')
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

    it('reads a KiCad netlist, waits for the user to confirm it, then makes tiles and warns about skipped parts', async () => {
      const be = await start(fx.empty())
      const read = fx.designRead()
      be.on('POST /api/design/import', () => ({ design: read }))
      be.on('POST /api/design/confirm', (body: { confirmed: boolean }) => ({
        design: { ...read, stage: body.confirmed ? 'confirmed' : 'read' },
      }))
      be.on('POST /api/design/tiles', () => ({ design: fx.designTiles() }))
      be.on('POST /api/design/settings', () => ({ design: fx.designTiles() }))

      await userEvent.click(screen.getByTestId('import-btn'))
      const wizard = await screen.findByTestId('import-wizard')
      await userEvent.upload(within(wizard).getByTestId('import-file'), new File(['(export)'], 'sensor_node.net'))

      // step 1: the netlist only, no tiles and no way to place yet
      const pane = await within(wizard).findByTestId('import-design')
      expect(pane).toHaveAttribute('data-stage', 'read')
      expect(within(wizard).getByTestId('import-netlist')).toHaveTextContent('W25Q16JVSSIQ')
      expect(within(wizard).queryByTestId('import-mapping')).toBeNull()
      expect(within(wizard).queryByTestId('import-place')).toBeNull()
      expect(be.called('POST /api/design/tiles')).toHaveLength(0)

      // step 2: confirmed, then Make tiles
      await userEvent.click(within(wizard).getByTestId('import-confirm'))
      expect(be.called('POST /api/design/confirm')[0].body).toEqual({ confirmed: true })
      await waitFor(() => expect(within(wizard).getByTestId('import-design')).toHaveAttribute('data-stage', 'confirmed'))
      await userEvent.click(within(wizard).getByTestId('import-make-tiles'))

      // step 3: tiles made; the flash chip and the bare RP2040 are skipped with a warning
      await waitFor(() => expect(within(wizard).getByTestId('import-design')).toHaveAttribute('data-stage', 'tiled'))
      const skipped = within(wizard).getByTestId('import-skipped')
      expect(skipped).toHaveTextContent('2 parts have no tile in the library')
      expect(skipped).toHaveTextContent('XU4')
      expect(within(wizard).getByTestId('import-mapping')).toBeInTheDocument()
      expect(within(wizard).getByTestId('import-place')).toBeEnabled()

      // the RP2040's module substitute is only used when the user says so
      await userEvent.click(within(wizard).getByTestId('import-accept-XU1'))
      expect(be.called('POST /api/design/settings')[0].body).toEqual({ overrides: { XU1: 'TILE' } })
    })

    it('the Design tab sends an unfinished import back to the wizard', async () => {
      await start(fx.empty(), fx.designRead())
      await userEvent.click(screen.getByRole('tab', { name: /design/i }))
      expect(await screen.findByTestId('design-not-tiled')).toHaveTextContent('waiting for your check')
      await userEvent.click(screen.getByTestId('design-continue-import'))
      const wizard = await screen.findByTestId('import-wizard')
      expect(within(wizard).getByTestId('import-design')).toHaveAttribute('data-stage', 'read')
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
        routing: {
          success: false,
          failed: [
            ['VFAN2', 'no free ABUS'],
            ['TACH1', 'no free OD_BUS'],
          ],
          routed: 40,
        },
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
      be.on('POST /api/design/subcct/*', () => ({
        state: { ...fx.ready(), active_design: 'dual_fan_demo · S1' },
        design: fx.designPartitioned(),
      }))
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
