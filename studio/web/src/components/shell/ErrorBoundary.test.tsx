import { describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { PanelBoundary, RootBoundary } from './ErrorBoundary'
import { installFakeBackend } from '../../test/fakeBackend'
import { fx } from '../../test/fixtures'

function Boom(): never {
  throw new Error('unexpected snapshot field')
}

describe('error boundaries (audit FE-02)', () => {
  it('a crashing panel shows its own message and leaves the rest of the page alone', () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    render(
      <div>
        <button type="button">E-STOP</button>
        <PanelBoundary name="Floorplan">
          <Boom />
        </PanelBoundary>
      </div>,
    )
    expect(screen.getByTestId('panel-crash')).toHaveTextContent('The Floorplan panel crashed')
    expect(screen.getByTestId('panel-crash')).toHaveTextContent('unexpected snapshot field')
    expect(screen.getByRole('button', { name: 'E-STOP' })).toBeInTheDocument()
  })

  it('a new resetKey gives the panel another try', () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const { rerender } = render(
      <PanelBoundary name="Design" resetKey="design">
        <Boom />
      </PanelBoundary>,
    )
    expect(screen.getByTestId('panel-crash')).toBeInTheDocument()
    rerender(
      <PanelBoundary name="Floorplan" resetKey="floorplan">
        <div>fine</div>
      </PanelBoundary>,
    )
    expect(screen.getByText('fine')).toBeInTheDocument()
  })

  it('if the whole app crashes, an E-STOP button still reaches the daemon', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const be = installFakeBackend({ state: fx.ready() })
    render(
      <RootBoundary>
        <Boom />
      </RootBoundary>,
    )
    expect(screen.getByTestId('app-crash')).toBeInTheDocument()
    await userEvent.click(screen.getByTestId('estop-btn'))
    await waitFor(() => expect(be.called('POST /api/estop')).toHaveLength(1))
    expect(await screen.findByText('E-STOP latched: rails are off.')).toBeInTheDocument()
  })
})
