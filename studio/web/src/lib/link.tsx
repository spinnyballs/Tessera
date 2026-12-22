/**
 * Is the daemon's event stream up? While it is down, the last snapshot is history: the bench may have
 * been powered up or down since. Anything that shows power, voltage or current as a present fact has to
 * ask here first and show "unknown" instead. Edits stay locked on the last word we had (lib/lock).
 */
import { createContext, useContext, type ReactNode } from 'react'

const LinkContext = createContext(true)

export function LinkProvider({ up, children }: { up: boolean; children: ReactNode }) {
  return <LinkContext.Provider value={up}>{children}</LinkContext.Provider>
}

export function useLinkUp(): boolean {
  return useContext(LinkContext)
}
