/** Turn pasted text into people and the lines they say. */
export interface ParsedLine { name: string; text: string }

// "DEBORA: Hello", "**Andrea:** Hi", "Brother Sam (elder): Yes": up to four words, then a colon and a space.
const SPEAKER = /^[\s*_•-]*(\p{L}[\p{L}\p{M}\d.'’]*(?:[ -]\(?[\p{L}\p{M}\d.'’]+\)?){0,3})[*_]*\s*[:：][*_]*(?:\s+(.*)|)$/u

/** "DEBORA" reads better as "Debora"; a name typed in mixed case is left alone. */
const tidyName = (name: string) =>
  name === name.toUpperCase() ? name.toLowerCase().replace(/(^|[\s(-])(\p{L})/gu, (_, a, b) => a + b.toUpperCase()) : name

/** A line with no name belongs to whoever was speaking. When nobody is named,
 *  each line is a turn and two people take them in order. */
export function parseScript(text: string): ParsedLine[] {
  const out: ParsedLine[] = []
  const rows = text.split(/\r?\n/).map((r) => r.trim()).filter(Boolean)
  const named = rows.some((r) => SPEAKER.test(r))
  if (!named) return rows.map((r, i) => ({ name: `Person ${(i % 2) + 1}`, text: r }))
  for (const row of rows) {
    const m = SPEAKER.exec(row)
    if (m) out.push({ name: tidyName(m[1].trim()), text: (m[2] || '').trim() })
    else if (out.length) out[out.length - 1].text = `${out[out.length - 1].text} ${row}`.trim()
    else out.push({ name: 'Person 1', text: row })
  }
  return out.filter((l) => l.text)
}
