import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { NumberInput, parseNumberDraft } from './NumberInput'

function Harness({ initial, spy }: { initial: number; spy: (v: number) => void }) {
  const [v, setV] = useState(initial)
  return (
    <>
      <NumberInput
        aria-label="volts"
        value={v}
        onChange={(n) => {
          spy(n)
          setV(n)
        }}
      />
      <button type="button" onClick={() => setV(7.5)}>
        outside
      </button>
      <span data-testid="value">{v}</span>
    </>
  )
}

describe('NumberInput', () => {
  it('parses only complete numbers', () => {
    expect(parseNumberDraft('')).toBeNull()
    expect(parseNumberDraft('  ')).toBeNull()
    expect(parseNumberDraft('-')).toBeNull()
    expect(parseNumberDraft('3.3')).toBe(3.3)
    expect(parseNumberDraft('-5')).toBe(-5)
  })

  it('stays empty when the old value is deleted, so a new value has no leading 0', async () => {
    const spy = vi.fn()
    render(<Harness initial={5} spy={spy} />)
    const input = screen.getByLabelText<HTMLInputElement>('volts')
    await userEvent.clear(input)
    expect(input.value).toBe('')
    expect(spy).not.toHaveBeenCalledWith(0)
    await userEvent.type(input, '12')
    expect(input.value).toBe('12')
    expect(screen.getByTestId('value').textContent).toBe('12')
  })

  it('goes back to the last good value when left empty', async () => {
    render(<Harness initial={3.3} spy={vi.fn()} />)
    const input = screen.getByLabelText<HTMLInputElement>('volts')
    await userEvent.clear(input)
    await userEvent.tab()
    expect(input.value).toBe('3.3')
    expect(screen.getByTestId('value').textContent).toBe('3.3')
  })

  it('follows a value changed elsewhere (slider, reset)', async () => {
    render(<Harness initial={1} spy={vi.fn()} />)
    await userEvent.click(screen.getByText('outside'))
    expect(screen.getByLabelText<HTMLInputElement>('volts').value).toBe('7.5')
  })
})
