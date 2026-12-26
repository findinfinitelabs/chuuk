/**
 * wolStats — figures read straight off a list of wol.jw.org results, with no
 * request to anyone: the words a searched term travels with, how the results
 * spread over the years, and practice cards made from the sentences.
 */

interface Segment { text: string; match: boolean }

export interface StatResult {
  text: string
  segments: Segment[]
  citation: string | null
  verseIds?: string[]
  reference?: { year: number | null }
  english?: { text: string; scope: string } | null
}

/** A neighbouring word, with the number of sentences it stands beside the term in. */
export interface Neighbour { word: string; count: number }

export interface WolStats {
  /** Words standing directly before and after the term, most frequent first. */
  before: Neighbour[]
  after: Neighbour[]
  /** Sentences per year of publication, newest first. */
  years: { year: number; count: number }[]
  scriptures: number
  publications: number
}

export interface PracticeCard {
  /** The word being learned. */
  word: string
  /** The whole sentence. */
  chuukese: string
  /** The form of the word in this sentence: what is left out. */
  answer: string
  english: string
  citation: string
}

const WORDS = /[\p{L}\p{N}’'-]+/gu

/** Case, accents and umlauts aside: á and ä are the same Chuukese letter. */
export function fold(text: string): string {
  return text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().replace(/\s+/g, ' ').trim()
}

function tally(words: string[], limit: number): Neighbour[] {
  const seen = new Map<string, { word: string; count: number }>()
  for (const w of words) {
    const key = fold(w)
    const row = seen.get(key)
    if (row) row.count++
    else seen.set(key, { word: w.toLowerCase(), count: 1 })
  }
  return [...seen.values()].filter((r) => r.count >= 2).sort((a, b) => b.count - a.count).slice(0, limit)
}

export function wolStats(results: StatResult[], limit = 8): WolStats {
  const before: string[] = []
  const after: string[] = []
  const years = new Map<number, number>()
  let scriptures = 0
  for (const r of results) {
    if (r.verseIds?.length) scriptures++
    const year = r.reference?.year
    if (year) years.set(year, (years.get(year) || 0) + 1)
    // Each neighbour counts once per sentence, however often the term recurs in it.
    const left = new Set<string>()
    const right = new Set<string>()
    r.segments.forEach((seg, i) => {
      if (!seg.match) return
      const prev = i > 0 && !r.segments[i - 1].match ? r.segments[i - 1].text : ''
      const next = i + 1 < r.segments.length && !r.segments[i + 1].match ? r.segments[i + 1].text : ''
      // Only a word in the same clause: nothing across a full stop or comma.
      const l = /([\p{L}\p{N}’'-]+)\s*$/u.exec(prev)?.[1]
      const n = /^\s*([\p{L}\p{N}’'-]+)/u.exec(next)?.[1]
      if (l && !/^\d+$/.test(l)) left.add(l)
      if (n && !/^\d+$/.test(n)) right.add(n)
    })
    before.push(...left)
    after.push(...right)
  }
  return {
    before: tally(before, limit),
    after: tally(after, limit),
    years: [...years.entries()].map(([year, count]) => ({ year, count })).sort((a, b) => b.year - a.year),
    scriptures,
    publications: results.length - scriptures,
  }
}

/** One card per sentence that has its own English (not a whole paragraph). */
export function practiceCards(results: StatResult[], word: string, limit = 12): PracticeCard[] {
  const cards: PracticeCard[] = []
  for (const r of results) {
    if (!r.english || r.english.scope === 'paragraph') continue
    const answer = r.segments.find((s) => s.match)?.text.trim()
    if (!answer || !(answer.match(WORDS) || []).length || r.text.length > 400) continue
    cards.push({ word, chuukese: r.text, answer, english: r.english.text, citation: r.citation || '' })
    if (cards.length >= limit) break
  }
  return cards
}

/** The sentence around its left-out word: [before, the word as written, after]. */
export function blank(chuukese: string, answer: string): [string, string, string] {
  let at = chuukese.toLowerCase().indexOf(answer.toLowerCase())
  let length = answer.length
  if (at < 0) {
    // Spelled with other accents: compare letter by letter with accents aside.
    const letters = [...chuukese]
    const folded = letters.map((c) => fold(c) || c.toLowerCase())
    const want = [...answer].map((c) => fold(c) || c.toLowerCase())
    const start = folded.findIndex((_, i) => want.every((c, k) => folded[i + k] === c))
    if (start < 0) return [chuukese, '', '']
    at = letters.slice(0, start).join('').length
    length = letters.slice(start, start + want.length).join('').length
  }
  return [chuukese.slice(0, at), chuukese.slice(at, at + length), chuukese.slice(at + length)]
}
