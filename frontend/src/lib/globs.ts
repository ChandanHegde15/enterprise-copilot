export const DEFAULT_GLOBS = ['**/*.md']

/** Patterns separated by new lines or commas → a clean list. */
export function parseGlobs(text: string): string[] {
  return text
    .split(/[\n,]/)
    .map((g) => g.trim())
    .filter(Boolean)
}
