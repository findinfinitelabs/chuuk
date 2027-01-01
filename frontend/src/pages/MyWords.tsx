/**
 * My Words — a learner's own word list.
 *
 * Type a word or phrase in English or Chuukese (or say it in English) and it
 * is added with its other language, found in the dictionary first and
 * translated when the dictionary does not hold it. Every word is a flashcard
 * that comes back after a longer wait each time it is known, and the page
 * keeps count: words, words learned, cards due, and days in a row.
 *
 * A list of pairs (a flashcard set exported from elsewhere) can be pasted in.
 * Everything here belongs to the person signed in.
 */
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ActionIcon, Alert, Anchor, Autocomplete, Badge, Button, Container, Group, Loader, Modal, Paper, Progress, SegmentedControl, Stack, Table, Text,
  TextInput, Textarea, Title, Tooltip, UnstyledButton,
} from '@mantine/core'
import { IconCards, IconCheck, IconChevronDown, IconChevronRight, IconFlame, IconMicrophone, IconPencil, IconPlus, IconTrash, IconUpload, IconX } from '@tabler/icons-react'
import axios from 'axios'
import { useSuggestions } from '../hooks/useSuggestions'
import { useUser } from '../contexts/UserContext'
import EntryDetail from '../components/EntryDetail'
import type { Sense } from '../components/EntryDetail'
import styles from './MyWords.module.css'

interface Word {
  id: string
  chuukese: string
  english: string
  /** dictionary | claude (translated, worth checking) | list (pasted in) | mine (typed or corrected by hand) */
  source: string
  others: string[]
  box: number
  seen: number
  right: number
  due: string | null
  /** How often it is used in the analysed articles, as last counted; null before the first count. */
  used?: Usage | null
  /** The dictionary's entry, sent with the list. */
  dictionary?: Held
}

interface Day { day: string; reviews: number; right: number; added: number }
interface ProgressData { total: number; learned: number; due: number; streak: number; reviews: number; days: Day[] }

const BOXES = 6
const LEARNED_BOX = 3

/** The person's own date, so a day's tally and streak follow their calendar. */
function localDay(): string {
  const d = new Date()
  const two = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`
}

function errorMessage(e: unknown, fallback: string): string {
  if (axios.isAxiosError(e)) return e.response?.data?.error || fallback
  return fallback
}

function isDue(w: Word): boolean {
  return !w.due || new Date(w.due).getTime() <= Date.now()
}

function nextReview(w: Word): string {
  if (isDue(w)) return 'now'
  const days = Math.ceil((new Date(w.due as string).getTime() - Date.now()) / 86400000)
  return days <= 1 ? 'tomorrow' : `in ${days} days`
}

// ── Saying a word ────────────────────────────────────────────────────────────
// Browsers recognise spoken English, not Chuukese, so the microphone takes an
// English word and the Chuukese is found for it.

interface Recognition {
  lang: string
  interimResults: boolean
  maxAlternatives: number
  onresult: ((e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null
  onerror: (() => void) | null
  onend: (() => void) | null
  start: () => void
  stop: () => void
}

function recognition(): Recognition | null {
  const w = window as unknown as { SpeechRecognition?: new () => Recognition; webkitSpeechRecognition?: new () => Recognition }
  const Make = w.SpeechRecognition || w.webkitSpeechRecognition
  return Make ? new Make() : null
}

// ── What the dictionary says ─────────────────────────────────────────────────

interface Entry {
  english?: string; grammar?: string; definition?: string; verified?: boolean
  /** The numbered definitions with their examples, as the Database page shows them. */
  senses?: Sense[]
  form?: string; literal?: string; see_also?: string; grammar_note?: string; notes?: string
}
interface Held { entry: Entry | null; phrase: Entry | null; words: { word: string; entry: Entry | null }[] }

/** The whole entry as the Database page shows it: the numbered definitions,
 *  how the word is built, its spellings, a sentence from wol.jw.org and the
 *  verses of both testaments. */
function EntryLines({ word, entry }: { word: string; entry: Entry }) {
  const senses = entry.senses?.length ? entry.senses : entry.definition ? [{ definition: entry.definition, examples: [] }] : []
  return (
    <>
      <Text size="sm"><b>{entry.english || 'No English given'}</b>{entry.grammar ? <Text span size="xs" c="dimmed"> · {entry.grammar}</Text> : null}{entry.verified ? <Text span size="xs" c="dimmed"> · verified</Text> : null}</Text>
      <EntryDetail entry={{ chuukese_word: word, senses, form: entry.form, literal: entry.literal, see_also: entry.see_also, grammar_note: entry.grammar_note, notes: entry.notes }} />
    </>
  )
}

/** The dictionary's own entry for a word. It comes with the list, so opening
 *  a row shows it at once; it is read here only when the list did not bring it. */
function DictionaryEntry({ word, known }: { word: string; known?: Held }) {
  const [got, setGot] = useState<{ word: string; held?: Held; failed?: string } | null>(null)
  useEffect(() => {
    if (known) return
    let gone = false
    axios.get('/api/my-words/definition', { params: { word } })
      .then((res) => { if (!gone) setGot({ word, held: res.data }) })
      .catch((e) => { if (!gone) setGot({ word, failed: errorMessage(e, 'Could not read the dictionary') }) })
    return () => { gone = true }
  }, [word, known])
  const mine = got && got.word === word ? got : null
  const held = known || mine?.held
  const main = held?.entry || held?.phrase || null
  const parts = (held?.words || []).filter((w) => w.entry)
  return (
    <Stack gap={6}>
      <Text size="xs" fw={700} c="dimmed" tt="uppercase">In the dictionary</Text>
      {mine?.failed ? <Text size="sm" c="red">{mine.failed}</Text>
        : !held ? <Group gap="xs"><Loader size="xs" /><Text size="sm" c="dimmed">Looking it up…</Text></Group>
          : (
            <>
              {main && <EntryLines word={word} entry={main} />}
              {!main && parts.length === 0 && <Text size="sm" c="dimmed">The dictionary has no entry for this.</Text>}
              {!main && parts.length > 0 && <Text size="sm" c="dimmed">The dictionary has no entry for the whole phrase. Word by word:</Text>}
              {parts.length > 0 && (main ? <Text size="xs" c="dimmed" mt={4}>Word by word:</Text> : null)}
              {parts.map((p) => (
                <Text key={p.word} size="sm"><Text span fw={600}>{p.word}</Text> — {p.entry?.english || '?'}{p.entry?.grammar ? <Text span size="xs" c="dimmed"> · {p.entry.grammar}</Text> : null}</Text>
              ))}
            </>
          )}
    </Stack>
  )
}

// ── Where a word is used ─────────────────────────────────────────────────────

interface Usage { count: number; articles: number }
interface UsedSentence { chuukese: string; english: string; spans: [number, number][] }
interface UsedArticle { id: string; title: string; url: string; count: number; sentences: UsedSentence[] }
interface Uses { word: string; count: number; shown: number; articles: UsedArticle[] }

const times = (n: number) => (n === 1 ? 'once' : `${n} times`)
const articlesText = (n: number) => (n === 1 ? '1 article' : `${n} articles`)

/** The sentence with every use of the word bold and marked. */
function Marked({ text, spans }: { text: string; spans: [number, number][] }) {
  const parts: React.ReactNode[] = []
  let at = 0
  spans.forEach(([start, end], i) => {
    if (start > at) parts.push(text.slice(at, start))
    parts.push(<mark key={i} className={styles.hit}>{text.slice(start, end)}</mark>)
    at = end
  })
  parts.push(text.slice(at))
  return <Text className={styles.chk}>{parts}</Text>
}

/** The sentences last read for a word, kept in this browser so the row opens with them at once. */
const usesKey = (id: string) => `myWordUses:${id}`
function keptUses(id: string): Uses | undefined {
  try {
    const kept = JSON.parse(localStorage.getItem(usesKey(id)) || 'null')
    return kept && Array.isArray(kept.articles) ? kept : undefined
  } catch {
    return undefined
  }
}

/** The sentences a word is used in, article by article. The ones kept from
 *  last time show at once; they are read again behind them and replaced if
 *  anything changed. */
function WordUses({ id }: { id: string }) {
  const [got, setGot] = useState<{ id: string; uses?: Uses; failed?: string } | null>(() => ({ id, uses: keptUses(id) }))
  useEffect(() => {
    let gone = false
    axios.get(`/api/my-words/${id}/usage`)
      .then((res) => {
        if (gone) return
        setGot({ id, uses: res.data })
        try { localStorage.setItem(usesKey(id), JSON.stringify(res.data)) } catch { /* a full store only means reading again next time */ }
      })
      // What was kept stays on screen when the new reading fails.
      .catch((e) => { if (!gone) setGot((prev) => (prev?.id === id && prev.uses ? prev : { id, failed: errorMessage(e, 'Could not read the sentences') })) })
    return () => { gone = true }
  }, [id])
  const mine = got && got.id === id ? got : null
  const uses = mine?.uses
  if (mine?.failed) return <Text size="sm" c="red">{mine.failed}</Text>
  if (!uses) return <Group gap="xs"><Loader size="xs" /><Text size="sm" c="dimmed">Reading the sentences…</Text></Group>
  const shown = uses.articles.reduce((n, a) => n + a.sentences.length, 0)
  return (
    <Stack gap="md">
      <Text size="xs" fw={700} c="dimmed" tt="uppercase">Used {times(uses.count)} in {articlesText(uses.articles.length)}</Text>
      {uses.articles.map((a) => (
        <Stack key={a.id} gap={8}>
          <Group gap="xs" wrap="nowrap" align="baseline">
            <Text fw={700} size="sm" className={styles.chk}>{a.title || a.url}</Text>
            <Badge size="xs" variant="light" color="gray">{a.count}</Badge>
          </Group>
          {a.sentences.map((sn, i) => (
            <div key={i} className={styles.use}>
              <Marked text={sn.chuukese} spans={sn.spans} />
              {sn.english && <Text size="sm" c="dimmed">{sn.english}</Text>}
            </div>
          ))}
        </Stack>
      ))}
      {shown < uses.count && uses.shown >= 200 && <Text size="xs" c="dimmed">Only the first sentences are shown.</Text>}
    </Stack>
  )
}

// ── Flashcards ───────────────────────────────────────────────────────────────

/** One question: a word, the side asked for, and the answers to pick from. */
interface Card { word: Word; fromEnglish: boolean; answer: string; choices: string[] }

const CHOICES = 4
const same = (t: string) => t.normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[’'ʻ`-]/g, '').toLowerCase().trim()

function shuffled<T>(list: T[]): T[] {
  const out = [...list]
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1))
    ;[out[i], out[j]] = [out[j], out[i]]
  }
  return out
}

/** The wrong answers come from the person's other words. One that would also
 *  be right (the same word, another accepted answer, or another word with the
 *  same meaning) is never offered as wrong. */
function makeCard(word: Word, fromEnglish: boolean, all: Word[]): Card {
  const side = (w: Word) => (fromEnglish ? w.chuukese : w.english)
  const asked = (w: Word) => (fromEnglish ? w.english : w.chuukese)
  const answer = side(word)
  const taken = new Set([same(answer), ...(word.others || []).map(same)])
  const wrong: string[] = []
  for (const other of shuffled(all)) {
    if (wrong.length >= CHOICES - 1) break
    const text = side(other)
    if (other.id === word.id || !text || taken.has(same(text)) || same(asked(other)) === same(asked(word))) continue
    taken.add(same(text))
    wrong.push(text)
  }
  return { word, fromEnglish, answer, choices: shuffled([answer, ...wrong]) }
}

/** The dictionary's definitions for the right answer, shown once a card is answered. */
function AnswerDefinition({ word }: { word: Word }) {
  const entry = word.dictionary?.entry || word.dictionary?.phrase || null
  const definitions = entry?.senses?.length ? entry.senses.map((sn) => sn.definition).filter(Boolean) : entry?.definition ? [entry.definition] : []
  return (
    <div className={styles.answerNote}>
      <Text size="sm"><Text span fw={700} className={styles.chk}>{word.chuukese}</Text> — {word.english}{entry?.grammar ? <Text span size="xs" c="dimmed"> · {entry.grammar}</Text> : null}</Text>
      {definitions.length === 1 && <Text size="sm" mt={4}>{definitions[0]}</Text>}
      {definitions.length > 1 && (
        <ol className={styles.answerSenses}>
          {definitions.map((d, i) => <li key={i}><Text size="sm">{d}</Text></li>)}
        </ol>
      )}
      {definitions.length === 0 && <Text size="xs" c="dimmed" mt={4}>The dictionary has no definition for this word.</Text>}
    </div>
  )
}

function Flashcards({ words, all, onClose, onAnswered }: { words: Word[]; all: Word[]; onClose: () => void; onAnswered: (w: Word) => void }) {
  // Every other card asks from Chuukese, so both directions are practised.
  const [cards] = useState<Card[]>(() => words.map((w, i) => makeCard(w, i % 2 === 0, all)))
  const [index, setIndex] = useState(0)
  const [picked, setPicked] = useState<string | null>(null)
  const [right, setRight] = useState(0)
  const card = cards[index]

  const pick = (choice: string) => {
    if (!card || picked !== null) return
    const correct = choice === card.answer
    setPicked(choice)
    if (correct) setRight((n) => n + 1)
    axios.post(`/api/my-words/${card.word.id}/answer`, { correct, day: localDay() })
      .then((res) => { if (res.data?.word) onAnswered(res.data.word) })
      .catch(() => { /* practising still works when the answer cannot be recorded */ })
  }
  const next = () => { setPicked(null); setIndex((i) => i + 1) }

  if (!card) {
    return (
      <Stack gap="sm" align="center" py="md">
        <Text fw={700} size="lg">Done for now</Text>
        <Text>You got {right} of {cards.length} right.</Text>
        <Text size="sm" c="dimmed" ta="center">Words you got right come back after a longer wait each time. The others come back tomorrow.</Text>
        <Button onClick={onClose}>Close</Button>
      </Stack>
    )
  }
  const answered = picked !== null
  const wasRight = picked === card.answer
  return (
    <Stack gap="md">
      <Progress value={(index / cards.length) * 100} size="sm" radius="xl" aria-label={`Card ${index + 1} of ${cards.length}`} />
      <div className={styles.card}>
        <Text className={styles.cardAsk}>{card.fromEnglish ? 'How do you say this in Chuukese?' : 'What does this mean?'}</Text>
        <Text className={styles.cardFront}>{card.fromEnglish ? card.word.english : card.word.chuukese}</Text>
      </div>
      <Stack gap={8} role="group" aria-label="Pick the answer">
        {card.choices.map((choice) => {
          const isAnswer = answered && choice === card.answer
          const isWrongPick = answered && choice === picked && !wasRight
          return (
            <UnstyledButton
              key={choice}
              className={`${styles.choice} ${isAnswer ? styles.choiceRight : ''} ${isWrongPick ? styles.choiceWrong : ''}`}
              onClick={() => pick(choice)}
              disabled={answered}
              aria-label={isAnswer ? `${choice}, the right answer` : isWrongPick ? `${choice}, your answer, wrong` : choice}
            >
              <span className={card.fromEnglish ? styles.chk : undefined}>{choice}</span>
              {isAnswer && <IconCheck size={18} aria-hidden />}
              {isWrongPick && <IconX size={18} aria-hidden />}
            </UnstyledButton>
          )
        })}
      </Stack>
      {answered && (
        <>
          <Text size="sm" fw={700} c={wasRight ? 'green.8' : 'red.8'} role="status">{wasRight ? 'Right.' : 'Not this time. The right answer is in green.'}</Text>
          <AnswerDefinition word={card.word} />
          <Group justify="center"><Button onClick={next} autoFocus>{index + 1 < cards.length ? 'Next' : 'Finish'}</Button></Group>
        </>
      )}
      <Text size="xs" c="dimmed" ta="center">Card {index + 1} of {cards.length}</Text>
    </Stack>
  )
}

// ── Page ─────────────────────────────────────────────────────────────────────

/** The list as it was last time, kept in this browser for each person: the
 *  words with their numbers and dictionary entries. The page opens with it at
 *  once and brings it up to date behind the scenes. */
const listKey = (email: string) => `myWords:${email.toLowerCase()}`
function keptList(email: string | null): { words: Word[]; progress: ProgressData | null } | null {
  if (!email) return null
  try {
    const kept = JSON.parse(localStorage.getItem(listKey(email)) || 'null')
    return kept && Array.isArray(kept.words) ? { words: kept.words, progress: kept.progress || null } : null
  } catch {
    return null
  }
}

export default function MyWords() {
  const { email } = useUser()
  const [kept] = useState(() => keptList(email))
  const [words, setWords] = useState<Word[]>(kept?.words || [])
  const [progress, setProgress] = useState<ProgressData | null>(kept?.progress || null)
  const [loading, setLoading] = useState(!kept)
  // True once the server's list has replaced the kept one; only then is it kept again.
  const [fresh, setFresh] = useState(false)
  const [error, setError] = useState('')
  const [text, setText] = useState('')
  const [language, setLanguage] = useState('auto')
  const [adding, setAdding] = useState(false)
  const [added, setAdded] = useState<{ word: Word; already: boolean } | null>(null)
  const [listening, setListening] = useState(false)
  const [session, setSession] = useState<Word[] | null>(null)
  const [editing, setEditing] = useState<Word | null>(null)
  const [editChk, setEditChk] = useState('')
  const [editEn, setEditEn] = useState('')
  const [importOpen, setImportOpen] = useState(false)
  const [importText, setImportText] = useState('')
  const [importFirst, setImportFirst] = useState('chk')
  const [importing, setImporting] = useState(false)
  const [importNote, setImportNote] = useState('')
  const [filter, setFilter] = useState('')
  // How often each word is used in the analysed articles, counted again behind
  // the list; until that arrives each word shows the number kept from last time.
  const [usage, setUsage] = useState<{ usage: Record<string, Usage>; articles: number } | null>(null)
  // One row is open at a time: its dictionary entry or the sentences it is used in.
  const [open, setOpen] = useState<{ id: string; what: 'entry' | 'uses' } | null>(null)
  const toggle = (id: string, what: 'entry' | 'uses') => setOpen((o) => (o && o.id === id && o.what === what ? null : { id, what }))
  const heard = useRef<Recognition | null>(null)
  const canListen = useMemo(() => typeof window !== 'undefined' && !!recognition(), [])

  const load = useCallback(async () => {
    try {
      const res = await axios.get('/api/my-words', { params: { day: localDay() } })
      setWords(res.data?.words || [])
      setProgress(res.data?.progress || null)
      setFresh(true)
      setError('')
    } catch (e) {
      setError(errorMessage(e, 'Could not load your words'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  // Counted after the list is on screen, and again when a word is added or corrected.
  const wordsKey = useMemo(() => words.map((w) => `${w.id}:${w.chuukese}`).join('|'), [words])
  useEffect(() => {
    if (!wordsKey) return
    let gone = false
    axios.get('/api/my-words/usage')
      .then((res) => { if (!gone) setUsage({ usage: res.data?.usage || {}, articles: res.data?.articles || 0 }) })
      .catch(() => { if (!gone) setUsage({ usage: {}, articles: 0 }) })
    return () => { gone = true }
  }, [wordsKey])

  /** `english` comes with a word picked from the dictionary's suggestions: the pair is kept as the dictionary has it. */
  const add = async (value: string, lang: string, english = '') => {
    const typed = value.trim()
    if (!typed || adding) return
    setAdding(true)
    clearSuggestions()
    setError('')
    setAdded(null)
    try {
      const res = await axios.post('/api/my-words', english
        ? { chuukese: typed, english, from_dictionary: true, day: localDay() }
        : { text: typed, language: lang, day: localDay() })
      const word: Word = res.data.word
      setAdded({ word, already: !!res.data.already })
      setText('')
      // The word arrives with its count and dictionary entry, so it is in the
      // list at once; its sentences are read now, ready for when the number is pressed.
      setWords((all) => (all.some((x) => x.id === word.id) ? all : [word, ...all]))
      axios.get(`/api/my-words/${word.id}/usage`)
        .then((uses) => { try { localStorage.setItem(usesKey(word.id), JSON.stringify(uses.data)) } catch { /* read again when opened */ } })
        .catch(() => { /* read again when opened */ })
      await load()
    } catch (e) {
      setError(errorMessage(e, 'Could not add that word'))
    } finally {
      setAdding(false)
    }
  }

  // As a word is typed, the dictionary entries that match it are offered, so
  // the person sees it is already there; picking one adds it as the dictionary has it.
  const addRef = useRef(add)
  addRef.current = add
  const { inputProps, clear: clearSuggestions } = useSuggestions(setText, (word, english) => { setText(word); void addRef.current(word, 'chk', english) })

  const listen = () => {
    if (listening) { heard.current?.stop(); return }
    const r = recognition()
    if (!r) return
    heard.current = r
    r.lang = 'en-US'
    r.interimResults = false
    r.maxAlternatives = 1
    r.onresult = (e) => {
      const said = (e.results[0]?.[0]?.transcript || '').trim().replace(/[.?!]$/, '')
      if (said) { setText(said); void add(said, 'en') }
    }
    r.onerror = () => setListening(false)
    r.onend = () => setListening(false)
    setListening(true)
    r.start()
  }

  const replace = (w: Word) => {
    setWords((all) => all.map((x) => (x.id === w.id ? { ...w, dictionary: w.dictionary ?? x.dictionary } : x)))
    setAdded((a) => (a && a.word.id === w.id ? { ...a, word: w } : a))
  }

  const swapTo = async (w: Word, other: string) => {
    try {
      const res = await axios.patch(`/api/my-words/${w.id}`, { chuukese: other })
      replace({ ...res.data.word, others: [w.chuukese, ...w.others.filter((o) => o !== other)] })
    } catch (e) {
      setError(errorMessage(e, 'Could not change that word'))
    }
  }

  const saveEdit = async () => {
    if (!editing) return
    try {
      const res = await axios.patch(`/api/my-words/${editing.id}`, { chuukese: editChk, english: editEn })
      replace(res.data.word)
      setEditing(null)
    } catch (e) {
      setError(errorMessage(e, 'Could not save the change'))
      setEditing(null)
    }
  }

  const remove = async (w: Word) => {
    try {
      await axios.delete(`/api/my-words/${w.id}`)
      setAdded((a) => (a && a.word.id === w.id ? null : a))
      await load()
    } catch (e) {
      setError(errorMessage(e, 'Could not remove that word'))
    }
  }

  const runImport = async () => {
    setImporting(true)
    setImportNote('')
    try {
      const res = await axios.post('/api/my-words/import', { text: importText, first: importFirst, day: localDay() })
      const { added: n, already, left_out: left } = res.data
      setImportNote(`Added ${n} ${n === 1 ? 'word' : 'words'}.${already ? ` ${already} were already in your list.` : ''}${left ? ` ${left} were left out because the list is full.` : ''}`)
      setImportText('')
      await load()
    } catch (e) {
      setImportNote(errorMessage(e, 'Could not add that list'))
    } finally {
      setImporting(false)
    }
  }

  // Keep the list, with the newest numbers, for the next time the page opens.
  useEffect(() => {
    if (!email || !fresh) return
    try {
      localStorage.setItem(listKey(email), JSON.stringify({ words: words.map((w) => ({ ...w, used: usage?.usage[w.id] ?? w.used })), progress }))
    } catch { /* a full store only means the page loads as before next time */ }
  }, [email, fresh, words, progress, usage])

  const due = useMemo(() => words.filter(isDue), [words])
  const shownWords = useMemo(() => {
    const f = filter.trim().toLowerCase()
    const shown = f ? words.filter((w) => w.chuukese.toLowerCase().includes(f) || w.english.toLowerCase().includes(f)) : words
    // Alphabetical by the Chuukese; accents and capitals do not change the order.
    return [...shown].sort((a, b) => a.chuukese.localeCompare(b.chuukese, undefined, { sensitivity: 'base' }))
  }, [words, filter])
  const most = Math.max(1, ...(progress?.days || []).map((d) => d.reviews + d.added))
  const sourceNote = (w: Word) => (
    w.source === 'claude' ? <Tooltip label="Not in the dictionary. Claude translated it, so check it and correct it if needed."><Badge size="xs" variant="outline" color="gray">translated · check it</Badge></Tooltip>
      : w.source === 'list' ? <Badge size="xs" variant="outline" color="gray">from your list</Badge>
        : w.source === 'mine' ? <Badge size="xs" variant="outline" color="gray">your own</Badge>
          : null
  )

  return (
    <Container size="lg" py="md">
      <Group justify="space-between" align="flex-start" wrap="wrap" gap="xs" mb="md">
        <div>
          <Title order={2}><IconCards size={26} style={{ verticalAlign: 'middle' }} /> My Words</Title>
          <Text c="dimmed" size="sm">Add the words you want to learn. Each one becomes a flashcard that comes back just before you would forget it.</Text>
        </div>
        <Group gap="xs">
          <Button variant="default" leftSection={<IconUpload size={16} />} onClick={() => { setImportOpen(true); setImportNote('') }} data-tour="mywords-import">Paste a list</Button>
          <Button leftSection={<IconCards size={16} />} disabled={due.length === 0} onClick={() => setSession(due.slice(0, 20))} data-tour="mywords-review">
            {due.length ? `Review ${due.length} due` : 'Nothing due'}
          </Button>
        </Group>
      </Group>

      <Paper withBorder p="md" radius="md" mb="md" data-tour="mywords-add">
        <form onSubmit={(e) => { e.preventDefault(); void add(text, language) }}>
          <Group align="flex-end" gap="sm" wrap="wrap">
            <Autocomplete
              label="Add a word or phrase"
              description="In English or Chuukese. Words already in the dictionary appear as you type: pick one to add it as the dictionary has it."
              placeholder="e.g. love, thank you, kinisou"
              value={text}
              {...inputProps}
              style={{ flex: 1, minWidth: 240 }}
              rightSection={canListen ? (
                <Tooltip label={listening ? 'Listening… press to stop' : 'Say an English word (browsers cannot recognise spoken Chuukese)'}>
                  <ActionIcon variant={listening ? 'filled' : 'subtle'} color={listening ? 'red' : 'gray'} onClick={listen} aria-label="Say an English word" aria-pressed={listening}>
                    <IconMicrophone size={16} />
                  </ActionIcon>
                </Tooltip>
              ) : undefined}
            />
            <SegmentedControl
              size="sm" value={language} onChange={setLanguage} aria-label="Which language you are typing"
              data={[{ value: 'auto', label: 'Either' }, { value: 'en', label: 'English' }, { value: 'chk', label: 'Chuukese' }]}
            />
            <Button type="submit" loading={adding} leftSection={<IconPlus size={16} />} disabled={!text.trim()}>Add</Button>
          </Group>
        </form>
        {added && (
          <Alert mt="sm" color="blue" variant="light" py="xs" withCloseButton onClose={() => setAdded(null)}>
            <Text size="sm">
              {added.already ? 'Already in your list: ' : 'Added: '}
              <b>{added.word.chuukese}</b> — {added.word.english} {sourceNote(added.word)}
            </Text>
            {added.word.others.length > 0 && (
              <Group gap={6} mt={4}>
                <Text size="xs" c="dimmed">The dictionary also has:</Text>
                {added.word.others.map((o) => (
                  <Tooltip key={o} label={`Use ${o} instead`}>
                    <Button size="compact-xs" variant="default" onClick={() => void swapTo(added.word, o)}>{o}</Button>
                  </Tooltip>
                ))}
              </Group>
            )}
          </Alert>
        )}
        {error && <Alert mt="sm" color="red" variant="light" py="xs" withCloseButton onClose={() => setError('')}>{error}</Alert>}
      </Paper>

      {progress && (
        <Paper withBorder p="md" radius="md" mb="md" data-tour="mywords-progress">
          <div className={styles.tiles}>
            <div className={styles.tile}><Text className={styles.tileNumber}>{progress.total}</Text><Text className={styles.tileLabel}>words in your list</Text></div>
            <div className={styles.tile}><Text className={styles.tileNumber}>{progress.learned}</Text><Text className={styles.tileLabel}>learned (known {LEARNED_BOX} times running)</Text></div>
            <div className={styles.tile}><Text className={styles.tileNumber}>{progress.due}</Text><Text className={styles.tileLabel}>due for review</Text></div>
            <div className={styles.tile}>
              <Text className={styles.tileNumber}><IconFlame size={22} style={{ verticalAlign: 'baseline' }} color="#376B9A" /> {progress.streak}</Text>
              <Text className={styles.tileLabel}>{progress.streak === 1 ? 'day' : 'days'} in a row</Text>
            </div>
          </div>
          <Text size="xs" c="dimmed" mt="md" mb={4}>The last 14 days: words added and cards reviewed each day</Text>
          <div className={styles.days} role="img" aria-label={`Activity over the last 14 days: ${progress.days.map((d) => `${d.day} ${d.reviews + d.added}`).join(', ')}`}>
            {progress.days.map((d, i) => {
              const n = d.reviews + d.added
              return (
                <Tooltip key={d.day} label={`${d.day}: ${d.added} added, ${d.reviews} reviewed${d.reviews ? ` (${d.right} known)` : ''}`}>
                  <div className={styles.day}>
                    <div className={`${styles.bar} ${n ? styles.barActive : ''} ${i === progress.days.length - 1 ? styles.barToday : ''}`} style={{ height: n ? `${Math.max((n / most) * 100, 8)}%` : undefined }} />
                  </div>
                </Tooltip>
              )
            })}
          </div>
        </Paper>
      )}

      <Paper withBorder p="md" radius="md" data-tour="mywords-list">
        <Group justify="space-between" mb="sm" wrap="wrap" gap="xs">
          <Text fw={700}>Your words{words.length ? ` (${words.length})` : ''}</Text>
          {words.length > 8 && <TextInput size="xs" placeholder="Find in your list" value={filter} onChange={(e) => setFilter(e.currentTarget.value)} aria-label="Find in your list" w={200} />}
        </Group>
        {loading ? <Group justify="center" py="md"><Loader size="sm" /></Group>
          : words.length === 0 ? <Text size="sm" c="dimmed">No words yet. Add your first one above.</Text>
            : (
              <Table.ScrollContainer minWidth={600}>
                <Table verticalSpacing={6} highlightOnHover>
                  <Table.Thead>
                    <Table.Tr><Table.Th>Chuukese</Table.Th><Table.Th>English</Table.Th><Table.Th><Tooltip label="Times used in the analysed articles. Press a number to read the sentences."><span>Used</span></Tooltip></Table.Th><Table.Th>How well you know it</Table.Th><Table.Th>Next review</Table.Th><Table.Th /></Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {shownWords.map((w) => {
                      const used = usage?.usage[w.id] ?? w.used
                      const opened = open?.id === w.id ? open.what : null
                      return (
                      <Fragment key={w.id}>
                      <Table.Tr>
                        <Table.Td>
                          <Text span className={styles.chk}>{w.chuukese}</Text> {sourceNote(w)}
                        </Table.Td>
                        <Table.Td>
                          <UnstyledButton className={styles.expand} onClick={() => toggle(w.id, 'entry')} aria-expanded={opened === 'entry'} aria-label={`${w.english}. ${opened === 'entry' ? 'Hide' : 'Show'} the dictionary entry for ${w.chuukese}`}>
                            {opened === 'entry' ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}
                            <span>{w.english}</span>
                          </UnstyledButton>
                        </Table.Td>
                        <Table.Td>
                          {!used ? <Text span size="sm" c="dimmed" aria-label="Not counted yet">…</Text>
                            : used.count > 0 ? (
                              <Tooltip label={`Used ${times(used.count)} in ${articlesText(used.articles)}. Press to ${opened === 'uses' ? 'hide' : 'read'} the sentences.`}>
                                <Anchor component="button" type="button" fw={700} onClick={() => toggle(w.id, 'uses')} aria-expanded={opened === 'uses'}>{used.count}</Anchor>
                              </Tooltip>
                            ) : <Text span size="sm" c="dimmed">0</Text>}
                        </Table.Td>
                        <Table.Td>
                          <span className={styles.boxes} role="img" aria-label={`Step ${w.box + 1} of ${BOXES}`}>
                            {Array.from({ length: BOXES }, (_, i) => <span key={i} className={`${styles.boxDot} ${i <= w.box && w.seen > 0 ? styles.boxDotOn : ''}`} />)}
                          </span>
                          {w.box >= LEARNED_BOX && <Text span size="xs" c="dimmed" ml={6}>learned</Text>}
                        </Table.Td>
                        <Table.Td><Text size="sm" c="dimmed">{nextReview(w)}</Text></Table.Td>
                        <Table.Td>
                          <Group gap={4} wrap="nowrap" justify="flex-end">
                            <Tooltip label="Correct this word"><ActionIcon variant="subtle" color="gray" aria-label={`Correct ${w.chuukese}`} onClick={() => { setEditing(w); setEditChk(w.chuukese); setEditEn(w.english) }}><IconPencil size={15} /></ActionIcon></Tooltip>
                            <Tooltip label="Remove from your list"><ActionIcon variant="subtle" color="gray" aria-label={`Remove ${w.chuukese}`} onClick={() => void remove(w)}><IconTrash size={15} /></ActionIcon></Tooltip>
                          </Group>
                        </Table.Td>
                      </Table.Tr>
                      {opened && (
                        <Table.Tr className={styles.openRow}>
                          <Table.Td colSpan={6}>
                            {opened === 'entry' ? <DictionaryEntry word={w.chuukese} known={w.dictionary} /> : <WordUses key={w.id} id={w.id} />}
                          </Table.Td>
                        </Table.Tr>
                      )}
                      </Fragment>
                      )
                    })}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>
            )}
      </Paper>

      <Modal opened={!!session} onClose={() => { setSession(null); void load() }} size="md" title={<Text fw={700}>Review your words</Text>}>
        {/* Mounted afresh each time it opens, so every run starts at the first card. */}
        {session && <Flashcards words={session} all={words} onClose={() => { setSession(null); void load() }} onAnswered={replace} />}
      </Modal>

      <Modal opened={!!editing} onClose={() => setEditing(null)} title={<Text fw={700}>Correct this word</Text>}>
        <Stack gap="sm">
          <TextInput label="Chuukese" value={editChk} onChange={(e) => setEditChk(e.currentTarget.value)} />
          <TextInput label="English" value={editEn} onChange={(e) => setEditEn(e.currentTarget.value)} />
          <Group justify="flex-end" gap="xs">
            <Button variant="default" onClick={() => setEditing(null)}>Cancel</Button>
            <Button onClick={() => void saveEdit()} disabled={!editChk.trim() || !editEn.trim()}>Save</Button>
          </Group>
        </Stack>
      </Modal>

      <Modal opened={importOpen} onClose={() => setImportOpen(false)} size="lg" title={<Text fw={700}>Paste a list of words</Text>}>
        <Stack gap="sm">
          <Text size="sm">
            Paste a list of pairs. Either one pair on each line with a tab or “ - ” between the two languages, or the way a
            flashcard page copies: one side on a line, the other on the next line, and an empty line between cards. For a
            Quizlet set you may use, select its list of terms on the page, copy it, and paste it here.
          </Text>
          <Text size="xs" c="dimmed">The words go into your own list only, exactly as written, so look them over afterwards and remove what you do not want. They are not added to the shared dictionary.</Text>
          <SegmentedControl value={importFirst} onChange={setImportFirst} data={[{ value: 'chk', label: 'Chuukese comes first on each line' }, { value: 'en', label: 'English comes first' }]} />
          <Textarea autosize minRows={8} maxRows={16} placeholder={'ran annim\thello\nkinisou\tthank you'} value={importText} onChange={(e) => setImportText(e.currentTarget.value)} aria-label="The list" />
          {importNote && <Alert color="blue" variant="light" py="xs">{importNote}</Alert>}
          <Group justify="flex-end" gap="xs">
            <Button variant="default" onClick={() => setImportOpen(false)}>Close</Button>
            <Button onClick={() => void runImport()} loading={importing} disabled={!importText.trim()}>Add these words</Button>
          </Group>
        </Stack>
      </Modal>
    </Container>
  )
}
