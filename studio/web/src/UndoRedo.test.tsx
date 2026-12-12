/**
 * Undo / redo: toolbar buttons, Ctrl+Z / Ctrl+Y / Ctrl+Shift+Z, history list, and what happens
 * when the daemon refuses a step (bench energized).
 */
import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import App from './App'
import { fx } from './test/fixtures'
import { HttpError, installFakeBackend, type FakeBackend } from './test/fakeBackend'
import type { BoardStateSnapshot, HistoryInfo } from './types/bench'

const step = (label: string, live_ok = false) => ({ label, domains: ['board'], live_ok, at: '2026-12-12T00:00:00+00:00' })

function withHistory(state: BoardStateSnapshot, h: Partial<HistoryInfo>): BoardStateSnapshot {
  state.history = {
    can_undo: false,
    can_redo: false,
    undo: [],
    redo: [],
    undo_count: 0,
    redo_count: 0,
    undo_blocked: null,
    redo_blocked: null,
    grouping: null,
    not_undoable: 'Energize, de-energize and E-STOP are not undoable; nor are simulations and instrument runs.',
    ...h,
  }
  state.history.undo_count ||= state.history.undo.length
  state.history.redo_count ||= state.history.redo.length
  state.history.can_undo ||= state.history.undo.length > 0
  state.history.can_redo ||= state.history.redo.length > 0
  return state
}

async function start(state: BoardStateSnapshot): Promise<FakeBackend> {
  const be = installFakeBackend({ state })
  render(<App />)
  await screen.findByTestId('transport-bar')
  await screen.findAllByTestId(/^bay-card-/)
  return be
}

/** A daemon whose undo/redo answer with the given states. */
function answer(be: FakeBackend, undoTo: BoardStateSnapshot, redoTo?: BoardStateSnapshot) {
  be.on('POST /api/history/undo', () => ({ undone: 'x', state: undoTo, design: null, history: undoTo.history }))
  if (redoTo) be.on('POST /api/history/redo', () => ({ redone: 'x', state: redoTo, design: null, history: redoTo.history }))
}

describe('undo and redo', () => {
  it('the daemon’s own history fixture is what the toolbar reads', () => {
    const h = fx.ready().history!
    expect(h.can_undo).toBe(true)
    expect(h.undo[0].label).toMatch(/^Load preset/)
    expect(fx.energized().history!.undo_blocked).toMatch(/energized/)
  })

  it('shows what Undo and Redo will do, and disables them when there is nothing to step', async () => {
    await start(withHistory(fx.empty(), {}))
    expect(screen.getByTestId('undo-btn')).toBeDisabled()
    expect(screen.getByTestId('redo-btn')).toBeDisabled()
    expect(screen.getByTestId('undo-btn')).toHaveAttribute('title', expect.stringMatching(/Nothing to undo/))
  })

  it('Undo button reverts the last edit and Redo puts it back', async () => {
    const after = withHistory(fx.ready(), { undo: [step('Place OPA172_OPAMP in A0')] })
    const before = withHistory(fx.empty(), { redo: [step('Place OPA172_OPAMP in A0')] })
    const be = await start(after)
    answer(be, before, after)

    const undo = screen.getByTestId('undo-btn')
    expect(undo).toHaveAttribute('title', 'Undo: Place OPA172_OPAMP in A0 (Ctrl+Z)')
    await userEvent.click(undo)
    expect(be.called('POST /api/history/undo')).toHaveLength(1)
    await waitFor(() => expect(screen.getByTestId('redo-btn')).toBeEnabled())
    expect(screen.getByTestId('undo-btn')).toBeDisabled()
    expect(be.called('GET /api/catalog').length).toBeGreaterThanOrEqual(2) // refreshed after the step

    await userEvent.click(screen.getByTestId('redo-btn'))
    expect(be.called('POST /api/history/redo')).toHaveLength(1)
    await waitFor(() => expect(screen.getByTestId('undo-btn')).toBeEnabled())
  })

  it('Ctrl+Z undoes, Ctrl+Y and Ctrl+Shift+Z redo', async () => {
    const both = withHistory(fx.ready(), { undo: [step('Set A0.VPOS to 12 V')], redo: [step('Delete net AMP_IN')] })
    const be = await start(both)
    answer(be, both, both)
    await userEvent.keyboard('{Control>}z{/Control}')
    await waitFor(() => expect(be.called('POST /api/history/undo')).toHaveLength(1))
    await userEvent.keyboard('{Control>}y{/Control}')
    await waitFor(() => expect(be.called('POST /api/history/redo')).toHaveLength(1))
    await userEvent.keyboard('{Control>}{Shift>}Z{/Shift}{/Control}')
    await waitFor(() => expect(be.called('POST /api/history/redo')).toHaveLength(2))
    expect(be.called('POST /api/history/undo')).toHaveLength(1)
  })

  it('leaves Ctrl+Z to a text field you are typing in', async () => {
    const be = await start(withHistory(fx.ready(), { undo: [step('Place OPA172_OPAMP in A0')] }))
    const field = document.createElement('input')
    document.body.appendChild(field)
    field.focus()
    await userEvent.keyboard('{Control>}z{/Control}')
    expect(be.called('POST /api/history/undo')).toHaveLength(0)
    field.remove()
  })

  it('when energized, Undo shows a lock and pressing it explains why nothing changed', async () => {
    const reason = 'Can’t undo “Load preset” while the bench is energized. De-energize first, then undo.'
    const be = await start(withHistory(fx.energized(), { undo: [step('Load preset')], undo_blocked: reason }))
    be.on('POST /api/history/undo', () => {
      throw new HttpError(409, `Hardware interlock active: ${reason}`)
    })
    const undo = screen.getByTestId('undo-btn')
    expect(undo).toBeEnabled() // pressable, so the reason is never silent
    expect(undo).toHaveAttribute('title', reason)
    await userEvent.click(undo)
    expect(await screen.findByTestId('error-banner')).toHaveTextContent('De-energize first, then undo')
  })

  it('the history list names each step, steps several at once, and says what is not undoable', async () => {
    const st = withHistory(fx.ready(), {
      undo: [step('Delete net AMP_IN'), step('Set A0.VPOS to 12 V'), step('Rename pins on A0', true)],
      undo_count: 12,
    })
    const be = await start(st)
    answer(be, st)
    await userEvent.click(screen.getByTestId('history-menu-btn'))
    const menu = screen.getByTestId('history-menu')
    expect(within(menu).getByText('Delete net AMP_IN')).toBeInTheDocument()
    expect(within(menu).getByText('ok while live')).toBeInTheDocument()
    expect(within(menu).getByText('…and 9 older')).toBeInTheDocument()
    expect(within(menu).getByTestId('not-undoable')).toHaveTextContent(/Energize, de-energize and E-STOP are not undoable/)

    fireEvent.click(within(menu).getByText('Set A0.VPOS to 12 V'))
    await waitFor(() => expect(be.called('POST /api/history/undo')).toHaveLength(2))
    expect(screen.queryByTestId('history-menu')).toBeNull()
  })
})
