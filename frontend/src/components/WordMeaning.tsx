/**
 * WordMeaning — what a searched word or phrase means, side by side: the meaning
 * read off the wol.jw.org sentences and their English (worked out by Claude),
 * and what our own dictionary says. Each sense shows the English words the
 * publications used for it, how often, and one sentence that shows it; "see
 * it" scrolls to that sentence in the results below.
 *
 * Below the panel, as a section of its own: how the translators use the word. The constructions that repeat,
 * the English each answers to, how the Chuukese is put together and why, each
 * with the number of sentences and articles it was seen in, and a line on how
 * steadily one English word answers the Chuukese across those articles.
 *
 * Every Chuukese word in the panel carries the same hover gloss as the
 * sentences below it (GlossedWords), from the dictionary maps of the results.
 *
 * That section also lists the words the term travels with and the years it
 * appears in (counted from the results, see wolStats), and each construction
 * can be saved to the person's phrase bank or added to a talk. A Practice
 * button on the panel opens fill-in-the-blank cards made from the sentences.
 *
 * A pattern our dictionary does not hold is written up as an entry (headword,
 * translation, definition) with an Add to dictionary button; one it holds
 * says so. Adding never changes an existing entry.
 *
 * The page does the fetching (POST /api/wol/meaning) and hands the state in.
 */
import { Alert, Badge, Box, Button, Group, Loader, Paper, SimpleGrid, Text, Title } from '@mantine/core'
import { IconAlertCircle, IconBook2, IconBooks, IconCards, IconCheck, IconPlus } from '@tabler/icons-react'
import AddToTalk from './AddToTalk'
import { SavePhrase } from './PhraseBank'
import type { WolStats } from './wolStats'
import { createContext, useContext, useMemo, useState } from 'react'
import axios from 'axios'
import { GlossedWords } from './GlossedText'
import type { DictEntry, Dictionary, Gloss, SimilarMap, SimilarWord } from './GlossedText'
import type { PhraseEntry, PhraseMap } from './glossUtils'
import styles from './WordMeaning.module.css'

/** An English wording, with how many sentences and articles use it. */
export interface Rendering { english: string; count: number; articles: number }

export interface MeaningSense {
  definition: string
  /** The English words the published English used for the word. */
  renderings: Rendering[]
  /** Result numbers (places in the result list) that show this sense. */
  examples: number[]
  count: number
  articles: number
}

/** Something the translators do repeatedly with the word. */
export interface MeaningPattern {
  /** The construction, with … for a slot: "kirekiréch ngeni …". */
  chuukese: string
  /** The English it answers to: "treat … kindly". */
  english: string
  /** How the Chuukese is put together. */
  structure: string
  /** Why the English reads as it does. */
  reason: string
  /** The pattern written up as a dictionary entry; null when it could not be defined. */
  entry: { headword: string; gloss: string; definition: string; grammar: string } | null
  /** Our dictionary's entry for that headword, when we already have one. */
  held?: { text: string; english: string } | null
  examples: number[]
  count: number
  articles: number
}

export interface WolMeaning {
  part_of_speech: string
  forms: string[]
  senses: MeaningSense[]
  patterns: MeaningPattern[]
  /** Across every sense, most frequent first. */
  renderings: Rendering[]
  /** Sentences in which the word's role could be told. */
  sentences_used: number
  articles_read: number
  comparison: 'agrees' | 'adds' | 'differs' | 'no_entry'
  comparison_note: string
  confidence_pct: number
  sentences_read: number
}

export interface DictionaryForQuery {
  entry: DictEntry | null
  phrase: PhraseEntry | null
  words: { word: string; entry: DictEntry | null }[]
  similar: SimilarWord[]
}

export interface MeaningData {
  dictionary: DictionaryForQuery
  wol: WolMeaning | null
  error?: string
}

export type MeaningState =
  | { status: 'waiting' }   // the English is still arriving
  | { status: 'loading' }
  | { status: 'failed'; error: string }
  | { status: 'done'; data: MeaningData }

/** A sentence of the results, as the panel needs it. */
export interface MeaningExample { chuukese: string; english: string; citation: string | null }

/** What the hover gloss reads from: the results' dictionary maps. */
export interface GlossSource {
  dictionary: Dictionary
  similar: SimilarMap
  phrases: PhraseMap
  onGloss: (g: Gloss | null) => void
}

const GlossContext = createContext<GlossSource | null>(null)

/** Chuukese text whose words show their gloss on hover. */
function Chk({ text, id }: { text: string; id: string }) {
  const source = useContext(GlossContext)
  if (!source) return <>{text}</>
  return (
    <GlossedWords
      text={text}
      dictionary={source.dictionary}
      similar={source.similar}
      phrases={source.phrases}
      onGloss={source.onGloss}
      keyPrefix={`meaning-${id}-`}
    />
  )
}

const COMPARISON: Record<WolMeaning['comparison'], { label: string; color: string }> = {
  agrees: { label: 'Matches our dictionary', color: 'teal' },
  adds: { label: 'Adds to our dictionary', color: 'blue' },
  differs: { label: 'Differs from our dictionary', color: 'orange' },
  no_entry: { label: 'Not in our dictionary yet', color: 'gray' },
}

function confidence(pct: number): string {
  if (pct >= 85) return 'several sentences agree'
  if (pct >= 50) return 'rests on a few sentences'
  return 'uncertain'
}

const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`

/** "5 sentences in 4 articles" */
const spread = (count: number, articles: number) => `${plural(count, 'sentence')} in ${plural(articles, 'article')}`

/** How steadily one English word answers the Chuukese. */
function consistency(wol: WolMeaning): string {
  const [top, ...rest] = wol.renderings
  const total = wol.renderings.reduce((n, r) => n + r.count, 0)
  if (!top || total < 2) return ''
  if (!rest.length) return `Always “${top.english}”: all ${total} sentences, across ${plural(top.articles, 'article')}.`
  const others = rest.slice(0, 3).map((r) => `“${r.english}” (${r.count})`).join(', ')
  const lead = top.count * 2 > total ? 'Usually' : 'Most often'
  return `${lead} “${top.english}”: ${top.count} of ${total} sentences, across ${plural(top.articles, 'article')}. Also ${others}${rest.length > 3 ? ' and others' : ''}.`
}

/** The pattern as a dictionary entry: ours if we hold it, else the proposed
 *  one with a button that adds it. */
function PatternEntry({
  pattern, shown, onAdded,
}: {
  pattern: MeaningPattern
  shown: MeaningExample | null
  onAdded: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [added, setAdded] = useState(false)
  const [error, setError] = useState('')
  const entry = pattern.entry
  if (!entry) return null

  if (pattern.held && !added) {
    return (
      <Text className={styles.entryLine}>
        <IconCheck size={13} className={styles.entryIcon} />
        In our dictionary as <strong><Chk text={pattern.held.text} id={`held-${entry.headword}`} /></strong>
        {pattern.held.english ? `: ${pattern.held.english}` : ', with no English yet'}
      </Text>
    )
  }

  const add = async () => {
    setBusy(true); setError('')
    try {
      await axios.post('/api/wol/meaning/add', {
        headword: entry.headword,
        gloss: entry.gloss,
        definition: entry.definition,
        grammar: entry.grammar,
        example: shown?.chuukese || '',
        example_english: shown?.english || '',
        citation: shown?.citation || '',
      })
      setAdded(true)
      onAdded()
    } catch (e) {
      // Someone added it in the meantime: that is the outcome wanted.
      if (axios.isAxiosError(e) && e.response?.status === 409) { setAdded(true); onAdded() }
      else setError((axios.isAxiosError(e) && e.response?.data?.error) || 'Could not add it to the dictionary')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Box className={styles.entryBox}>
      <Text className={styles.entryLabel}>{added ? 'Added to our dictionary' : 'Not in our dictionary — as an entry it would read'}</Text>
      <Text className={styles.entryText}>
        <strong>{entry.headword}</strong>
        {entry.grammar && <span className={styles.entryGrammar}> {entry.grammar}</span>}
        {' — '}{entry.gloss}
      </Text>
      <Text className={styles.entryDefinition}>{entry.definition}</Text>
      {error && <Text size="xs" c="red" mt={2}>{error}</Text>}
      {added ? (
        <Group gap={4} mt={4}>
          <IconCheck size={14} color="#2b8a3e" />
          <Text size="xs" c="dimmed">Added, marked as not yet confirmed.</Text>
        </Group>
      ) : (
        <Button size="compact-xs" variant="light" mt={6} loading={busy} onClick={add} leftSection={<IconPlus size={13} />}>
          Add to dictionary
        </Button>
      )}
    </Box>
  )
}

/** In how many places something was used on wol.jw.org in the last five years. */
interface RecentCount { recent: number; complete: boolean; since: number; total: number }

/** How many neighbours on each side are counted on wol.jw.org. */
const COUNTED_EACH = 5

/** "97", or "120+" when the count stopped at its page limit. */
const recentText = (c: RecentCount) => `${c.recent}${c.complete ? '' : '+'}`

/** Words that stand beside the term, each glossed on hover. */
function Neighbours({
  label, words, id, recent,
}: {
  label: string
  words: WolStats['before']
  id: string
  /** Counts on wol.jw.org, by neighbour word, once asked for. */
  recent: Record<string, RecentCount>
}) {
  if (!words.length) return null
  return (
    <Group gap={10} wrap="wrap" align="baseline">
      <Text size="xs" c="dimmed" w={64}>{label}</Text>
      {words.map((w) => (
        <span key={w.word} className={styles.neighbour}>
          <Chk text={w.word} id={`${id}-${w.word}`} />
          <span className={styles.neighbourCount}>
            {' '}×{w.count}{recent[w.word] ? ` here · ${recentText(recent[w.word])} since ${recent[w.word].since}` : ''}
          </span>
        </span>
      ))}
    </Group>
  )
}

/** Counts the word, and the word with each of its closest neighbours, on
 *  wol.jw.org: one request at a time, only when the button is pressed. */
function useRecentCounts(word: string, stats?: WolStats) {
  const [counts, setCounts] = useState<Record<string, RecentCount>>({})
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [done, setDone] = useState(false)

  const run = async () => {
    if (!stats || busy) return
    setError(''); setDone(false)
    const jobs = [
      { key: 'word', query: word, label: word },
      ...stats.before.slice(0, COUNTED_EACH).map((n) => ({ key: `b:${n.word}`, query: `${n.word} ${word}`, label: `${n.word} ${word}` })),
      ...stats.after.slice(0, COUNTED_EACH).map((n) => ({ key: `a:${n.word}`, query: `${word} ${n.word}`, label: `${word} ${n.word}` })),
    ]
    for (const job of jobs) {
      setBusy(job.label)
      try {
        const res = await axios.post('/api/wol/recent-count', { query: job.query, phrase: true })
        setCounts((c) => ({ ...c, [job.key]: res.data }))
      } catch (e) {
        // wol.jw.org is not answering: stop, do not keep asking.
        setError((axios.isAxiosError(e) && e.response?.data?.error) || 'Could not reach wol.jw.org')
        setBusy('')
        return
      }
    }
    setBusy(''); setDone(true)
  }

  const side = (prefix: string) => Object.fromEntries(
    Object.entries(counts).filter(([k]) => k.startsWith(prefix)).map(([k, v]) => [k.slice(prefix.length), v]),
  )
  return { run, busy, error, done, word: counts.word as RecentCount | undefined, before: side('b:'), after: side('a:') }
}

function Patterns({
  word, wol, stats, example, onShow, onAdded,
}: {
  word: string
  wol: WolMeaning
  stats?: WolStats
  example: (n: number) => MeaningExample | null
  onShow: (n: number) => void
  onAdded: () => void
}) {
  const steady = consistency(wol)
  const recent = useRecentCounts(word, stats)
  const since = new Date().getFullYear() - 4
  const travels = !!stats && (stats.before.length > 0 || stats.after.length > 0)
  if (!wol.patterns.length && !steady && !travels) return null
  return (
    <Paper radius="md" p="md" mb="md" className={styles.patterns}>
      <Title order={3} className={styles.patternsTitle}>How the translators use it</Title>
      <Text size="sm" c="dimmed" mb="sm">
        The constructions the publications build with <span className={styles.chuukese}>{word}</span>, the English each
        one answers to, and why. Each is a wording you can reuse.
      </Text>
      {steady && <Text size="sm" mb={wol.patterns.length ? 12 : 0}>{steady}</Text>}
      {wol.patterns.map((p, i) => {
        const shown = p.examples.map((n) => ({ n, ex: example(n) })).find((e) => e.ex)
        return (
          <Box key={i} className={styles.pattern}>
            <Group gap={8} wrap="wrap" align="baseline">
              <Text className={styles.patternChuukese}><Chk text={p.chuukese} id={`p${i}`} /></Text>
              <Text c="dimmed" aria-hidden>→</Text>
              <Text className={styles.patternEnglish}>{p.english}</Text>
              <Text size="xs" c="dimmed">{spread(p.count, p.articles)}</Text>
            </Group>
            {p.structure && <Text className={styles.patternNote}><strong>How it is built:</strong> {p.structure}</Text>}
            {p.reason && <Text className={styles.patternNote}><strong>Why:</strong> {p.reason}</Text>}
            {shown?.ex && (
              <Box className={styles.example}>
                <Text className={styles.chuukese} data-reading><Chk text={shown.ex.chuukese} id={`pe${i}`} /></Text>
                <Text className={styles.exampleEnglish}>{shown.ex.english}</Text>
                <Group gap={8} mt={2}>
                  {shown.ex.citation && <Text className={styles.citation}>{shown.ex.citation}</Text>}
                  {p.examples.filter((n) => example(n)).slice(0, 6).map((n, k) => (
                    <button key={n} type="button" className={styles.link} onClick={() => onShow(n)}>
                      {k === 0 ? 'see it below' : k + 1}
                    </button>
                  ))}
                </Group>
              </Box>
            )}
            <Group gap="xs" mt={6} wrap="wrap">
              <SavePhrase
                phrase={{
                  chuukese: p.entry?.headword || p.chuukese,
                  english: p.entry?.gloss || p.english,
                  note: p.structure,
                  word,
                  example: shown?.ex?.chuukese || '',
                  example_english: shown?.ex?.english || '',
                  citation: shown?.ex?.citation || '',
                }}
              />
              {shown?.ex && (
                <AddToTalk
                  chk={shown.ex.chuukese} en={shown.ex.english} source="watchtower library"
                  reference={shown.ex.citation || ''} size="xs" variant="button"
                />
              )}
            </Group>
            <PatternEntry key={p.entry?.headword || i} pattern={p} shown={shown?.ex || null} onAdded={onAdded} />
          </Box>
        )
      })}
      {stats && (travels || stats.years.length > 0) && (
        <Box className={styles.stats}>
          {travels && (
            <>
              <Text className={styles.heading} mb={4}>Words it travels with</Text>
              <Neighbours label="before it" words={stats.before} id="nb" recent={recent.before} />
              <Neighbours label="after it" words={stats.after} id="na" recent={recent.after} />
            </>
          )}
          <Box mt={10}>
            {recent.word && (
              <Text size="sm" mb={4}>
                <span className={styles.chuukese}>{word}</span>: in {recentText(recent.word)} place{recent.word.recent === 1 ? '' : 's'} on
                wol.jw.org since {recent.word.since}
                {recent.word.total > 0 ? `, and ${recent.word.total.toLocaleString()} times in all years` : ''}.
              </Text>
            )}
            {!recent.done && (
              <Button size="compact-xs" variant="light" loading={!!recent.busy} onClick={recent.run}>
                Count uses since {since} on wol.jw.org
              </Button>
            )}
            {recent.busy && <Text size="xs" c="dimmed" mt={4}>Counting {recent.busy}… one request at a time.</Text>}
            {recent.error && <Text size="xs" c="red" mt={4}>{recent.error}</Text>}
            {recent.done && (
              <Text size="xs" c="dimmed">
                Counted on wol.jw.org: paragraphs and verses dated {since} or later that contain the words side by side,
                spelled as shown. A number with + stopped at its limit and is at least that many.
              </Text>
            )}
          </Box>
          {stats.years.length > 0 && (
            <>
              <Text className={styles.heading} mt={travels ? 10 : 0} mb={4}>Where these sentences come from</Text>
              <Text size="sm">
                {plural(stats.scriptures, 'scripture')} and {plural(stats.publications, 'paragraph')} from publications
                {' · '}
                {stats.years.slice(0, 8).map((y) => `${y.year} ×${y.count}`).join(', ')}
                {stats.years.length > 8 ? ', and earlier' : ''}
              </Text>
            </>
          )}
          <Text size="xs" c="dimmed" mt={6}>Counted from the sentences listed below, not from all of wol.jw.org.</Text>
        </Box>
      )}
    </Paper>
  )
}

function DictionarySide({ word, dictionary }: { word: string; dictionary: DictionaryForQuery }) {
  const { entry, phrase, words, similar } = dictionary
  const main = phrase || entry
  const text = main ? ((main.definition || '').trim() || main.english) : ''
  return (
    <Box className={styles.dictionarySide}>
      <Group gap={6} mb={6}>
        <IconBook2 size={15} color="#376B9A" />
        <Text className={styles.heading}>Our dictionary</Text>
      </Group>
      {main ? (
        <>
          {entry?.variant_of && !phrase && (
            <Text size="xs" c="dimmed" mb={2}>Listed as <strong><Chk text={entry.variant_of} id="variant" /></strong></Text>
          )}
          {main.english && <Text className={styles.gloss}>{main.english}</Text>}
          {text && text !== main.english && <Text className={styles.definition}>{text}</Text>}
          {!text && <Text size="sm" c="dimmed">In the dictionary, with no English yet.</Text>}
          <Group gap={6} mt={6}>
            {main.grammar && <Badge size="xs" variant="outline" color="gray">{main.grammar}</Badge>}
            {entry?.verified && !phrase && <Badge size="xs" variant="light" color="teal">confirmed</Badge>}
          </Group>
        </>
      ) : (
        <Text size="sm" c="dimmed">
          {words.length > 1 ? `No entry for “${word}” as a phrase.` : `No entry for “${word}”.`}
        </Text>
      )}
      {words.length > 1 && (
        <ul className={styles.words}>
          {words.map((w, i) => (
            <li key={`${w.word}-${i}`}>
              <span className={styles.chuukese}><Chk text={w.word} id={`w${i}`} /></span>{' '}
              <span className={styles.wordSense}>
                {w.entry?.english || (w.entry ? 'no English yet' : 'not in the dictionary')}
              </span>
            </li>
          ))}
        </ul>
      )}
      {!main && similar.length > 0 && (
        <>
          <Text size="xs" c="dimmed" mt={8}>Similar entries we have:</Text>
          <ul className={styles.words}>
            {similar.map((s) => (
              <li key={s.word}>
                <span className={styles.chuukese}><Chk text={s.word} id={`s${s.word}`} /></span>{' '}
                <span className={styles.wordSense}>{s.english || 'no English yet'}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </Box>
  )
}

function WolSide({
  wol, error, example, onShow,
}: {
  wol: WolMeaning | null
  error?: string
  example: (n: number) => MeaningExample | null
  onShow: (n: number) => void
}) {
  return (
    <Box>
      <Group gap={6} mb={6}>
        <IconBooks size={15} color="#376B9A" />
        <Text className={styles.heading}>On wol.jw.org</Text>
        {wol?.part_of_speech && <Badge size="xs" variant="outline" color="gray">{wol.part_of_speech}</Badge>}
      </Group>
      {error && <Text size="sm" c="dimmed">{error}</Text>}
      {wol && wol.senses.length === 0 && !error && (
        <Text size="sm" c="dimmed">{wol.comparison_note || 'The sentences do not make the meaning clear.'}</Text>
      )}
      {wol && wol.senses.length > 0 && (
        <>
          <ol className={wol.senses.length > 1 ? styles.senses : styles.oneSense}>
            {wol.senses.map((sense, i) => {
              const shown = sense.examples.map((n) => ({ n, ex: example(n) })).find((e) => e.ex)
              return (
                <li key={i}>
                  <Text className={styles.definition}>{sense.definition}</Text>
                  {sense.renderings.length > 0 && (
                    <Group gap={4} mt={4} wrap="wrap">
                      <Text size="xs" c="dimmed">English used:</Text>
                      {sense.renderings.map((r) => (
                        <Badge key={r.english} size="sm" variant="light" color="blue" tt="none" fw={500}
                          title={spread(r.count, r.articles)}>
                          {r.english}{r.count > 1 ? ` ×${r.count}` : ''}
                        </Badge>
                      ))}
                    </Group>
                  )}
                  {shown?.ex && (
                    <Box className={styles.example}>
                      <Text className={styles.chuukese} data-reading><Chk text={shown.ex.chuukese} id={`se${i}`} /></Text>
                      <Text className={styles.exampleEnglish}>{shown.ex.english}</Text>
                      <Group gap={8} mt={2}>
                        {shown.ex.citation && <Text className={styles.citation}>{shown.ex.citation}</Text>}
                        <button type="button" className={styles.link} onClick={() => onShow(shown.n)}>
                          see it below
                        </button>
                        {sense.examples.length > 1 && (
                          <Text size="xs" c="dimmed">
                            and {sense.examples.length - 1} more like it
                          </Text>
                        )}
                      </Group>
                    </Box>
                  )}
                </li>
              )
            })}
          </ol>
          {wol.forms.length > 1 && (
            <Text size="xs" c="dimmed" mt={6}>
              Forms seen: <span className={styles.chuukese}><Chk text={wol.forms.join(', ')} id="forms" /></span>
            </Text>
          )}
          <Text size="xs" c="dimmed" mt={6}>
            Worked out by Claude from {plural(wol.sentences_read, 'sentence')} in {plural(wol.articles_read, 'article')} and
            their published English — {confidence(wol.confidence_pct)}.
          </Text>
        </>
      )}
    </Box>
  )
}

export default function WordMeaning({
  word, state, example, onShow, onRetry, onAdded, gloss, stats, practiceCount = 0, onPractice,
}: {
  /** Neighbouring words and years, counted from the results. */
  stats?: WolStats
  /** How many of the sentences can be practised; the button hides at none. */
  practiceCount?: number
  onPractice?: () => void
  /** An entry was added: read the dictionary again (without asking Claude). */
  onAdded: () => void
  word: string
  /** The results' dictionary maps, so every Chuukese word here glosses on hover. */
  gloss?: GlossSource
  state: MeaningState | undefined
  /** The result at a given place in the list, if it has its English. */
  example: (n: number) => MeaningExample | null
  /** Scroll to that result. */
  onShow: (n: number) => void
  onRetry: () => void
}) {
  // The results' maps, plus the entries this panel holds itself: the searched
  // word, each word of a phrase, and the similar headwords.
  const found = state?.status === 'done' ? state.data.dictionary : null
  const source = useMemo<GlossSource | null>(() => {
    if (!gloss) return null
    const dictionary: Dictionary = { ...gloss.dictionary }
    const clean = word.replace(/^["“”]+|["“”]+$/g, '').toLowerCase()
    if (found?.entry && !dictionary[clean]) dictionary[clean] = found.entry
    for (const w of found?.words || []) {
      if (w.entry && !dictionary[w.word.toLowerCase()]) dictionary[w.word.toLowerCase()] = w.entry
    }
    for (const s of found?.similar || []) {
      const key = s.word.toLowerCase()
      if (!dictionary[key]) {
        dictionary[key] = {
          english: s.english, grammar: s.grammar || '', grammar_modifier: null, definition: '',
          status: s.english ? 'translated' : 'untranslated',
        }
      }
    }
    return { ...gloss, dictionary }
  }, [gloss, found, word])

  if (!state) return null
  const clean = word.replace(/^["“”]+|["“”]+$/g, '')
  return (
    <GlossContext.Provider value={source}>
    <Paper withBorder radius="md" p="md" mb="md" className={styles.panel}>
      <Group gap="xs" mb="sm" wrap="wrap">
        <Text size="sm" fw={700} c="dimmed">Meaning of</Text>
        <Text className={styles.word}><Chk text={clean} id="head" /></Text>
        {state.status === 'done' && state.data.wol && state.data.wol.senses.length > 0 && (
          <Badge size="sm" variant="light" color={COMPARISON[state.data.wol.comparison].color}>
            {COMPARISON[state.data.wol.comparison].label}
          </Badge>
        )}
        {onPractice && practiceCount > 0 && (
          <Button
            size="compact-sm" variant="light" ml="auto" onClick={onPractice}
            leftSection={<IconCards size={15} />}
          >
            Practise with {practiceCount} sentence{practiceCount === 1 ? '' : 's'}
          </Button>
        )}
      </Group>

      {(state.status === 'waiting' || state.status === 'loading') && (
        <Group gap={8}>
          <Loader size="xs" />
          <Text size="sm" c="dimmed">
            {state.status === 'waiting'
              ? 'Waiting for the English of these sentences…'
              : 'Reading the sentences for the meaning and the translators’ patterns (about 20 seconds)…'}
          </Text>
        </Group>
      )}

      {state.status === 'failed' && (
        <Alert icon={<IconAlertCircle size={16} />} color="red" variant="light" py={6}>
          <Group justify="space-between" wrap="nowrap">
            <Text size="sm">{state.error}</Text>
            <Button size="compact-xs" variant="subtle" onClick={onRetry}>Try again</Button>
          </Group>
        </Alert>
      )}

      {state.status === 'done' && (
        <>
          <SimpleGrid cols={{ base: 1, md: 2 }} spacing="lg">
            <WolSide wol={state.data.wol} error={state.data.error} example={example} onShow={onShow} />
            <DictionarySide word={clean} dictionary={state.data.dictionary} />
          </SimpleGrid>
          {state.data.wol && state.data.wol.senses.length > 0 && state.data.wol.comparison_note && (
            <Text size="sm" mt="sm" className={styles.note}>{state.data.wol.comparison_note}</Text>
          )}

          <Group justify="flex-end" mt={4}>
            <Button size="compact-xs" variant="subtle" color="gray" onClick={onRetry}>
              {state.data.wol ? 'Work it out again' : 'Try again'}
            </Button>
          </Group>
        </>
      )}
    </Paper>
    {state.status === 'done' && state.data.wol && state.data.wol.senses.length > 0 && (
      <Patterns word={clean} wol={state.data.wol} stats={stats} example={example} onShow={onShow} onAdded={onAdded} />
    )}
    </GlossContext.Provider>
  )
}
