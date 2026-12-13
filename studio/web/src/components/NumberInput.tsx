import { useState, type InputHTMLAttributes } from 'react'

type NativeProps = Omit<InputHTMLAttributes<HTMLInputElement>, 'type' | 'value' | 'defaultValue' | 'onChange'>

export interface NumberInputProps extends NativeProps {
  value: number
  onChange: (value: number) => void
}

/** Parse what the user typed; null while the text is empty or half-typed ("", "-", ".", "1e"). */
export function parseNumberDraft(text: string): number | null {
  const t = text.trim()
  if (t === '') return null
  const n = Number(t)
  return Number.isFinite(n) ? n : null
}

/**
 * A number field that may be empty while you edit it. A plain controlled `<input type="number">`
 * bound to `Number(e.target.value)` snaps to 0 the moment you delete the last digit, and the 0 then
 * sticks in front of whatever you type next. Here the text is kept as typed: every parseable value is
 * passed to `onChange` straight away, and on blur an empty or invalid field goes back to the last
 * good value.
 */
export function NumberInput({ value, onChange, onBlur, ...rest }: NumberInputProps) {
  const [text, setText] = useState(() => String(value))

  // Follow outside changes (a slider, a reset, a loaded project) without fighting the user's typing.
  // Adjusted during render rather than in an effect, so there is no extra commit with stale text.
  const [seen, setSeen] = useState(value)
  if (!Object.is(seen, value)) {
    setSeen(value)
    if (parseNumberDraft(text) !== value) setText(String(value))
  }

  return (
    <input
      {...rest}
      type="number"
      value={text}
      onChange={(e) => {
        setText(e.target.value)
        const n = parseNumberDraft(e.target.value)
        if (n !== null && n !== value) onChange(n)
      }}
      onBlur={(e) => {
        if (parseNumberDraft(text) === null) setText(String(value))
        onBlur?.(e)
      }}
    />
  )
}
