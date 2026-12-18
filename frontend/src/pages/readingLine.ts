// The word-by-word line: each Chuukese word of a sentence replaced by one
// plain English word or phrase from the dictionary, in Chuukese order, so a
// learner sees how the sentence is built. Phrases the library holds as a unit
// are glossed as one. Entries often list several senses ("he, she, it",
// "about/concerning"); the one the published English of the sentence uses is
// chosen, else the first.

import type { Dictionary } from '../components/GlossedText'
import { findPhraseSpans, normKey } from '../components/glossUtils'
import type { PhraseMap } from '../components/glossUtils'

const letters = (s: string) => s.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '')

/** A stem for matching a gloss against running English ("kindness" ~ "kind"). */
const stem = (w: string) => letters(w).replace(/(ing|ed|es|s|ly|ness)$/, '').slice(0, 6)

/** The senses an entry lists, cleaned: no brackets, no "or", one per item. */
export function senses(english: string): string[] {
  return (english || '')
    .replace(/\([^)]*\)|\[[^\]]*\]/g, ' ')
    .split(/[;,/]|\sor\s/)
    .map((s) => s.replace(/\s+/g, ' ').trim())
    .filter(Boolean)
}

/** One gloss: the first sense whose content words appear in `context` (the
 *  published English), else the first sense. */
export function pickGloss(english: string, context = ''): string {
  const all = senses(english)
  if (all.length < 2 || !context) return all[0] || ''
  const seen = new Set(context.split(/\s+/).map(stem).filter(Boolean))
  const hit = all.find((s) => s.split(' ').some((w) => w.length > 2 && seen.has(stem(w))))
  return hit || all[0]
}

interface WordLike {
  original: string
  key?: string
  english?: string
}

export interface GlossPart {
  /** The words it covers: start up to, not including, end. */
  start: number
  end: number
  text: string
  /** The words as written, and what the database says they mean: the full
   *  definition, or the English translation where none has been written. */
  original: string
  definition: string
}

/** One part per word or phrase. A word the dictionary lacks stands as itself:
 *  names and numbers plain, other words in brackets. */
export function glossParts(words: WordLike[], dictionary: Dictionary, phrases: PhraseMap = {}, context = ''): GlossPart[] {
  const keys = words.map((w) => normKey(w.key || w.original))
  const spans = new Map(findPhraseSpans(keys, phrases).map((s) => [s.start, s]))
  const out: GlossPart[] = []
  for (let i = 0; i < words.length; ) {
    const span = spans.get(i)
    const written = (from: number, to: number) => words.slice(from, to).map((x) => x.original).join(' ')
    const phrase = span?.entry.english ? pickGloss(span.entry.english, context) : ''
    if (span && phrase) {
      out.push({ start: span.start, end: span.end, text: phrase, original: written(span.start, span.end), definition: span.entry.definition?.trim() || span.entry.english })
      i = span.end
      continue
    }
    const w = words[i]
    const entry = dictionary[(w.key || w.original).toLowerCase()]
    let text = pickGloss(entry?.english || w.english || '', context)
    if (!text) text = /^\d+$/.test(w.original) || /^\p{Lu}/u.test(w.original) ? w.original : `[${w.original}]`
    out.push({ start: i, end: i + 1, text, original: w.original, definition: entry?.definition?.trim() || entry?.english || '' })
    i += 1
  }
  return out
}

export const glossLine = (words: WordLike[], dictionary: Dictionary, phrases: PhraseMap = {}, context = ''): string =>
  glossParts(words, dictionary, phrases, context).map((p) => p.text).join(' ')

/** The gloss each word carries (a phrase's gloss on each of its words), for
 *  telling Claude what the learner sees. */
export function glossPerWord(words: WordLike[], dictionary: Dictionary, phrases: PhraseMap = {}, context = ''): string[] {
  const out: string[] = words.map(() => '')
  glossParts(words, dictionary, phrases, context).forEach((p) => {
    for (let i = p.start; i < p.end; i++) out[i] = p.text
  })
  return out
}
