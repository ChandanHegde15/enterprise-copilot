import type { Citation, DocumentInfo, Member, Message, Passage, Usage, User, Workspace } from '../api/client'

export const WS = '11111111-1111-4111-8111-111111111111'
export const DOC = '22222222-2222-4222-8222-222222222222'
export const CHUNK = '33333333-3333-4333-8333-333333333333'
export const CONV = '44444444-4444-4444-8444-444444444444'
export const NOW = '2026-12-09T10:00:00Z'

export const me: User = { id: 'u-owner', email: 'owner@example.com', name: 'Olivia Owner', avatar_url: null }

export const workspace: Workspace = { id: WS, name: 'Acme handbook', role: 'owner', created_at: NOW, allow_cloud_models: false }

export function document(overrides: Partial<DocumentInfo> = {}): DocumentInfo {
  return {
    id: DOC,
    filename: 'handbook.pdf',
    media_type: 'application/pdf',
    size_bytes: 12_345,
    sha256: 'a'.repeat(64),
    status: 'indexed',
    error: null,
    page_count: 3,
    chunk_count: 4,
    uploaded_by: me.id,
    source_id: null,
    source_path: null,
    created_at: NOW,
    ...overrides,
  }
}

export const citation: Citation = {
  number: 1,
  chunk_id: CHUNK,
  document_id: DOC,
  filename: 'handbook.pdf',
  page: 2,
  heading: 'Policies',
  quote: 'twenty-five days of paid leave',
}

export function message(overrides: Partial<Message> = {}): Message {
  return {
    id: 'm-answer',
    role: 'assistant',
    content: 'Employees get twenty-five days of paid leave. [1]',
    status: 'answered',
    claims: [{ text: 'Employees get twenty-five days of paid leave.', sources: [1] }],
    citations: [citation],
    model: 'qwen3:4b',
    prompt_version: 'v1',
    search_mode: 'hybrid',
    latency_ms: 5400,
    fallback_reason: null,
    feedback: null,
    created_at: NOW,
    ...overrides,
  }
}

export const passage: Passage = {
  document: document(),
  chunk: {
    id: CHUNK,
    ordinal: 1,
    text: 'Every employee receives Twenty-five  days of paid leave per year.',
    page: 2,
    heading: 'Policies',
    char_count: 64,
  },
  before: [{ id: 'c0', ordinal: 0, text: 'Welcome to the handbook.', page: 1, heading: null, char_count: 24 }],
  after: [{ id: 'c2', ordinal: 2, text: 'Travel is booked in the portal.', page: 2, heading: 'Policies', char_count: 31 }],
}

export const members: Member[] = [
  { user_id: me.id, email: me.email, name: me.name, role: 'owner', joined_at: NOW },
  { user_id: 'u-member', email: 'member@example.com', name: null, role: 'member', joined_at: NOW },
]

const MB = 1024 * 1024

export function usage(overrides: Partial<Usage> = {}): Usage {
  return {
    workspaces: { used: 1, limit: 3 },
    storage_bytes: { used: 3 * MB, limit: 30 * MB },
    chunks: { used: 1_200, limit: 5_000 },
    questions_per_hour: { used: 4, limit: 30 },
    searches_per_hour: { used: 0, limit: 60 },
    uploads_per_hour: { used: 2, limit: 20 },
    sources_per_workspace: 2,
    sync_cooldown_minutes: 10,
    site_full: false,
    ...overrides,
  }
}
