// The word-by-word line: each Chuukese word of a sentence replaced by its
// dictionary English, in Chuukese order, so a learner sees how the sentence is
// built. Phrases the library holds as a unit are glossed as one.

import type { Dictionary } from '../components/GlossedText'
import type { PhraseMap } from '../components/glossUtils'
import { findPhraseSpans, normKey } from '../components/glossUtils'

/** A short gloss from a dictionary entry: the first sense, up to two (three
 *  one-word) alternatives joined by "/". "he, she, it" gives "he/she/it". */
export function shortGloss(english: string): string {
  const first = (english || '').replace(/\([^)]*\)|\[[^\]]*\]/g, ' ').split(/[;]/)[0]
  const items = first.split(',').map((s) => s.replace(/\s+/g, ' ').trim()).filter(Boolean)
  const keep = items.every((s) => !s.includes(' ')) ? 3 : 2
  return items.slice(0, keep).join('/')
}

interface WordLike {
  original: string
  key?: string
  english?: string
}

/** One entry per word or phrase: the gloss, or the Chuukese in brackets when
 *  the dictionary has nothing. Numbers stand for themselves. */
export function glossParts(words: WordLike[], dictionary: Dictionary, phrases: PhraseMap = {}): string[] {
  const keys = words.map((w) => normKey(w.key || w.original))
  const spans = new Map(findPhraseSpans(keys, phrases).map((s) => [s.start, s]))
  const out: string[] = []
  for (let i = 0; i < words.length; ) {
    const span = spans.get(i)
    if (span && span.entry.english) {
      out.push(shortGloss(span.entry.english) || words.slice(span.start, span.end).map((w) => w.original).join(' '))
      i = span.end
      continue
    }
    const w = words[i]
    const gloss = /^\d+$/.test(w.original) ? w.original : shortGloss(dictionary[(w.key || w.original).toLowerCase()]?.english || w.english || '')
    out.push(gloss || `[${w.original}]`)
    i += 1
  }
  return out
}

export const glossLine = (words: WordLike[], dictionary: Dictionary, phrases: PhraseMap = {}): string =>
  glossParts(words, dictionary, phrases).join(' ')
