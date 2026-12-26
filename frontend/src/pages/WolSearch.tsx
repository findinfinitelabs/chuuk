import { useState, useEffect, useCallback, useMemo, useRef } from 'react'
import {
  Container, Title, Text, TextInput, Button, Stack, Card, Group, Badge,
  Loader, Alert, Paper, Tabs, Select, Anchor, ScrollArea, Divider,
  Box, NavLink as MantineNavLink, ActionIcon,
} from '@mantine/core'
import {
  IconSearch, IconAlertCircle, IconExternalLink, IconBooks,
  IconUser, IconQuote, IconHistory, IconTrash, IconDatabase, IconBookmark, IconCards,
} from '@tabler/icons-react'
import axios from 'axios'
import { GlossedWords, GlossCard, GlossLegend } from '../components/GlossedText'
import type { Dictionary, SimilarMap, Gloss } from '../components/GlossedText'
import type { PhraseMap } from '../components/glossUtils'
import styles from './WolSearch.module.css'
import AddToTalk from '../components/AddToTalk'
import WordMeaning from '../components/WordMeaning'
import type { MeaningState } from '../components/WordMeaning'
import Practice from '../components/Practice'
import { PhraseBankDrawer } from '../components/PhraseBank'
import { practiceCards, wolStats } from '../components/wolStats'
import type { PracticeCard } from '../components/wolStats'

// ── Types ─────────────────────────────────────────────────────────────────────

/** A run of text within a sentence; `match` marks the searched term. */
interface Segment {
  text: string
  match: boolean
}

interface Reference {
  raw: string | null
  pub: string | null
  year: number | null
  month: number | null
  day: number | null
  pages: string | null
  title: string | null
}

interface Subject {
  subject: string
  marker: string
  tense: string | null
  kind: 'pronoun' | 'possessive' | 'name'
  standalone?: string
}

/** The same passage in the English edition of the publication. */
interface English {
  /** The lined-up sentence(s), or the whole paragraph when they could not be lined up. */
  text: string
  /** Every sentence of the English paragraph (absent for Bible verses). */
  sentences?: string[]
  /** First and last index into `sentences` that match the Chuukese. */
  match?: [number, number] | null
  scope: 'sentence' | 'paragraph' | 'verse'
  title: string | null
  /** e.g. "w00 12/1 pp. 14-19", or "Acts 2:26" for Bible text. */
  citation: string | null
  publication: string | null
  link: string
}

interface WolResult {
  text: string
  segments: Segment[]
  title: string | null
  link: string | null
  docId?: string | null
  verseIds?: string[]
  reference: Reference
  citation: string | null
  subject?: Subject | null
  /** undefined while loading, null when WOL has no English for it. */
  english?: English | null
}

interface SubjectCount {
  subject: string
  count: number
}

interface WolResponse {
  query: string
  results: WolResult[]
  totalFound: number
  pagesFetched: number
  /** Most frequent first. A list, not a map, so the order survives JSON. */
  subjectCounts?: SubjectCount[]
  /** Every word in the results that our Cosmos dictionary knows about. */
  dictionary?: Dictionary
  /** For words we don't hold: related entries we do, alphabetically. */
  similar?: SimilarMap
  /** Multi-word headwords occurring in the results. */
  phrases?: PhraseMap
}

/** One row in the saved-search sidebar. */
interface SavedSearch {
  id: string
  query: string
  mode: 'sentences' | 'verbs'
  sort: string
  pages: number
  result_count: number
  dictionary_count: number
  similar_count: number
  created_at?: string
  updated_at?: string
  created_by?: string
}

// ── Helpers ───────────────────────────────────────────────────────────────────

const MONTHS = ['', 'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

/** "Apr 2001" / "2017" / "undated" */
function formatDate(ref: Reference): string {
  if (!ref.year) return 'undated'
  if (ref.month) return `${MONTHS[ref.month]} ${ref.year}`
  return String(ref.year)
}

/** Pull the server's error message off a failed request, if there is one. */
function errorMessage(e: unknown, fallback: string): string {
  if (axios.isAxiosError(e)) return e.response?.data?.error || fallback
  return fallback
}

type Mode = 'sentences' | 'verbs'

/** The sentences that already have their English, numbered by their place in
 *  the results, which is how the meaning names its examples. */
function meaningItems(results: WolResult[]) {
  return results
    .map((r, id) => ({
      id,
      chuukese: r.text,
      english: r.english?.text || '',
      scope: r.english?.scope,
      // The English paragraph, so the sentence is read in its context.
      paragraph: r.english?.sentences?.join(' ') || '',
      title: r.title || '',
      // Which article it is from: patterns are counted article by article.
      article: r.docId || r.title || r.citation || '',
    }))
    .filter((it) => it.english)
    .slice(0, 40)
}

/** How many scriptures and how many paragraphs are shown in full before the
 *  rest of a long list is reduced to links. */
const FEATURED_EACH = 2

/** The places in the list shown in full: the first couple of scriptures and
 *  the first couple of paragraphs from publications. */
function featured(results: WolResult[]): Set<number> {
  const pick = new Set<number>()
  let verses = 0
  let paragraphs = 0
  results.forEach((r, i) => {
    if (r.verseIds?.length) { if (verses++ < FEATURED_EACH) pick.add(i) }
    else if (paragraphs++ < FEATURED_EACH) pick.add(i)
  })
  return pick
}

const SUBJECT_COLOR: Record<Subject['kind'], string> = {
  pronoun: 'blue',
  possessive: 'grape',
  name: 'teal',
}

/** Renders the sentence: every word tinted by its dictionary status, and the
 *  searched term marked on top of that. */
function Sentence({
  segments, dictionary, similar, phrases = {}, onGloss,
}: {
  segments: Segment[]
  dictionary: Dictionary
  similar: SimilarMap
  phrases?: PhraseMap
  onGloss: (g: Gloss | null) => void
}) {
  return (
    <Text className={styles.sentence}>
      {segments.map((seg, si) => {
        const body = (
          <GlossedWords
            text={seg.text}
            dictionary={dictionary}
            similar={similar}
            phrases={phrases}
            onGloss={onGloss}
            keyPrefix={`${si}-`}
          />
        )
        return seg.match ? (
          <mark key={si} className={styles.hit}>{body}</mark>
        ) : (
          <span key={si}>{body}</span>
        )
      })}
    </Text>
  )
}

const Legend = GlossLegend

/** The English equivalent and its reference, shown under the Chuukese. */
function EnglishBlock({ english }: { english: English | null | undefined }) {
  const [context, setContext] = useState(false)

  if (english === undefined) {
    return (
      <Group gap={6} className={styles.english}>
        <Loader size={12} />
        <Text size="xs" c="dimmed">Finding the English…</Text>
      </Group>
    )
  }
  if (english === null) {
    return (
      <Text size="xs" c="dimmed" className={styles.english}>
        No English equivalent found on WOL.
      </Text>
    )
  }

  const { sentences, match } = english
  const hasContext = english.scope === 'sentence' && !!sentences && !!match && sentences.length > 1

  return (
    <Box className={styles.english}>
      <Text className={styles.englishText}>
        {hasContext && context ? (
          sentences!.map((s, i) => (
            <span key={i}>
              {i > 0 && ' '}
              <span className={i >= match![0] && i <= match![1] ? styles.englishMatch : styles.englishContext}>
                {s}
              </span>
            </span>
          ))
        ) : (
          english.text
        )}
        {hasContext && (
          <button type="button" className={styles.contextToggle} onClick={() => setContext(!context)}>
            {context ? 'hide paragraph' : 'show paragraph'}
          </button>
        )}
      </Text>
      <Group gap="xs" wrap="wrap" mt={4}>
        <Badge variant="light" color="cyan" size="xs">English</Badge>
        {english.scope === 'paragraph' && (
          <Text size="xs" c="dimmed" fs="italic">whole paragraph — sentence could not be lined up</Text>
        )}
        {english.citation && (
          <Text size="xs" c="dimmed" className={styles.citation}>{english.citation}</Text>
        )}
        {(english.title || english.publication) && (
          <Text size="xs" c="dimmed">
            {[english.title, english.publication].filter(Boolean).join(' · ')}
          </Text>
        )}
        <Anchor href={english.link} target="_blank" rel="noopener noreferrer" size="xs">
          <Group gap={4} wrap="nowrap">
            <IconExternalLink size={13} />
            Open English
          </Group>
        </Anchor>
      </Group>
    </Box>
  )
}

/** Citation, date and source link shared by both tabs. */
function ResultMeta({ result }: { result: WolResult }) {
  const { reference: ref } = result
  return (
    <Group gap="xs" wrap="wrap" mt="xs">
      <Badge variant="light" color={ref.year ? 'blue' : 'gray'} size="sm">
        {formatDate(ref)}
      </Badge>
      {ref.pub && <Badge variant="outline" size="sm">{ref.pub}</Badge>}
      {ref.pages && <Text size="xs" c="dimmed">p. {ref.pages}</Text>}
      {result.citation && (
        <Text size="xs" c="dimmed" className={styles.citation}>{result.citation}</Text>
      )}
      {result.link && (
        <Anchor href={result.link} target="_blank" rel="noopener noreferrer" size="xs">
          <Group gap={4} wrap="nowrap">
            <IconExternalLink size={13} />
            Open on WOL
          </Group>
        </Anchor>
      )}
    </Group>
  )
}

/** Saved searches. Reopening one costs a single database read instead of a
 *  live round trip to WOL. */
function HistorySidebar({
  saved, activeId, loading, error, onSelect, onDelete,
}: {
  saved: SavedSearch[]
  activeId: string | null
  loading: boolean
  error: string
  onSelect: (s: SavedSearch) => void
  onDelete: (id: string) => void
}) {
  return (
    <Box style={{ width: 250, flexShrink: 0 }} data-tour="history">
      <Paper withBorder radius="md" p="sm" style={{ position: 'sticky', top: 16 }}>
        <Group gap={6} mb="sm">
          <IconHistory size={16} color="#7c55de" />
          <Text size="sm" fw={700} c="violet.8">Saved Searches</Text>
          {loading && <Loader size="xs" style={{ marginLeft: 'auto' }} />}
        </Group>
        <Divider mb="sm" />
        {error && <Text size="xs" c="red" mb="xs">{error}</Text>}
        <ScrollArea h={520} type="auto">
          {saved.length === 0 && !loading && (
            <Text size="xs" c="dimmed" ta="center" py="md">
              Searches you run are saved here automatically.
            </Text>
          )}
          {saved.map((item) => (
            <Box key={item.id} mb={4} style={{ position: 'relative' }}>
              <MantineNavLink
                label={
                  <Stack gap={2}>
                    <Text
                      size="xs"
                      fw={700}
                      lineClamp={2}
                      c={activeId === item.id ? 'violet.9' : undefined}
                    >
                      {item.query}
                    </Text>
                    <Group gap={4} mt={2}>
                      <Badge size="xs" variant="light" color={item.mode === 'verbs' ? 'teal' : 'violet'}>
                        {item.mode === 'verbs' ? 'verbs' : 'sentences'}
                      </Badge>
                      <Badge size="xs" variant="light" color="blue">{item.result_count}</Badge>
                      {item.dictionary_count > 0 && (
                        <Badge size="xs" variant="dot" color="green">{item.dictionary_count}</Badge>
                      )}
                    </Group>
                    {item.updated_at && (
                      <Text size="xs" c="dimmed">
                        {new Date(item.updated_at).toLocaleDateString()}
                      </Text>
                    )}
                  </Stack>
                }
                active={activeId === item.id}
                onClick={() => onSelect(item)}
                style={{ borderRadius: 6, paddingRight: 30 }}
              />
              <ActionIcon
                size="xs"
                color="red"
                variant="subtle"
                style={{ position: 'absolute', top: 8, right: 4 }}
                onClick={(e) => { e.stopPropagation(); onDelete(item.id) }}
                aria-label={`Delete saved search ${item.query}`}
              >
                <IconTrash size={12} />
              </ActionIcon>
            </Box>
          ))}
        </ScrollArea>
      </Paper>
    </Box>
  )
}

// ── Page ──────────────────────────────────────────────────────────────────────

function WolSearch() {
  const [tab, setTab] = useState<string | null>('sentences')

  // Sentence search
  const [query, setQuery] = useState('')
  const [sort, setSort] = useState<string | null>('newest')
  const [pages, setPages] = useState<string | null>('2')
  const [data, setData] = useState<WolResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  // Verb examples
  const [verb, setVerb] = useState('')
  const [verbData, setVerbData] = useState<WolResponse | null>(null)
  const [verbLoading, setVerbLoading] = useState(false)
  const [verbError, setVerbError] = useState('')
  const [subjectFilter, setSubjectFilter] = useState<string | null>(null)

  // Shared by both tabs: the word gloss that follows the cursor.
  const [gloss, setGloss] = useState<Gloss | null>(null)

  // Saved-search sidebar
  const [saved, setSaved] = useState<SavedSearch[]>([])
  const [savedLoading, setSavedLoading] = useState(false)
  const [savedError, setSavedError] = useState('')
  const [activeId, setActiveId] = useState<string | null>(null)
  const [fromSaved, setFromSaved] = useState(false)

  const refreshSaved = useCallback(async () => {
    setSavedLoading(true)
    try {
      const res = await axios.get('/api/wol/searches')
      setSaved(Array.isArray(res.data) ? res.data : [])
      setSavedError('')
    } catch (e) {
      setSavedError(errorMessage(e, 'Could not load saved searches'))
    } finally {
      setSavedLoading(false)
    }
  }, [])

  useEffect(() => { refreshSaved() }, [refreshSaved])

  /** Persist a completed search so it can be reopened without hitting WOL. */
  const persist = useCallback(async (
    mode: 'sentences' | 'verbs',
    payload: WolResponse,
    term: string,
    saved?: { sort: string; pages: number },
  ) => {
    if (!payload.results?.length) return
    try {
      const res = await axios.post('/api/wol/searches', {
        query: term,
        mode,
        sort: saved?.sort ?? (mode === 'sentences' ? sort : 'newest'),
        pages: saved?.pages ?? (Number(pages) || 2),
        results: payload.results,
        dictionary: payload.dictionary || {},
        similar: payload.similar || {},
        phrases: payload.phrases || {},
        subjectCounts: payload.subjectCounts || [],
      })
      if (res.data?.id) setActiveId(res.data.id)
      refreshSaved()
    } catch {
      // Saving is a convenience; a failure must not disturb the results on screen.
    }
  }, [sort, pages, refreshSaved])

  // Bumped by every new search or reopen, so English still arriving for an
  // older result list is dropped instead of being merged into the new one.
  const englishRun = useRef(0)

  // What the searched word means, per tab: from the sentences and from our
  // dictionary. Asked for once the English is in, since that is the evidence.
  const [meaning, setMeaning] = useState<Partial<Record<Mode, MeaningState>>>({})
  const meaningRun = useRef(0)

  const explain = useCallback(async (mode: Mode, term: string, results: WolResult[], fresh = false, quiet = false) => {
    const run = ++meaningRun.current
    // Quiet: a re-read after an entry was added keeps the panel on screen.
    if (!quiet) setMeaning((m) => ({ ...m, [mode]: { status: 'loading' } }))
    try {
      const res = await axios.post('/api/wol/meaning', { query: term, mode, items: meaningItems(results), fresh })
      if (run !== meaningRun.current) return
      setMeaning((m) => ({ ...m, [mode]: { status: 'done', data: res.data } }))
    } catch (e) {
      if (run !== meaningRun.current || quiet) return
      setMeaning((m) => ({ ...m, [mode]: { status: 'failed', error: errorMessage(e, 'Could not work out the meaning') } }))
    }
  }, [])

  // Sentence results opened in full beyond the featured few (by place in the
  // list); `all` opens every one. Cleared when another search is shown.
  const [opened, setOpened] = useState<{ all: boolean; places: Set<number> }>({ all: false, places: new Set() })
  const closeResults = () => setOpened({ all: false, places: new Set() })
  const openResult = (n: number) => setOpened((o) => (o.places.has(n) ? o : { ...o, places: new Set(o.places).add(n) }))

  // Practice cards on screen (null: closed), the count of my cards due for
  // review, and the phrase bank drawer.
  const [practice, setPractice] = useState<{ title: string; cards: PracticeCard[] } | null>(null)
  const [due, setDue] = useState(0)
  const [bankOpen, setBankOpen] = useState(false)

  const refreshDue = useCallback(() => {
    axios.get('/api/practice/due').then((r) => setDue(r.data?.due || 0)).catch(() => { /* the count is a convenience */ })
  }, [])
  useEffect(() => { refreshDue() }, [refreshDue])

  const reviewDue = async () => {
    try {
      const res = await axios.get('/api/practice/due')
      setDue(res.data?.due || 0)
      setPractice({ title: 'Review: cards due today', cards: res.data?.cards || [] })
    } catch {
      setPractice({ title: 'Review: cards due today', cards: [] })
    }
  }

  /** Bring a result into view and mark it for a moment. */
  const showResult = (mode: Mode, n: number) => {
    if (mode === 'verbs') setSubjectFilter(null)
    else openResult(n)
    // After the render that may have just restored a filtered-out card.
    window.setTimeout(() => {
      const el = document.getElementById(`wol-${mode}-${n}`)
      if (!el) return
      el.scrollIntoView({ behavior: 'smooth', block: 'center' })
      el.classList.remove('meaning-flash')
      void el.offsetWidth
      el.classList.add('meaning-flash')
    }, 0)
  }

  const exampleFrom = (results: WolResult[] | undefined) => (n: number) => {
    const r = results?.[n]
    return r?.english ? { chuukese: r.text, english: r.english.text, citation: r.citation } : null
  }

  /** Look up the English for every result still missing it, updating the cards
   *  batch by batch, then save the search again so a reopen has it too. */
  const fillEnglish = useCallback(async (
    mode: 'sentences' | 'verbs',
    payload: WolResponse,
    term: string,
    saved?: { sort: string; pages: number },
  ) => {
    const run = ++englishRun.current
    meaningRun.current++
    setMeaning((m) => ({ ...m, [mode]: { status: 'waiting' } }))
    const setter = mode === 'verbs' ? setVerbData : setData
    const results = [...payload.results]
    const todo = results.map((r, i) => (r.english === undefined ? i : -1)).filter((i) => i >= 0)

    const BATCH = 10
    for (let start = 0; start < todo.length; start += BATCH) {
      const indexes = todo.slice(start, start + BATCH)
      let english: (English | null)[] = indexes.map(() => null)
      try {
        const res = await axios.post('/api/wol/english', {
          items: indexes.map((i) => results[i]),
        })
        english = res.data?.english || english
      } catch {
        // One failed batch leaves those cards with "not found" rather than
        // stalling the rest.
      }
      if (run !== englishRun.current) return
      indexes.forEach((idx, k) => { results[idx] = { ...results[idx], english: english[k] ?? null } })
      setter((prev) => (prev ? { ...prev, results: [...results] } : prev))
    }
    if (todo.length) persist(mode, { ...payload, results }, term, saved)
    explain(mode, term, results)
  }, [persist, explain])

  /** Reopen a saved search from the database. */
  const openSaved = async (item: SavedSearch) => {
    setActiveId(item.id)
    setFromSaved(true)
    setGloss(null)
    closeResults()
    const target = item.mode === 'verbs' ? 'verbs' : 'sentences'
    setTab(target)
    if (target === 'verbs') { setVerbLoading(true); setVerbError('') } else { setLoading(true); setError('') }
    try {
      const res = await axios.get(`/api/wol/searches/${item.id}`)
      englishRun.current++
      if (target === 'verbs') {
        setVerb(item.query); setVerbData(res.data); setSubjectFilter(null)
      } else {
        setQuery(item.query); setData(res.data)
      }
      // Searches saved before English lookups existed get it filled in once.
      fillEnglish(target, res.data, item.query, { sort: item.sort, pages: item.pages })
    } catch (e) {
      const msg = errorMessage(e, 'Could not open that saved search')
      if (target === 'verbs') setVerbError(msg); else setError(msg)
    } finally {
      if (target === 'verbs') setVerbLoading(false); else setLoading(false)
    }
  }

  const removeSaved = async (id: string) => {
    try {
      await axios.delete(`/api/wol/searches/${id}`)
      if (activeId === id) setActiveId(null)
      refreshSaved()
    } catch (e) {
      setSavedError(errorMessage(e, 'Could not delete that saved search'))
    }
  }

  /** A search someone already ran: reuse it (and file it in my list)
   *  instead of going to wol.jw.org again. */
  const reuseSaved = async (mode: 'sentences' | 'verbs', term: string): Promise<boolean> => {
    try {
      const res = await axios.get('/api/wol/searches/lookup', { params: { query: term, mode } })
      if (!res.data?.found) return false
      englishRun.current++
      if (mode === 'verbs') { setVerbData(res.data); setSubjectFilter(null) } else setData(res.data)
      setFromSaved(true)
      setActiveId(res.data.id || null)
      refreshSaved()
      fillEnglish(mode, res.data, term, { sort: res.data.sort, pages: res.data.pages })
      return true
    } catch {
      return false
    }
  }

  const runSearch = async () => {
    if (!query.trim()) return
    englishRun.current++
    setLoading(true); setError(''); setData(null)
    meaningRun.current++
    setMeaning((m) => ({ ...m, sentences: undefined }))
    closeResults()
    try {
      if (await reuseSaved('sentences', query.trim())) return
      const res = await axios.post('/api/wol/search', {
        query: query.trim(),
        sort,
        pages: Number(pages) || 2,
      })
      setData(res.data)
      setFromSaved(false)
      setActiveId(null)
      if (!res.data.results?.length) setError(`No results on wol.jw.org for "${query.trim()}".`)
      else {
        persist('sentences', res.data, query.trim())
        fillEnglish('sentences', res.data, query.trim())
      }
    } catch (e) {
      setError(errorMessage(e, 'Search failed. Please try again.'))
    } finally {
      setLoading(false)
    }
  }

  const runVerbSearch = async () => {
    if (!verb.trim()) return
    englishRun.current++
    setVerbLoading(true); setVerbError(''); setVerbData(null); setSubjectFilter(null)
    meaningRun.current++
    setMeaning((m) => ({ ...m, verbs: undefined }))
    try {
      if (await reuseSaved('verbs', verb.trim())) return
      const res = await axios.post('/api/wol/verb-examples', {
        verb: verb.trim(),
        pages: Number(pages) || 2,
      })
      setVerbData(res.data)
      setFromSaved(false)
      setActiveId(null)
      if (!res.data.results?.length) setVerbError(`No examples on wol.jw.org for "${verb.trim()}".`)
      else {
        persist('verbs', res.data, verb.trim())
        fillEnglish('verbs', res.data, verb.trim())
      }
    } catch (e) {
      setVerbError(errorMessage(e, 'Search failed. Please try again.'))
    } finally {
      setVerbLoading(false)
    }
  }

  const sentenceStats = useMemo(() => (data ? wolStats(data.results) : undefined), [data])
  const verbStats = useMemo(() => (verbData ? wolStats(verbData.results) : undefined), [verbData])
  const sentenceCards = useMemo(() => (data ? practiceCards(data.results, data.query || '') : []), [data])
  const verbCards = useMemo(() => (verbData ? practiceCards(verbData.results, verbData.query || '') : []), [verbData])

  // Sentence Search shows a few results in full and the rest as links, so a
  // common word does not run to pages; "see it below" and "show here" open more.
  const pick = useMemo(() => featured(data?.results || []), [data])
  const inFull = (i: number) => opened.all || pick.has(i) || opened.places.has(i)
  const asLinks = (data?.results || []).map((r, i) => ({ r, i })).filter(({ i }) => !inFull(i))

  // Each keeps its place in the full list, which is what the meaning's
  // examples and the cards' ids go by.
  const visibleVerbResults = (verbData?.results || []).map((r, n) => ({ r, n })).filter(({ r }) => {
    if (!subjectFilter) return true
    if (subjectFilter === 'unknown') return !r.subject
    return r.subject?.subject === subjectFilter
  })

  return (
    <Container size="xl" py="md">
      <Group justify="space-between" align="flex-start" wrap="wrap" gap="xs">
        <Title order={2} mb={4}>Watchtower Library Search</Title>
        <Group gap="xs" data-tour="wol-learner">
          <Button
            size="xs" variant={due > 0 ? 'light' : 'default'} onClick={reviewDue} disabled={due === 0}
            leftSection={<IconCards size={15} />}
          >
            {due > 0 ? `Review ${due} card${due === 1 ? '' : 's'} due` : 'No cards due'}
          </Button>
          <Button size="xs" variant="default" onClick={() => setBankOpen(true)} leftSection={<IconBookmark size={15} />}>
            My phrases
          </Button>
        </Group>
      </Group>
      <Text c="dimmed" size="sm" mb="lg">
        Search Chuukese publications on wol.jw.org for real sentences in context, newest first.
      </Text>

      <Group align="flex-start" gap="lg" wrap="nowrap" className={styles.layout}>
        <HistorySidebar
          saved={saved}
          activeId={activeId}
          loading={savedLoading}
          error={savedError}
          onSelect={openSaved}
          onDelete={removeSaved}
        />

        <Box style={{ flex: 1, minWidth: 0 }}>
      <Tabs value={tab} onChange={setTab}>
        <Tabs.List mb="md" data-tour="wol-tabs">
          <Tabs.Tab value="sentences" leftSection={<IconQuote size={16} />}>
            Sentence Search
          </Tabs.Tab>
          <Tabs.Tab value="verbs" leftSection={<IconUser size={16} />}>
            Verb Examples
          </Tabs.Tab>
        </Tabs.List>

        {/* ── Sentence search ───────────────────────────────────────────── */}
        <Tabs.Panel value="sentences">
          <Paper p="md" withBorder mb="md" data-tour="wol-search">
            <Group align="flex-end" gap="sm" wrap="wrap">
              <TextInput
                label="Word or phrase"
                description="Paste a word or phrase from a publication"
                placeholder="e.g. chapur"
                value={query}
                onChange={(e) => setQuery(e.currentTarget.value)}
                onKeyDown={(e) => e.key === 'Enter' && runSearch()}
                style={{ flex: 1, minWidth: 260 }}
              />
              <Select
                label="Order"
                data={[
                  { value: 'newest', label: 'Newest first' },
                  { value: 'oldest', label: 'Oldest first' },
                  { value: 'relevance', label: 'Relevance' },
                ]}
                value={sort}
                onChange={setSort}
                w={150}
                allowDeselect={false}
              />
              <Select
                label="Depth"
                description="Pages to scan"
                data={['1', '2', '3', '4']}
                value={pages}
                onChange={setPages}
                w={110}
                allowDeselect={false}
              />
              <Button
                onClick={runSearch}
                loading={loading}
                leftSection={<IconSearch size={16} />}
                disabled={!query.trim()}
              >
                Search
              </Button>
            </Group>
            <Legend />
          </Paper>

          {error && (
            <Alert icon={<IconAlertCircle size={16} />} color="red" mb="md">{error}</Alert>
          )}
          {loading && (
            <Group justify="center" py="xl">
              <Loader />
              <Text c="dimmed">Searching wol.jw.org…</Text>
            </Group>
          )}

          {data && data.results.length > 0 && (
            <>
              {fromSaved && (
                <Alert icon={<IconDatabase size={16} />} color="violet" variant="light" mb="sm" py={6}>
                  <Text size="xs">Reopened from your saved searches — no request to wol.jw.org.</Text>
                </Alert>
              )}
              <WordMeaning
                word={data.query || query}
                state={meaning.sentences}
                gloss={{ dictionary: data.dictionary || {}, similar: data.similar || {}, phrases: data.phrases || {}, onGloss: setGloss }}
                example={exampleFrom(data.results)}
                onShow={(n) => showResult('sentences', n)}
                onRetry={() => explain('sentences', data.query || query, data.results, true)}
                onAdded={() => explain('sentences', data.query || query, data.results, false, true)}
                stats={sentenceStats}
                practiceCount={sentenceCards.length}
                onPractice={() => setPractice({ title: `Practise ${data.query || query}`, cards: sentenceCards })}
              />
              <Text size="sm" c="dimmed" mb="sm">
                {data.totalFound} sentence{data.totalFound === 1 ? '' : 's'} found
                {data.pagesFetched > 0 && ` across ${data.pagesFetched} page${data.pagesFetched === 1 ? '' : 's'}`}
                {data.results.length < data.totalFound && ` — ${data.results.length} listed here`}
                {asLinks.length > 0 && `. Shown in full: ${data.results.length - asLinks.length}; the rest are links below.`}
              </Text>
              <Stack gap="sm">
                {data.results.map((r, i) => !inFull(i) ? null : (
                  <Card key={i} id={`wol-sentences-${i}`} withBorder padding="md" className={styles.result}>
                    {r.title && (
                      <Text fw={600} size="sm" mb={6} className={styles.title}>{r.title}</Text>
                    )}
                    <Sentence
                      segments={r.segments}
                      dictionary={data?.dictionary || {}}
                      similar={data?.similar || {}}
                      phrases={data?.phrases || {}}
                      onGloss={setGloss}
                    />
                    <EnglishBlock english={r.english} />
                    <Group justify="flex-end" mt={2}><AddToTalk chk={r.text} en={r.english?.text || ''} source="watchtower library" reference={[r.citation, r.title].filter(Boolean).join(' · ')} /></Group>
                    <ResultMeta result={r} />
                  </Card>
                ))}
              </Stack>

              {asLinks.length > 0 && (
                <Paper withBorder radius="md" p="md" mt="md">
                  <Group justify="space-between" mb="xs" wrap="wrap">
                    <Text fw={700} size="sm">{asLinks.length} more place{asLinks.length === 1 ? '' : 's'} it is used</Text>
                    <Button size="compact-xs" variant="subtle" onClick={() => setOpened((o) => ({ ...o, all: true }))}>
                      Show them all here
                    </Button>
                  </Group>
                  <ul className={styles.more}>
                    {asLinks.map(({ r, i }) => (
                      <li key={i}>
                        <Badge variant="light" color={r.verseIds?.length ? 'teal' : 'blue'} size="xs" w={78}>
                          {r.verseIds?.length ? 'scripture' : formatDate(r.reference)}
                        </Badge>
                        {r.link ? (
                          <Anchor href={r.link} target="_blank" rel="noopener noreferrer" size="sm">
                            {r.citation || r.title || 'Open on WOL'}
                          </Anchor>
                        ) : (
                          <Text size="sm">{r.citation || r.title || 'Untitled'}</Text>
                        )}
                        {r.citation && r.title && <Text size="xs" c="dimmed" lineClamp={1} className={styles.moreTitle}>{r.title}</Text>}
                        <button type="button" className={styles.contextToggle} onClick={() => showResult('sentences', i)}>
                          show here
                        </button>
                      </li>
                    ))}
                  </ul>
                </Paper>
              )}
            </>
          )}
        </Tabs.Panel>

        {/* ── Verb examples ─────────────────────────────────────────────── */}
        <Tabs.Panel value="verbs">
          <Paper p="md" withBorder mb="md">
            <Group align="flex-end" gap="sm" wrap="wrap">
              <TextInput
                label="Verb"
                description="Find real uses of a verb and who is doing it"
                placeholder="e.g. tongei"
                value={verb}
                onChange={(e) => setVerb(e.currentTarget.value)}
                onKeyDown={(e) => e.key === 'Enter' && runVerbSearch()}
                style={{ flex: 1, minWidth: 260 }}
              />
              <Button
                onClick={runVerbSearch}
                loading={verbLoading}
                leftSection={<IconSearch size={16} />}
                disabled={!verb.trim()}
              >
                Find examples
              </Button>
            </Group>
            <Text size="xs" c="dimmed" mt="sm">
              Chuukese marks the subject just before the verb, so the subject and often the
              tense can be read straight off each example. A possessive before the verb
              (<em>ach tongei</em> — “our love”) is labelled as such rather than as a subject.
            </Text>
            <Legend />
          </Paper>

          {verbError && (
            <Alert icon={<IconAlertCircle size={16} />} color="red" mb="md">{verbError}</Alert>
          )}
          {verbLoading && (
            <Group justify="center" py="xl">
              <Loader />
              <Text c="dimmed">Searching wol.jw.org…</Text>
            </Group>
          )}

          {verbData && verbData.results.length > 0 && (
            <>
              {fromSaved && (
                <Alert icon={<IconDatabase size={16} />} color="violet" variant="light" mb="sm" py={6}>
                  <Text size="xs">Reopened from your saved searches — no request to wol.jw.org.</Text>
                </Alert>
              )}
              <WordMeaning
                word={verbData.query || verb}
                state={meaning.verbs}
                gloss={{ dictionary: verbData.dictionary || {}, similar: verbData.similar || {}, phrases: verbData.phrases || {}, onGloss: setGloss }}
                example={exampleFrom(verbData.results)}
                onShow={(n) => showResult('verbs', n)}
                onRetry={() => explain('verbs', verbData.query || verb, verbData.results, true)}
                onAdded={() => explain('verbs', verbData.query || verb, verbData.results, false, true)}
                stats={verbStats}
                practiceCount={verbCards.length}
                onPractice={() => setPractice({ title: `Practise ${verbData.query || verb}`, cards: verbCards })}
              />
              {verbData.subjectCounts && verbData.subjectCounts.length > 0 && (
                <Paper p="sm" withBorder mb="md">
                  <Text size="xs" fw={600} c="dimmed" mb={8}>
                    SUBJECTS FOUND — click to filter
                  </Text>
                  <ScrollArea>
                    <Group gap={6} wrap="wrap">
                      <Badge
                        variant={subjectFilter === null ? 'filled' : 'light'}
                        color="gray"
                        style={{ cursor: 'pointer' }}
                        onClick={() => setSubjectFilter(null)}
                      >
                        all ({verbData.results.length})
                      </Badge>
                      {verbData.subjectCounts.map(({ subject, count }) => (
                        <Badge
                          key={subject}
                          variant={subjectFilter === subject ? 'filled' : 'light'}
                          color={subject === 'unknown' ? 'gray' : 'blue'}
                          style={{ cursor: 'pointer' }}
                          onClick={() => setSubjectFilter(subjectFilter === subject ? null : subject)}
                        >
                          {subject} ({count})
                        </Badge>
                      ))}
                    </Group>
                  </ScrollArea>
                </Paper>
              )}

              <Stack gap="sm">
                {visibleVerbResults.map(({ r, n }) => (
                  <Card key={n} id={`wol-verbs-${n}`} withBorder padding="md" className={styles.result}>
                    <Group gap="xs" mb={8} wrap="wrap">
                      {r.subject ? (
                        <>
                          <Badge color={SUBJECT_COLOR[r.subject.kind]} variant="filled" size="sm">
                            {r.subject.subject}
                          </Badge>
                          <Badge variant="outline" size="sm" color="gray">
                            {r.subject.marker}
                          </Badge>
                          {r.subject.tense && (
                            <Badge variant="light" size="sm" color="orange">
                              {r.subject.tense}
                            </Badge>
                          )}
                          {r.subject.standalone && (
                            <Text size="xs" c="dimmed">with “{r.subject.standalone}”</Text>
                          )}
                          <Text size="xs" c="dimmed">({r.subject.kind})</Text>
                        </>
                      ) : (
                        <Badge color="gray" variant="light" size="sm">subject not identified</Badge>
                      )}
                    </Group>
                    {r.title && (
                      <Text fw={600} size="sm" mb={6} className={styles.title}>{r.title}</Text>
                    )}
                    <Sentence
                      segments={r.segments}
                      dictionary={verbData?.dictionary || {}}
                      similar={verbData?.similar || {}}
                      phrases={verbData?.phrases || {}}
                      onGloss={setGloss}
                    />
                    <EnglishBlock english={r.english} />
                    <Group justify="flex-end" mt={2}><AddToTalk chk={r.text} en={r.english?.text || ''} source="watchtower library" reference={[r.citation, r.title].filter(Boolean).join(' · ')} /></Group>
                    <ResultMeta result={r} />
                  </Card>
                ))}
              </Stack>

              {visibleVerbResults.length === 0 && (
                <Alert color="gray" icon={<IconBooks size={16} />}>
                  No examples with that subject. Clear the filter to see all.
                </Alert>
              )}
            </>
          )}
        </Tabs.Panel>
      </Tabs>

        </Box>
      </Group>

      <Divider my="xl" />
      <Text size="xs" c="dimmed" ta="center">
        Results are fetched live from wol.jw.org and saved so you can reopen them here.
        The meaning above the results is worked out by Claude from those sentences and their
        published English; the dictionary side is our own Chuukese dictionary.
      </Text>

      {gloss && <GlossCard gloss={gloss} />}
      <Practice
        title={practice?.title || ''}
        cards={practice?.cards ?? null}
        onClose={() => { setPractice(null); refreshDue() }}
        onAnswered={refreshDue}
      />
      <PhraseBankDrawer opened={bankOpen} onClose={() => setBankOpen(false)} />
    </Container>
  )
}

export default WolSearch
