/**
 * Which model writes answers, chosen per device (Module 11).
 *
 * - `none`: the server quotes the best passages (the default; nothing leaves the server).
 * - `local`: a model on this computer (Ollama), called by this browser.
 * - `cloud`: a provider with the visitor's own API key, called by this browser.
 *
 * Privacy: the API key is kept in this browser only: `sessionStorage` (gone when the tab
 * closes) unless "remember on this device" is ticked (`localStorage`). It is never sent to the
 * Enterprise Copilot server. The other settings are not secret and are kept in `localStorage`.
 */
import { useSyncExternalStore } from 'react'

export type ModelKind = 'none' | 'local' | 'cloud'

export interface CloudProvider {
  id: string
  label: string
  baseUrl: string
  defaultModel: string
  keyUrl: string
  /** Uses Anthropic's own Messages API (official SDK) rather than an OpenAI-compatible one. */
  anthropic?: boolean
}

/** Providers that accept calls from a web page (CORS checked 2026-12-12). All but Anthropic are OpenAI-compatible. */
export const CLOUD_PROVIDERS: CloudProvider[] = [
  { id: 'openai', label: 'OpenAI', baseUrl: 'https://api.openai.com/v1', defaultModel: 'gpt-4o-mini', keyUrl: 'https://platform.openai.com/api-keys' },
  { id: 'anthropic', label: 'Anthropic (Claude)', baseUrl: 'https://api.anthropic.com', defaultModel: 'claude-opus-5-5', keyUrl: 'https://platform.claude.com/settings/keys', anthropic: true },
  { id: 'groq', label: 'Groq', baseUrl: 'https://api.groq.com/openai/v1', defaultModel: 'llama-3.3-70b-versatile', keyUrl: 'https://console.groq.com/keys' },
  { id: 'google', label: 'Google AI Studio (Gemini)', baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai', defaultModel: 'gemini-2.5-flash', keyUrl: 'https://aistudio.google.com/apikey' },
  { id: 'openrouter', label: 'OpenRouter', baseUrl: 'https://openrouter.ai/api/v1', defaultModel: 'openai/gpt-4o-mini', keyUrl: 'https://openrouter.ai/keys' },
  { id: 'mistral', label: 'Mistral', baseUrl: 'https://api.mistral.ai/v1', defaultModel: 'mistral-small-latest', keyUrl: 'https://console.mistral.ai/api-keys' },
  { id: 'together', label: 'Together AI', baseUrl: 'https://api.together.xyz/v1', defaultModel: 'meta-llama/Llama-3.3-70B-Instruct-Turbo', keyUrl: 'https://api.together.ai/settings/api-keys' },
  { id: 'deepseek', label: 'DeepSeek', baseUrl: 'https://api.deepseek.com/v1', defaultModel: 'deepseek-chat', keyUrl: 'https://platform.deepseek.com/api_keys' },
]

export const DEFAULT_LOCAL_URL = 'http://127.0.0.1:11434'
export const DEFAULT_LOCAL_MODEL = 'qwen3:4b'

export interface ModelSettings {
  kind: ModelKind
  localUrl: string
  localModel: string
  provider: string
  cloudModel: string
  apiKey: string
  rememberKey: boolean
}

export const DEFAULT_SETTINGS: ModelSettings = {
  kind: 'none',
  localUrl: DEFAULT_LOCAL_URL,
  localModel: DEFAULT_LOCAL_MODEL,
  provider: CLOUD_PROVIDERS[0].id,
  cloudModel: CLOUD_PROVIDERS[0].defaultModel,
  apiKey: '',
  rememberKey: false,
}

const SETTINGS_KEY = 'ec-model'
const API_KEY = 'ec-model-key'

function read(storage: Storage | undefined, key: string): string | null {
  try {
    return storage?.getItem(key) ?? null
  } catch {
    return null // storage blocked (private mode, policy)
  }
}

function write(storage: Storage | undefined, key: string, value: string | null): void {
  try {
    if (value === null) storage?.removeItem(key)
    else storage?.setItem(key, value)
  } catch {
    // Storage blocked: the choice then lasts until the page is reloaded.
  }
}

const local = typeof window === 'undefined' ? undefined : window.localStorage
const session = typeof window === 'undefined' ? undefined : window.sessionStorage

function load(): ModelSettings {
  let saved: Partial<ModelSettings> = {}
  try {
    saved = JSON.parse(read(local, SETTINGS_KEY) ?? '{}') as Partial<ModelSettings>
  } catch {
    saved = {}
  }
  const rememberKey = saved.rememberKey === true
  const apiKey = (rememberKey ? read(local, API_KEY) : read(session, API_KEY)) ?? ''
  const kind: ModelKind = saved.kind === 'local' || saved.kind === 'cloud' ? saved.kind : 'none'
  return { ...DEFAULT_SETTINGS, ...saved, kind, apiKey, rememberKey }
}

let current: ModelSettings = load()
const listeners = new Set<() => void>()

export function getModelSettings(): ModelSettings {
  return current
}

export function saveModelSettings(next: ModelSettings): void {
  const { apiKey, ...rest } = next
  write(local, SETTINGS_KEY, JSON.stringify(rest))
  // The key lives in exactly one place.
  write(next.rememberKey ? local : session, API_KEY, apiKey || null)
  write(next.rememberKey ? session : local, API_KEY, null)
  current = { ...next }
  for (const listener of listeners) listener()
}

/** Forget the key everywhere (the "Forget key" button and signing out). */
export function forgetApiKey(): void {
  saveModelSettings({ ...current, apiKey: '', rememberKey: false })
}

export function useModelSettings(): ModelSettings {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => current,
    () => current,
  )
}

export function providerById(id: string): CloudProvider {
  return CLOUD_PROVIDERS.find((p) => p.id === id) ?? CLOUD_PROVIDERS[0]
}

/** `http://127.0.0.1:11434` → `http://127.0.0.1:11434/v1` (Ollama's OpenAI-compatible API). */
export function localApiBase(url: string): string {
  const trimmed = url.trim().replace(/\/+$/, '')
  return /\/v1$/.test(trimmed) ? trimmed : `${trimmed}/v1`
}

/** A short label for the chat header ("No model", "Local: qwen3:4b", "Groq: llama…"). */
export function modelSummary(settings: ModelSettings): string {
  if (settings.kind === 'local') return `Local: ${settings.localModel || 'model'}`
  if (settings.kind === 'cloud') return `${providerById(settings.provider).label.split(' ')[0]}: ${settings.cloudModel || 'model'}`
  return 'No model'
}

/** Test helper: reload from storage (tests change storage directly). */
export function reloadModelSettings(): void {
  current = load()
  for (const listener of listeners) listener()
}
