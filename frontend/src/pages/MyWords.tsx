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
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ActionIcon, Alert, Autocomplete, Badge, Button, Container, Group, Loader, Modal, Paper, Popover, Progress, SegmentedControl, Stack, Table, Text,
  TextInput, Textarea, Title, Tooltip,
} from '@mantine/core'
import { IconCards, IconCheck, IconFlame, IconInfoCircle, IconMicrophone, IconPencil, IconPlus, IconTrash, IconUpload, IconX } from '@tabler/icons-react'
import axios from 'axios'
import { useSuggestions } from '../hooks/useSuggestions'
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

interface Entry { english?: string; grammar?: string; definition?: string; verified?: boolean }
interface Held { entry: Entry | null; phrase: Entry | null; words: { word: string; entry: Entry | null }[] }

function EntryLines({ entry }: { entry: Entry }) {
  return (
    <>
      <Text size="sm"><b>{entry.english || 'No English given'}</b>{entry.grammar ? <Text span size="xs" c="dimmed"> · {entry.grammar}</Text> : null}</Text>
      {entry.definition && <Text size="sm" style={{ whiteSpace: 'pre-line' }}>{entry.definition}</Text>}
    </>
  )
}

/** The info button on a word: the dictionary's own entry, read when it is opened. */
function Definition({ word }: { word: string }) {
  const [opened, setOpened] = useState(false)
  const [held, setHeld] = useState<Held | null>(null)
  const [failed, setFailed] = useState('')
  const open = () => {
    setOpened((o) => !o)
    if (held || opened) return
    setFailed('')
    axios.get('/api/my-words/definition', { params: { word } })
      .then((res) => setHeld(res.data))
      .catch((e) => setFailed(errorMessage(e, 'Could not read the dictionary')))
  }
  const main = held?.entry || held?.phrase || null
  const parts = (held?.words || []).filter((w) => w.entry)
  return (
    <Popover opened={opened} onChange={setOpened} width={340} position="bottom-start" withArrow shadow="md">
      <Popover.Target>
        <Tooltip label="What the dictionary says">
          <ActionIcon variant="subtle" color="blue" aria-label={`What the dictionary says about ${word}`} aria-expanded={opened} onClick={open}>
            <IconInfoCircle size={16} />
          </ActionIcon>
        </Tooltip>
      </Popover.Target>
      <Popover.Dropdown>
        <Stack gap={6}>
          <Text size="xs" fw={700} c="dimmed" tt="uppercase">In the dictionary</Text>
          <Text className={styles.chk}>{word}</Text>
          {failed ? <Text size="sm" c="red">{failed}</Text>
            : !held ? <Group gap="xs"><Loader size="xs" /><Text size="sm" c="dimmed">Looking it up…</Text></Group>
              : (
                <>
                  {main && <EntryLines entry={main} />}
                  {!main && parts.length === 0 && <Text size="sm" c="dimmed">The dictionary has no entry for this.</Text>}
                  {!main && parts.length > 0 && <Text size="sm" c="dimmed">The dictionary has no entry for the whole phrase. Word by word:</Text>}
                  {parts.length > 0 && (main ? <Text size="xs" c="dimmed" mt={4}>Word by word:</Text> : null)}
                  {parts.map((p) => (
                    <Text key={p.word} size="sm"><Text span fw={600}>{p.word}</Text> — {p.entry?.english || '?'}{p.entry?.grammar ? <Text span size="xs" c="dimmed"> · {p.entry.grammar}</Text> : null}</Text>
                  ))}
                </>
              )}
        </Stack>
      </Popover.Dropdown>
    </Popover>
  )
}

// ── Flashcards ───────────────────────────────────────────────────────────────

function Flashcards({ words, onClose, onAnswered }: { words: Word[]; onClose: () => void; onAnswered: (w: Word) => void }) {
  const [index, setIndex] = useState(0)
  const [shown, setShown] = useState(false)
  const [right, setRight] = useState(0)
  const word = words[index]

  const answer = (correct: boolean) => {
    if (!word) return
    if (correct) setRight((n) => n + 1)
    axios.post(`/api/my-words/${word.id}/answer`, { correct, day: localDay() })
      .then((res) => { if (res.data?.word) onAnswered(res.data.word) })
      .catch(() => { /* practising still works when the answer cannot be recorded */ })
    setShown(false)
    setIndex((i) => i + 1)
  }

  if (!word) {
    return (
      <Stack gap="sm" align="center" py="md">
        <Text fw={700} size="lg">Done for now</Text>
        <Text>You knew {right} of {words.length}.</Text>
        <Text size="sm" c="dimmed" ta="center">Words you knew come back after a longer wait each time. The others come back tomorrow.</Text>
        <Button onClick={onClose}>Close</Button>
      </Stack>
    )
  }
  // Every other card asks from Chuukese, so both directions are practised.
  const fromEnglish = index % 2 === 0
  return (
    <Stack gap="md">
      <Progress value={(index / words.length) * 100} size="sm" radius="xl" aria-label={`Card ${index + 1} of ${words.length}`} />
      <div className={styles.card}>
        <Text className={styles.cardAsk}>{fromEnglish ? 'How do you say this in Chuukese?' : 'What does this mean?'}</Text>
        <Text className={styles.cardFront}>{fromEnglish ? word.english : word.chuukese}</Text>
        {shown && <Text className={styles.cardBack}>{fromEnglish ? word.chuukese : word.english}</Text>}
      </div>
      {shown ? (
        <Group justify="center" gap="sm">
          <Button variant="default" leftSection={<IconX size={16} />} onClick={() => answer(false)}>Not yet</Button>
          <Button leftSection={<IconCheck size={16} />} onClick={() => answer(true)} autoFocus>I knew it</Button>
        </Group>
      ) : (
        <Group justify="center"><Button onClick={() => setShown(true)} autoFocus>Show the answer</Button></Group>
      )}
      <Text size="xs" c="dimmed" ta="center">Card {index + 1} of {words.length}</Text>
    </Stack>
  )
}

// ── Page ─────────────────────────────────────────────────────────────────────

export default function MyWords() {
  const [words, setWords] = useState<Word[]>([])
  const [progress, setProgress] = useState<ProgressData | null>(null)
  const [loading, setLoading] = useState(true)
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
  const heard = useRef<Recognition | null>(null)
  const canListen = useMemo(() => typeof window !== 'undefined' && !!recognition(), [])

  const load = useCallback(async () => {
    try {
      const res = await axios.get('/api/my-words', { params: { day: localDay() } })
      setWords(res.data?.words || [])
      setProgress(res.data?.progress || null)
      setError('')
    } catch (e) {
      setError(errorMessage(e, 'Could not load your words'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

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
      setAdded({ word: res.data.word, already: !!res.data.already })
      setText('')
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
    setWords((all) => all.map((x) => (x.id === w.id ? w : x)))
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

  const due = useMemo(() => words.filter(isDue), [words])
  const shownWords = useMemo(() => {
    const f = filter.trim().toLowerCase()
    return f ? words.filter((w) => w.chuukese.toLowerCase().includes(f) || w.english.toLowerCase().includes(f)) : words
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
              <Table.ScrollContainer minWidth={520}>
                <Table verticalSpacing={6} highlightOnHover>
                  <Table.Thead>
                    <Table.Tr><Table.Th>Chuukese</Table.Th><Table.Th>English</Table.Th><Table.Th>How well you know it</Table.Th><Table.Th>Next review</Table.Th><Table.Th /></Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {shownWords.map((w) => (
                      <Table.Tr key={w.id}>
                        <Table.Td>
                          <Group gap={4} wrap="nowrap">
                            <Definition key={w.chuukese} word={w.chuukese} />
                            <Text span className={styles.chk}>{w.chuukese}</Text> {sourceNote(w)}
                          </Group>
                        </Table.Td>
                        <Table.Td>{w.english}</Table.Td>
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
                    ))}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>
            )}
      </Paper>

      <Modal opened={!!session} onClose={() => { setSession(null); void load() }} size="md" title={<Text fw={700}>Review your words</Text>}>
        {/* Mounted afresh each time it opens, so every run starts at the first card. */}
        {session && <Flashcards words={session} onClose={() => { setSession(null); void load() }} onAnswered={replace} />}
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
