import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  addConfig: vi.fn(),
  updateConfig: vi.fn(),
  multiuser: false,
  validateLLMConfig: vi.fn(),
  configs: [],
  hasKey: vi.fn(),
  getKey: vi.fn(),
  setKey: vi.fn(),
  getChatGPTStatus: vi.fn(),
  listLLMModels: vi.fn(),
}))

vi.mock('../../stores/useConfigStore', () => ({
  useConfigStore: () => ({
    addConfig: mocks.addConfig,
    updateConfig: mocks.updateConfig,
    configs: mocks.configs,
    selectConfig: vi.fn(),
    selectHallucinationConfig: vi.fn(),
  }),
}))

vi.mock('../../stores/useAuthStore', () => ({
  useAuthStore: (selector) => selector({ multiuser: mocks.multiuser }),
}))

vi.mock('../../stores/useKeyStore', () => {
  const useKeyStore = () => ({})
  useKeyStore.getState = () => ({ setKey: mocks.setKey, getKey: mocks.getKey, hasKey: mocks.hasKey })
  return { useKeyStore }
})

vi.mock('../../utils/api', () => ({
  validateLLMConfig: mocks.validateLLMConfig,
  listLLMModels: mocks.listLLMModels,
  getChatGPTStatus: mocks.getChatGPTStatus,
  startChatGPTAuth: vi.fn(),
  disconnectChatGPT: vi.fn(),
}))

vi.mock('../../utils/logger', () => ({
  logger: { info: vi.fn(), warn: vi.fn(), error: vi.fn(), debug: vi.fn() },
}))

import LLMConfigModal from './LLMConfigModal'

describe('LLMConfigModal', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.multiuser = false
    mocks.configs = []
    mocks.hasKey.mockReturnValue(false)
    mocks.getKey.mockReturnValue(null)
    mocks.validateLLMConfig.mockResolvedValue({ data: { valid: true } })
    mocks.getChatGPTStatus.mockResolvedValue({ data: { connected: false } })
    mocks.listLLMModels.mockResolvedValue({
      data: { source: 'live', models: ['gpt-6.1-sol', 'gpt-6-astra', 'gpt-6-luna'] },
    })
    mocks.addConfig.mockResolvedValue({ id: 9, provider: 'anthropic', model: 'claude-sonnet-4-6' })
  })

  it('shows single-user help text when not in multiuser mode', () => {
    mocks.multiuser = false
    render(<LLMConfigModal isOpen={true} onClose={vi.fn()} />)

    expect(screen.getByText('Stored encrypted in the local RefChecker database and never shown again.')).toBeTruthy()
    expect(screen.queryByText(/never saved on the server/)).toBeNull()
  })

  it('shows browser-only storage help text in multiuser mode', () => {
    mocks.multiuser = true
    render(<LLMConfigModal isOpen={true} onClose={vi.fn()} />)

    expect(screen.getByText('Retrieved from this encrypted browser cache for the local web interface and not stored in the local database or on the server.')).toBeTruthy()
    expect(screen.queryByText('Stored encrypted in the local RefChecker database and never shown again.')).toBeNull()
    expect(screen.queryByRole('option', { name: 'ChatGPT account' })).toBeNull()
  })

  it('offers the stable Gemini model by default for a new Google configuration', () => {
    render(<LLMConfigModal isOpen={true} onClose={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('Provider'), {
      target: { value: 'google' },
    })

    expect(screen.getByPlaceholderText('gemini-3.1-flash-lite')).toBeTruthy()
  })

  it('creates hallucination configs without selecting them for extraction', async () => {
    render(<LLMConfigModal isOpen={true} onClose={vi.fn()} selectionMode="hallucination" />)

    fireEvent.change(screen.getByLabelText(/API Key/i), {
      target: { value: 'test-key' },
    })
    fireEvent.click(screen.getByRole('button', { name: /Add Configuration/i }))

    await waitFor(() => {
      expect(mocks.addConfig).toHaveBeenCalledWith(
        expect.objectContaining({ provider: 'anthropic' }),
        { selectFor: 'hallucination' },
      )
    })
  })

  it('allows server environment keys to satisfy validation in multiuser mode', async () => {
    mocks.multiuser = true
    mocks.configs = [{
      id: 'env:anthropic',
      provider: 'anthropic',
      model: 'claude-sonnet-4-6',
      has_key: true,
      key_source: 'environment',
      env_key_available: true,
    }]

    render(<LLMConfigModal isOpen={true} onClose={vi.fn()} />)
    expect(screen.getByText('Using the server environment key by default. Enter a key here to override it for this browser.')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: /Test connection/i }))

    await waitFor(() => {
      expect(mocks.validateLLMConfig).toHaveBeenCalledWith(expect.objectContaining({
        provider: 'anthropic',
        api_key: undefined,
      }))
    })
  })

  it('offers ChatGPT account login without asking for an API key', async () => {
    render(<LLMConfigModal isOpen={true} onClose={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('Provider'), {
      target: { value: 'chatgpt' },
    })

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Continue with ChatGPT' })).toBeTruthy()
    })
    expect(screen.queryByLabelText(/API Key/i)).toBeNull()
    expect(screen.getByText(/No API key is shared/)).toBeTruthy()
  })

  it('renders the complete live ChatGPT model catalog as a select', async () => {
    mocks.getChatGPTStatus.mockResolvedValue({
      data: { connected: true, email: 'person@example.com' },
    })
    render(<LLMConfigModal isOpen={true} onClose={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('Provider'), {
      target: { value: 'chatgpt' },
    })
    await waitFor(() => expect(screen.getByText('ChatGPT connected')).toBeTruthy())

    fireEvent.click(screen.getByRole('button', { name: 'Fetch' }))

    await waitFor(() => {
      expect(screen.getByRole('option', { name: 'gpt-6.1-sol' })).toBeTruthy()
      expect(screen.getByRole('option', { name: 'gpt-6-astra' })).toBeTruthy()
      expect(screen.getByRole('option', { name: 'gpt-6-luna' })).toBeTruthy()
    })
    expect(screen.getByText('Live list from your ChatGPT account (3 models).')).toBeTruthy()
  })

  it('saves a LiteLLM config without an API key and validates it first', async () => {
    mocks.addConfig.mockResolvedValue({ id: 10, provider: 'litellm', model: 'bedrock/us.anthropic.claude-sonnet-4-6-v1:0' })
    render(<LLMConfigModal isOpen={true} onClose={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('Provider'), {
      target: { value: 'litellm' },
    })

    expect(screen.getByText(/Leave blank to use the provider's own environment variables/)).toBeTruthy()
    expect(screen.getByLabelText(/Endpoint URL/i)).toBeTruthy()
    fireEvent.change(screen.getByLabelText(/^Model/), {
      target: { value: 'bedrock/us.anthropic.claude-sonnet-4-6-v1:0' },
    })
    fireEvent.click(screen.getByRole('button', { name: /Add Configuration/i }))

    await waitFor(() => {
      expect(mocks.validateLLMConfig).toHaveBeenCalledWith(expect.objectContaining({
        provider: 'litellm',
        model: 'bedrock/us.anthropic.claude-sonnet-4-6-v1:0',
        api_key: null,
      }))
      expect(mocks.addConfig).toHaveBeenCalledWith(
        expect.not.objectContaining({ api_key: expect.anything() }),
        expect.anything(),
      )
    })
  })

  it('hides LiteLLM in multiuser mode', () => {
    mocks.multiuser = true
    render(<LLMConfigModal isOpen={true} onClose={vi.fn()} />)

    expect(screen.queryByRole('option', { name: 'LiteLLM (Local)' })).toBeNull()
  })

  it('does not reuse another LiteLLM model key when the key is blank', async () => {
    mocks.configs = [{ id: 9, provider: 'litellm', model: 'openai/gpt-4.1', has_key: true }]
    mocks.getKey.mockImplementation(key => (
      key === 'litellm' || key === 'llm:9' ? 'other-vendor-key' : null
    ))
    mocks.hasKey.mockReturnValue(true)
    render(<LLMConfigModal isOpen={true} onClose={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('Provider'), { target: { value: 'litellm' } })
    fireEvent.click(screen.getByRole('button', { name: /Test connection/i }))

    await waitFor(() => {
      expect(mocks.validateLLMConfig).toHaveBeenCalledWith(expect.objectContaining({
        provider: 'litellm', api_key: undefined,
      }))
    })
    fireEvent.click(screen.getByRole('button', { name: /Add Configuration/i }))

    await waitFor(() => {
      expect(mocks.addConfig).toHaveBeenCalledWith(
        expect.not.objectContaining({ api_key: expect.anything() }),
        expect.anything(),
      )
    })
  })

  it('stores an explicit LiteLLM key only for its own configuration', async () => {
    mocks.addConfig.mockResolvedValue({ id: 10, provider: 'litellm' })
    render(<LLMConfigModal isOpen={true} onClose={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('Provider'), { target: { value: 'litellm' } })
    fireEvent.change(screen.getByLabelText(/API Key/i), { target: { value: 'model-key' } })
    fireEvent.click(screen.getByRole('button', { name: /Add Configuration/i }))

    await waitFor(() => {
      expect(mocks.setKey).toHaveBeenCalledWith('llm:10', 'model-key')
    })
    expect(mocks.setKey).not.toHaveBeenCalledWith('litellm', expect.anything())
  })
})
