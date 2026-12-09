import { describe, expect, it } from 'vitest'

import { findQuote, highlightSegments } from './quote'

describe('findQuote', () => {
  const passage = 'Every employee receives Twenty-five  days\nof “paid” leave — per year.'

  it('ignores case and runs of whitespace, like the backend checker', () => {
    const [range] = findQuote(passage, 'twenty-five days of "paid" leave')
    expect(passage.slice(range.start, range.end)).toBe('Twenty-five  days\nof “paid” leave')
  })

  it('treats curly quotes and dashes as plain ones', () => {
    expect(findQuote(passage, 'leave - per year')).toHaveLength(1)
  })

  it('lets "..." skip text, in order', () => {
    const ranges = findQuote(passage, 'Every employee ... per year')
    expect(ranges.map((r) => passage.slice(r.start, r.end))).toEqual(['Every employee', 'per year'])
    expect(findQuote(passage, 'per year ... Every employee')).toEqual([])
  })

  it('returns nothing for a quote that is not in the passage', () => {
    expect(findQuote(passage, 'thirty days')).toEqual([])
    expect(findQuote(passage, '...')).toEqual([])
  })
})

describe('highlightSegments', () => {
  it('cuts the passage into plain and highlighted parts', () => {
    expect(highlightSegments('Leave is 25 days. Travel is booked.', '25 days')).toEqual([
      { text: 'Leave is ', highlight: false },
      { text: '25 days', highlight: true },
      { text: '. Travel is booked.', highlight: false },
    ])
  })

  it('shows the passage unhighlighted when the quote is missing', () => {
    expect(highlightSegments('abc', 'xyz')).toEqual([{ text: 'abc', highlight: false }])
  })
})
