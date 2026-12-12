import { describe, expect, it } from 'vitest'

import { citationLocation } from './answers'
import { historyGroup } from './format'
import { hasAcceptedExtension } from './upload'

describe('citationLocation', () => {
  it('names pages, slides and headings', () => {
    expect(citationLocation({ filename: 'handbook.pdf', page: 3, heading: null })).toBe('handbook.pdf · page 3')
    expect(citationLocation({ filename: 'Deck.PPTX', page: 2, heading: 'Roadmap' })).toBe(
      'Deck.PPTX · slide 2 · Roadmap',
    )
    expect(citationLocation({ filename: 'people.xlsx', page: null, heading: 'People' })).toBe(
      'people.xlsx · People',
    )
  })
})

describe('hasAcceptedExtension', () => {
  it('accepts Office files but not the old formats', () => {
    for (const name of ['a.docx', 'b.PPTX', 'c.xlsx', 'd.pdf', 'e.md']) expect(hasAcceptedExtension(name)).toBe(true)
    for (const name of ['a.doc', 'b.ppt', 'c.xls', 'd.png']) expect(hasAcceptedExtension(name)).toBe(false)
  })
})

describe('historyGroup', () => {
  const now = new Date(2026, 11, 12, 15, 0)
  it('groups conversations by when they were last active', () => {
    expect(historyGroup(new Date(2026, 11, 12, 9).toISOString(), now)).toBe('Today')
    expect(historyGroup(new Date(2026, 11, 11, 22).toISOString(), now)).toBe('Yesterday')
    expect(historyGroup(new Date(2026, 11, 7).toISOString(), now)).toBe('Previous 7 days')
    expect(historyGroup(new Date(2026, 10, 20).toISOString(), now)).toBe('Previous 30 days')
    expect(historyGroup(new Date(2026, 5, 1).toISOString(), now)).toMatch(/2026/)
  })
})
