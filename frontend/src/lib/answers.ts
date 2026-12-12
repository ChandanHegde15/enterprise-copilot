/** Plain-language explanations of how an answer was produced. */

/** Why the app showed matching passages instead of a generated answer. */
export function fallbackExplanation(reason: string | null | undefined): string {
  switch (reason) {
    case 'llm_disabled':
      return 'No AI model runs on this server, so these are the sentences from your documents that best match the question, quoted word for word.'
    case 'model_timeout':
      return 'The language model took too long to reply (it may be starting up), so here are the best matching passages.'
    case 'model_unreachable':
    case 'model_http_error':
      return 'The language model could not be reached (or refused the request), so here are the best matching passages.'
    case 'model_evidence_changed':
      return 'A document changed while the answer was being written, so here are the best matching passages from the current documents.'
    case 'model_invalid_json':
    case 'model_bad_response':
    case 'model_truncated':
    case 'model_empty_reply':
    case 'no_verified_citations':
      return 'The model’s answer could not be verified against your documents, so here are the best matching passages instead.'
    default:
      return 'The language model was not available, so here are the best matching passages.'
  }
}

/** Why the app declined to answer. */
export function insufficientExplanation(reason: string | null | undefined): string {
  switch (reason) {
    case 'no_passages':
      return 'Nothing in this workspace is indexed yet. Add documents on the Sources & documents page.'
    case 'weak_evidence':
      return 'No passage in this workspace’s documents is close enough to the question.'
    case 'no_matching_passage':
      return 'Your documents do not mention the main words of this question.'
    case 'model_declined':
    case 'model_no_answer':
      return 'The passages found do not actually answer the question.'
    default:
      return 'The documents in this workspace do not cover this question.'
  }
}

export function formatLatency(ms: number | null | undefined): string | null {
  if (ms === null || ms === undefined) return null
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`
}

/** "handbook.pdf · page 3", "deck.pptx · slide 2 · Roadmap" or "guide.md · Setup > Install". */
export function citationLocation(citation: {
  filename: string
  page: number | null
  heading: string | null
}): string {
  const parts = [citation.filename]
  const unit = citation.filename.toLowerCase().endsWith('.pptx') ? 'slide' : 'page'
  if (citation.page !== null) parts.push(`${unit} ${citation.page}`)
  if (citation.heading) parts.push(citation.heading)
  return parts.join(' · ')
}
