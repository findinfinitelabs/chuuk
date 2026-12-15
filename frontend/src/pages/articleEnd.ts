// The end of a study article: after the last numbered paragraph come the
// review questions, then the song and the notes, prayer and picture
// descriptions. None of that is paragraphs, so it is picked out by position.

export interface EndBlock {
  raw_text: string
  is_heading: boolean
}

export type EndRole = 'review' | 'supplementary' | null

const SONG = /^\s*(k[eé]l|song)\s+\d{1,3}\b/i
const NUMBERED = /^\s*(\d{1,3})\s+\D/
const QUESTION = /^\s*(\d{1,3})(?:\s*[-–]\s*(\d{1,3}))?\.\s/
const CAPTION = /\((ppii|see) para[a-z]*\.? [^)]*\d[^)]*\)/i

/** The song line that closes the article, or -1. The date and song at the
 *  top are before the first paragraph, so only a line after the last numbered
 *  paragraph counts. */
function songAt(blocks: EndBlock[], after: number): number {
  for (let i = blocks.length - 1; i > after; i--) if (!blocks[i].is_heading && SONG.test(blocks[i].raw_text)) return i
  return -1
}

/** Each block's place in the article's end. A block that holds the text of the
 *  one after it (a list item wrapping its paragraph) is dropped as `drop`. */
export function endRoles(blocks: EndBlock[]): { roles: EndRole[]; drop: boolean[] } {
  const roles: EndRole[] = blocks.map(() => null)
  const drop = blocks.map(() => false)
  // The last paragraph is the one the last study question ("17.") asks about.
  // Lines that merely begin with a figure ("1 Korint 4:6") are not it.
  let lastQuestion = 0
  blocks.forEach((b) => {
    const m = b.is_heading ? null : QUESTION.exec(b.raw_text)
    if (m) lastQuestion = Math.max(lastQuestion, Number(m[2] || m[1]))
  })
  let lastNumbered = -1
  blocks.forEach((b, i) => {
    const m = b.is_heading ? null : NUMBERED.exec(b.raw_text)
    if (m && Number(m[1]) === lastQuestion) lastNumbered = i
  })
  if (lastNumbered < 0) return { roles, drop }

  const song = songAt(blocks, lastNumbered)
  const reviewEnd = song < 0 ? blocks.length : song
  // Three questions with their headings and wrappers fit well within this; more is not a review.
  if (reviewEnd - lastNumbered - 1 > 16) return { roles, drop }
  for (let i = lastNumbered + 1; i < reviewEnd; i++) {
    if (!blocks[i].is_heading && CAPTION.test(blocks[i].raw_text)) continue // a picture caption of the last paragraph
    roles[i] = 'review'
    if (i + 1 < reviewEnd && blocks[i].raw_text.length > blocks[i + 1].raw_text.length && blocks[i].raw_text.startsWith(blocks[i + 1].raw_text)) drop[i] = true
  }
  if (song >= 0) for (let i = song; i < blocks.length; i++) roles[i] = 'supplementary'
  return { roles, drop }
}
