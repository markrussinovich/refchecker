import { renderHook } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'

// Only the socket is replaced. Events go through the real history store.
const socket = vi.hoisted(() => ({ onMessage: null }))

vi.mock('../utils/api', () => ({
  createPresenceWebSocket: (_roomId, handlers) => {
    socket.onMessage = handlers.onMessage
    return { close: vi.fn() }
  },
}))

vi.mock('../stores/useAuthStore', () => {
  const auth = { user: { id: 2 }, authRequired: true }
  return { useAuthStore: () => auth }
})

import { useHistoryStore } from '../stores/useHistoryStore'
import { usePresence } from './usePresence'

beforeEach(() => {
  const check = { id: 99, batch_id: '7', total_refs: 2, results: [] }
  useHistoryStore.setState({ history: [check], selectedCheckId: 99, selectedCheck: check })
})

it('shows a teammate source suggestions that arrive after the reference result', () => {
  renderHook(() => usePresence('batch-7'))
  const result = { type: 'reference_result', check_id: 99, index: 2, status: 'unverified', title: 'A missing paper' }
  const source_suggestions = [{ title: 'A missing paper', url: 'https://example.org/paper', provider: 'nimble' }]
  socket.onMessage(result)
  socket.onMessage({ type: 'source_suggestions', check_id: 99, index: 2, source_suggestions })
  socket.onMessage(result) // A repeated result must not remove them.

  const { history, selectedCheck } = useHistoryStore.getState()
  for (const check of [history[0], selectedCheck]) {
    expect(check.results[1]).toMatchObject({ status: 'unverified', title: 'A missing paper', source_suggestions })
    expect(check.results[0].source_suggestions).toBeUndefined()
  }
})
