/**
 * Find a citation's quote inside its passage, so the evidence panel can highlight it.
 *
 * Mirrors the backend's citation checker (`app/answers/citations.py`): Unicode NFKC, curly
 * quotes and dashes made plain, case-insensitive, runs of whitespace treated as one space, and
 * `...` may skip text in between. Returns ranges in the *original* passage text.
 */

const TRANSLATE: Record<string, string> = {
  '‘': "'",
  '’': "'",
  '‚': "'",
  '‛': "'",
  '“': '"',
  '”': '"',
  '„': '"',
  '‐': '-',
  '‑': '-',
  '‒': '-',
  '–': '-',
  '—': '-',
  '−': '-',
  '­': '',
}
// Zero-width characters, removed as in the backend.
for (const code of [0x200b, 0x200c, 0x200d, 0x200e, 0x200f, 0x2060, 0x2061, 0x2062, 0x2063, 0x2064, 0xfeff]) {
  TRANSLATE[String.fromCharCode(code)] = ''
}
const EDGE = ` "'\`.,;:!?()[]{}<>-`
const ELLIPSIS = /\.\.\.+|…/

export interface Range {
  start: number
  end: number // exclusive
}

function normaliseChar(ch: string): string {
  return Array.from(ch.normalize('NFKC'))
    .map((c) => TRANSLATE[c] ?? c)
    .join('')
    .toLowerCase()
}

/** The normalised text plus, for each of its characters, the index in the original. */
function normaliseWithMap(text: string): { value: string; map: number[] } {
  let value = ''
  const map: number[] = []
  let lastWasSpace = true // also trims leading whitespace
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]
    if (/\s/.test(ch)) {
      if (!lastWasSpace) {
        value += ' '
        map.push(i)
        lastWasSpace = true
      }
      continue
    }
    for (const c of normaliseChar(ch)) {
      value += c
      map.push(i)
    }
    lastWasSpace = false
  }
  return { value, map }
}

function stripEdges(text: string): string {
  let start = 0
  let end = text.length
  while (start < end && EDGE.includes(text[start])) start++
  while (end > start && EDGE.includes(text[end - 1])) end--
  return text.slice(start, end)
}

function normalise(text: string): string {
  return normaliseWithMap(text).value.trim()
}

/** Ranges of `passage` that make up `quote`; empty if the quote is not found in order. */
export function findQuote(passage: string, quote: string): Range[] {
  const pieces = quote
    .split(ELLIPSIS)
    .map((p) => stripEdges(normalise(p)))
    .filter(Boolean)
  if (pieces.length === 0) return []
  const { value, map } = normaliseWithMap(passage)
  const ranges: Range[] = []
  let position = 0
  for (const piece of pieces) {
    const found = value.indexOf(piece, position)
    if (found === -1) return []
    const last = found + piece.length - 1
    ranges.push({ start: map[found], end: map[last] + 1 })
    position = found + piece.length
  }
  return ranges
}

export interface Segment {
  text: string
  highlight: boolean
}

/** The passage cut into plain and highlighted segments, ready to render. */
export function highlightSegments(passage: string, quote: string): Segment[] {
  const ranges = findQuote(passage, quote)
  if (ranges.length === 0) return [{ text: passage, highlight: false }]
  const segments: Segment[] = []
  let cursor = 0
  for (const { start, end } of ranges) {
    if (start > cursor) segments.push({ text: passage.slice(cursor, start), highlight: false })
    segments.push({ text: passage.slice(start, end), highlight: true })
    cursor = end
  }
  if (cursor < passage.length) segments.push({ text: passage.slice(cursor), highlight: false })
  return segments
}
