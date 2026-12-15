// Claude says which English words each Chuukese word became, in the "reads as"
// sentence and in the published English. Its answer is text, so it is turned
// into word positions here, where the page can highlight them.

export interface RawLink {
  word: number // 1-based position in the sentence's word list
  literal: string
  wol: string
}

export interface WordLink {
  /** 0-based position of the Chuukese word in the sentence. */
  w: number
  lit: number[]
  wol: number[]
}

const norm = (t: string) => t.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '')

/** Positions of `phrase` among the tokens of a sentence: the first run of
 *  tokens that spells it, not already `used`; else its longest single word. */
export function findTokens(tokens: string[], phrase: string, used: Set<number>): number[] {
  const want = (phrase || '').split(/\s+/).map(norm).filter(Boolean)
  if (!want.length) return []
  const have = tokens.map(norm)
  for (let i = 0; i + want.length <= have.length; i++) {
    if (want.every((w, k) => have[i + k] === w) && !want.some((_, k) => used.has(i + k))) {
      return want.map((_, k) => i + k)
    }
  }
  const longest = [...want].sort((a, b) => b.length - a.length)[0]
  const at = have.findIndex((t, i) => t === longest && !used.has(i))
  return at >= 0 ? [at] : []
}

export function buildLinks(links: RawLink[], literal: string, english: string, words: number): WordLink[] {
  const litTokens = literal.split(/\s+/).filter(Boolean)
  const wolTokens = english.split(/\s+/).filter(Boolean)
  const litUsed = new Set<number>()
  const wolUsed = new Set<number>()
  const out: WordLink[] = []
  for (const l of links || []) {
    const w = Number(l.word) - 1
    if (!Number.isInteger(w) || w < 0 || w >= words) continue
    const lit = findTokens(litTokens, l.literal, litUsed)
    const wol = findTokens(wolTokens, l.wol, wolUsed)
    lit.forEach((i) => litUsed.add(i))
    wol.forEach((i) => wolUsed.add(i))
    if (lit.length || wol.length) out.push({ w, lit, wol })
  }
  return out
}
