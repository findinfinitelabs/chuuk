// How the paragraphs of an analyzed article are laid out on the page: what
// each block is (question, paragraph, picture…), what it is called, and
// which blocks fold away together. A study question and the paragraphs it
// asks about make one group; a paragraph with no question is its own group.

import { endRoles } from './articleEnd'

export interface LayoutParagraph {
  raw_text: string
  is_heading: boolean
  kind?: 'heading' | 'intro' | 'question' | 'picture' | 'paragraph'
}

export type BlockKind = 'reviewHeading' | 'heading' | 'review' | 'supplementary' | 'intro' | 'question' | 'picture' | 'paragraph'

export interface Block {
  kind: BlockKind
  /** "Question 1-2", "Paragraph 3" … */
  title: string
  /** The big figure beside the title. */
  marker: string
  /** What sentence labels start with: "Q1-2", "3", "R1" … */
  prefix: string
  /** Introduction and Supplementary show their marker once, on the first block. */
  showMarker: boolean
  /** Index of the block that opens this block's group; null when it never folds away. */
  group: number | null
}

export function paragraphNumber(para: LayoutParagraph, fallback: number): number {
  const m = /^\s*(\d{1,3})\b/.exec(para.raw_text || '')
  return m ? parseInt(m[1], 10) : fallback
}

/** What a streamed paragraph is. Analyses saved before `kind` existed are
 *  classified from the text: study questions open with "1." or "1-2.", and
 *  everything before the first question is introduction. */
export function paragraphKind(para: LayoutParagraph, seenBody: boolean): NonNullable<LayoutParagraph['kind']> {
  if (para.is_heading) return 'heading'
  if (para.kind) return para.kind
  if (/^\s*\d{1,3}(\s*[-–]\s*\d{1,3})?\.\s/.test(para.raw_text || '')) return 'question'
  // Captions carry no paragraph number and point back at one: "(Ppii parakraf 1)".
  if (!/^\s*\d/.test(para.raw_text || '') && /\((Ppii|See) para[a-z]*\.? [^)]*\d[^)]*\)/i.test(para.raw_text || '')) return 'picture'
  return seenBody ? 'paragraph' : 'intro'
}

/** Question number(s) as printed, e.g. "1-2" for "1-2. Atun…". */
export function questionLabel(para: LayoutParagraph, fallback: number): string {
  const m = /^\s*(\d{1,3}(?:\s*[-–]\s*\d{1,3})?)\./.exec(para.raw_text || '')
  return m ? m[1].replace(/\s+/g, '') : String(fallback)
}

/** One block per paragraph, in order; null for a paragraph that is not shown. */
export function layoutArticle(paragraphs: LayoutParagraph[]): (Block | null)[] {
  const { roles, drop } = endRoles(paragraphs)
  let reviewCount = 0
  let supplementShown = false
  let supplementCount = 0
  let bodyCount = 0
  let questionCount = 0
  let seenBody = false
  let introShown = false
  let pictureCount = 0
  // The group a paragraph or picture joins, and whether a question opened it.
  let open: { at: number; byQuestion: boolean } | null = null
  return paragraphs.map((para, pi) => {
    if (drop[pi]) return null
    const role = roles[pi]
    if (role === 'review' && para.is_heading) {
      open = null
      return { kind: 'reviewHeading', title: 'Review', marker: '', prefix: '', showMarker: false, group: null }
    }
    const kind: BlockKind = role === 'review' ? 'review' : role === 'supplementary' ? 'supplementary' : paragraphKind(para, seenBody)
    if (kind === 'heading') {
      open = null
      return { kind, title: para.raw_text, marker: '', prefix: '', showMarker: false, group: null }
    }
    if (kind === 'review') {
      open = null
      reviewCount += 1
      return { kind, title: `Review ${reviewCount}`, marker: `R${reviewCount}`, prefix: `R${reviewCount}`, showMarker: true, group: null }
    }
    if (kind === 'supplementary') {
      open = null
      supplementCount += 1
      const showMarker = !supplementShown
      supplementShown = true
      return { kind, title: 'Supplementary', marker: '+', prefix: `+${supplementCount}`, showMarker, group: null }
    }
    if (kind === 'intro') {
      const showMarker = !introShown
      introShown = true
      return { kind, title: 'Introduction', marker: 'i', prefix: 'i', showMarker, group: null }
    }
    if (kind === 'question') {
      seenBody = true
      questionCount += 1
      const label = questionLabel(para, questionCount)
      open = { at: pi, byQuestion: true }
      return { kind, title: `Question ${label}`, marker: `Q${label}`, prefix: `Q${label}`, showMarker: true, group: pi }
    }
    if (kind === 'picture') {
      pictureCount += 1
      return { kind, title: `Picture ${pictureCount}`, marker: 'Pic', prefix: `Pic${pictureCount}`, showMarker: true, group: open ? open.at : null }
    }
    seenBody = true
    bodyCount += 1
    const pn = paragraphNumber(para, bodyCount)
    // Under a question the paragraph joins it; otherwise it folds on its own.
    if (!open || !open.byQuestion) open = { at: pi, byQuestion: false }
    return { kind, title: `Paragraph ${pn}`, marker: String(pn), prefix: String(pn), showMarker: true, group: open.at }
  })
}
