/**
 * ArticleAnalysis — fetch a Chuukese article from wol.jw.org, look every word
 * up in the dictionary, and show each sentence beside its English from the
 * parallel article.
 *
 * Reads like the Watchtower Library page: words are tinted by dictionary
 * status with a hover gloss, and clicking a word opens an action bar to edit
 * or add the entry, ask for a suggested entry, or see WOL examples. The
 * backend streams one paragraph at a time (NDJSON), each with the dictionary
 * maps covering its words; completed analyses are saved and listed in the
 * sidebar.
 */
import { Fragment, useState, useRef, useEffect, useCallback, useMemo } from 'react'
import type { ReactNode } from 'react'
import {
  Container, Title, Text, TextInput, Button, Stack, Card, Group, Badge, Divider, Loader, Alert, Paper,
  Anchor, Progress, Box, ScrollArea, ActionIcon, NavLink as MantineNavLink, Tooltip, HoverCard, UnstyledButton, Menu, Modal,
} from '@mantine/core'
import {
  IconWorld, IconLanguage, IconAlertCircle, IconSearch, IconBookmark, IconExternalLink,
  IconPencil, IconPlus, IconHistory, IconTrash, IconRefresh, IconSparkles, IconQuote, IconX, IconChevronDown, IconChevronRight, IconLink, IconCards, IconCheck,
} from '@tabler/icons-react'
import axios from 'axios'
import { useUser } from '../contexts/UserContext'
import { GlossedWords, GlossCard, GlossLegend } from '../components/GlossedText'
import type { Dictionary, SimilarMap, Gloss, DictEntry, SimilarWord } from '../components/GlossedText'
import type { PhraseMap } from '../components/glossUtils'
import { EntryEditor } from '../components/analysis/EntryEditor'
import type { EntryPrefill, EntrySaved } from '../components/analysis/EntryEditor'
import { SuggestModal } from '../components/analysis/SuggestModal'
import { AddMissingModal } from '../components/analysis/AddMissingModal'
import type { MissingWord } from '../components/analysis/AddMissingModal'
import { ReadingLine } from '../components/analysis/ReadingLine'
import { WolExamplesDrawer } from '../components/analysis/WolExamples'
import { MyComments, useStudyComments } from '../components/analysis/MyComments'
import styles from '../components/analysis/analysis.module.css'
import AddToTalk from '../components/AddToTalk'
import { suggestCounterpart } from './wolUrls'
import { layoutArticle } from './articleLayout'
import { glossParts, glossPerWord } from './readingLine'
import { buildLinks } from './alignLinks'
import type { WordLink } from './alignLinks'

// ── Types ─────────────────────────────────────────────────────────────────────

interface WordAnalysis {
  original: string
  key?: string
  english: string
  grammar: string
  grammar_modifier?: string | null
  definition?: string
  found: boolean
  entry_id?: string | null
  source?: DictEntry['source']
  variant_of?: string | null
  english_token_indices?: number[]
}

interface AnalyzedSentence {
  chuukese: string
  text_only: string
  words: WordAnalysis[]
  english_text?: string | null
  english_tokens?: string[] | null
  /** Indices into the paragraph's english_sentences this sentence translates. */
  english_indices?: number[]
  scriptures: string[]
  /** English that stays close to the Chuukese wording but reads as a sentence (written by Claude). */
  literal_sense?: string
  /** Which English words of the reading and of the published English each Chuukese word became. */
  links?: WordLink[]
}

interface StreamedParagraph {
  index: number
  is_heading: boolean
  /** intro = date/song/theme/lesson statements; question = study question;
   *  picture = picture caption. */
  kind?: 'heading' | 'intro' | 'question' | 'picture' | 'paragraph'
  raw_text: string
  sentences: AnalyzedSentence[]
  sentence_count: number
  /** Every English sentence of the paired paragraph, in order. */
  english_sentences?: string[]
  /** What the paragraph says, in a sentence or two (written by Claude). */
  summary?: string
  /** Present on analyses made since the rebuild; older saved ones lack them. */
  dictionary?: Dictionary
  similar?: SimilarMap
  phrases?: PhraseMap
}

interface ArticleMeta {
  title: string
  url: string
  source_label: string
  paragraph_count: number
  english_url?: string
  english_title?: string
  has_english: boolean
  /** Set when the English address given was not used. */
  english_note?: string | null
}

interface SavedAnalysis {
  _id: string
  chuukese_title: string
  english_title?: string
  url: string
  english_url?: string
  paragraph_count: number
  sentence_count: number
  created_at?: string
  has_english: boolean
}

/** The word the user clicked, with the sentence it sits in. */
interface Selection {
  word: string
  key: string
  sentence: AnalyzedSentence
}

// ── Helpers ───────────────────────────────────────────────────────────────────

function cleanScripture(ref: string): string {
  return ref.replace(/^\s*--\s*/, '').replace(/^\s*\(|\)\s*$/g, '').trim()
}

/** The sentence as printed, cut into plain text and its scripture citations
 *  in order, so a citation stays where it stands: "… kilisou. (2 Tim. 3:2)".
 *  Null when a citation can't be found in the text. */
function sentenceSegments(s: AnalyzedSentence): { text: string; scripture: boolean }[] | null {
  const full = s.chuukese || ''
  if (!full || !s.scriptures?.length) return null
  const out: { text: string; scripture: boolean }[] = []
  let pos = 0
  for (const ref of s.scriptures) {
    const at = ref ? full.indexOf(ref, pos) : -1
    if (at < 0) return null
    if (at > pos) out.push({ text: full.slice(pos, at), scripture: false })
    out.push({ text: ref, scripture: true })
    pos = at + ref.length
  }
  if (pos < full.length) out.push({ text: full.slice(pos), scripture: false })
  return out
}

interface VerseRow { ref: string; chuukese: string; english: string; source?: string }
interface VerseEntry { verses: VerseRow[]; error?: string | null }

/** Verses already looked up this session, by citation. */
const verseCache = new Map<string, Promise<VerseEntry>>()

function loadVerses(cite: string): Promise<VerseEntry> {
  let hit = verseCache.get(cite)
  if (!hit) {
    hit = axios.post('/api/talks/scriptures', { refs: [cite] })
      .then((r) => (r.data?.[cite] as VerseEntry) || { verses: [], error: 'Not found' })
      .catch((e) => { verseCache.delete(cite); throw e })
    verseCache.set(cite, hit)
  }
  return hit
}

/** A citation that shows its verses on hover, in Chuukese and English, from
 *  the stored Bibles (New World Translation; Liebenzell Paipel for Chuukese
 *  Genesis to Malachi). */
function ScriptureHover({ cite, children }: { cite: string; children: ReactNode }) {
  const [entry, setEntry] = useState<VerseEntry | null>(null)
  const [failed, setFailed] = useState(false)
  const open = () => {
    if (entry) return
    setFailed(false)
    loadVerses(cleanScripture(cite)).then(setEntry).catch(() => setFailed(true))
  }
  const rows = (entry?.verses || []).filter((v) => v.chuukese || v.english)
  return (
    <HoverCard width={420} shadow="md" withArrow openDelay={150} closeDelay={100} onOpen={open}>
      <HoverCard.Target>
        <span style={{ cursor: 'help' }}>{children}</span>
      </HoverCard.Target>
      <HoverCard.Dropdown style={{ maxHeight: 360, overflowY: 'auto' }}>
        {failed ? (
          <Text size="sm" c="red">Could not load this scripture.</Text>
        ) : !entry ? (
          <Group gap="xs"><Loader size="xs" /><Text size="sm" c="dimmed">Loading…</Text></Group>
        ) : rows.length === 0 ? (
          <Text size="sm" c="dimmed">{entry.error || 'Not in the stored Bibles.'}</Text>
        ) : (
          <Stack gap="xs">
            {rows.map((v) => (
              <Box key={v.ref}>
                <Group gap={6} mb={2}>
                  <Text size="xs" fw={700} c="violet.8">{v.ref}</Text>
                  <Text size="xs" c="dimmed">{v.source === 'liebenzell' ? 'Liebenzell Paipel / NWT' : 'New World Translation'}</Text>
                </Group>
                {v.chuukese && <Text size="sm">{v.chuukese}</Text>}
                {v.english && <Text size="sm" c="dimmed" fs="italic">{v.english}</Text>}
              </Box>
            ))}
          </Stack>
        )}
      </HoverCard.Dropdown>
    </HoverCard>
  )
}

function errorMessage(e: unknown, fallback: string): string {
  if (axios.isAxiosError(e)) return e.response?.data?.error || fallback
  return fallback
}

/** Dictionary maps for a paragraph. Analyses saved before the rebuild carry
 *  no maps, so one is rebuilt from the per-word results. */
function paragraphMaps(p: StreamedParagraph): { dictionary: Dictionary; similar: SimilarMap; phrases: PhraseMap } {
  if (p.dictionary) return { dictionary: p.dictionary, similar: p.similar || {}, phrases: p.phrases || {} }
  const dictionary: Dictionary = {}
  p.sentences.forEach((s) => s.words.forEach((w) => {
    if (!w.found) return
    const key = (w.key || w.original).toLowerCase()
    if (dictionary[key]) return
    dictionary[key] = {
      english: w.english || '',
      grammar: w.grammar || '',
      grammar_modifier: w.grammar_modifier || null,
      definition: w.definition || '',
      status: w.english ? 'translated' : 'untranslated',
      entry_id: w.entry_id || null,
      source: w.source,
      variant_of: w.variant_of || undefined,
    }
  }))
  return { dictionary, similar: {}, phrases: {} }
}

/** Paragraph number as printed in the article (leading digits of the text),
 *  or the running count of body paragraphs when the text has none. */
/** The published English of a paragraph, as one text. */
function paragraphEnglish(p: StreamedParagraph): string {
  const parts = p.english_sentences?.length ? p.english_sentences : p.sentences.map((sn) => sn.english_text || '')
  return parts.join(' ').replace(/\s+/g, ' ').trim()
}

/** How many paragraphs one summary request carries. */
const SUMMARY_BATCH = 10
const NONE_OPEN: ReadonlySet<number> = new Set()

// ── Sentence ──────────────────────────────────────────────────────────────────

function SentenceRow({
  sentence, label, maps, onGloss, onSelect, selectedKey, articleRef = '',
}: {
  sentence: AnalyzedSentence
  /** Article title or URL, kept with lines sent to a talk. */
  articleRef?: string
  /** "paragraph.sentence", e.g. "3.2" for the second sentence of paragraph 3. */
  label: string
  maps: { dictionary: Dictionary; similar: SimilarMap; phrases: PhraseMap }
  onGloss: (g: Gloss | null) => void
  onSelect: (sel: Selection, at?: { x: number; y: number }) => void
  selectedKey: string | null
}) {
  const [hoverKey, setHoverKey] = useState<string | null>(null)
  const parts = glossParts(sentence.words, maps.dictionary, maps.phrases, sentence.english_text || '')
  const words = sentence.words.filter((w) => !/^\d+$/.test(w.original))
  const known = words.filter((w) => maps.dictionary[(w.key || w.original).toLowerCase()]).length
  const pct = words.length ? Math.round((known / words.length) * 100) : 0

  // What the hovered (or selected) Chuukese word became in each line below.
  // Claude's links name the English words even where the dictionary has no
  // word for word ("also" for pwal); the dictionary's own match is the fallback
  // for the published English.
  const activeKey = hoverKey || selectedKey
  const activeWords = new Set<number>()
  const highlight = new Set<number>() // published English
  const litHit = new Set<number>() // reads-as sentence
  if (activeKey) {
    sentence.words.forEach((w, i) => {
      if ((w.key || w.original).toLowerCase() !== activeKey) return
      activeWords.add(i)
      ;(w.english_token_indices || []).forEach((t) => highlight.add(t))
    })
    ;(sentence.links || []).filter((l) => activeWords.has(l.w)).forEach((l) => {
      l.lit.forEach((t) => litHit.add(t))
      l.wol.forEach((t) => highlight.add(t))
    })
  }
  const litTokens = (sentence.literal_sense || '').split(/\s+/).filter(Boolean)

  return (
    <Card withBorder padding="md" className={styles.result} data-reading>
      <Group gap="xs" mb={6} wrap="wrap">
        <Badge size="sm" variant="outline" color="violet" fw={700}>{label}</Badge>
        <Badge size="xs" variant="light" color={pct >= 80 ? 'green' : pct >= 50 ? 'yellow' : 'red'}>
          {known}/{words.length} in dictionary
        </Badge>
        {sentence.scriptures.map((ref, ri) => (
          <Group key={ri} gap={4} wrap="nowrap">
            <IconBookmark size={12} color="#7950f2" />
            <ScriptureHover cite={ref}><Text size="xs" fw={600} c="violet.7" span>{cleanScripture(ref)}</Text></ScriptureHover>
          </Group>
        ))}
        <Box ml="auto"><AddToTalk chk={sentence.text_only} en={sentence.english_text || ''} source="article" reference={articleRef} /></Box>
      </Group>
      <Text className={styles.sentence}>
        {(sentenceSegments(sentence) || [{ text: sentence.text_only, scripture: false }]).map((seg, gi) => (
          seg.scripture ? (
            <ScriptureHover key={gi} cite={seg.text}><Text span fw={600} c="violet.7">{seg.text}</Text></ScriptureHover>
          ) : (
            <GlossedWords
              key={gi}
              text={seg.text}
              dictionary={maps.dictionary}
              similar={maps.similar}
              phrases={maps.phrases}
              onGloss={(g) => { onGloss(g); setHoverKey(g ? g.word.toLowerCase() : null) }}
              onWordClick={(w, at) => onSelect({ word: w, key: w.toLowerCase(), sentence }, at)}
            />
          )
        ))}
      </Text>
      <ReadingLine label="Word by word" tone="gloss">
        {parts.map((p, i) => {
          const on = [...activeWords].some((w) => w >= p.start && w < p.end)
          return <span key={i}><span className={`${styles.glossPart} ${on ? styles.englishHit : ''}`}>{p.text}</span>{' '}</span>
        })}
      </ReadingLine>
      <ReadingLine label="Reads as" tone="literal">
        {litTokens.length > 0 ? litTokens.map((tok, ti) => (
          <span key={ti}><span className={litHit.has(ti) ? styles.englishHit : undefined}>{tok}</span>{' '}</span>
        )) : <Text span size="xs" c="dimmed" fs="italic">written after the analysis finishes</Text>}
      </ReadingLine>
      <Text size="10px" fw={700} c="dimmed" tt="uppercase" mt="md" style={{ letterSpacing: 0.6 }}>Watchtower Library English</Text>
      <Box className={styles.english}>
        {sentence.english_tokens && sentence.english_tokens.length > 0 ? (
          <Text className={styles.englishText}>
            {sentence.english_tokens.map((tok, ti) => (
              <span key={ti}>
                <span className={highlight.has(ti) ? styles.englishHit : undefined}>{tok}</span>{' '}
              </span>
            ))}
          </Text>
        ) : sentence.english_text ? (
          <Text className={styles.englishText}>{sentence.english_text}</Text>
        ) : (
          <Text size="xs" c="dimmed" fs="italic">No matching sentence in the English article.</Text>
        )}
      </Box>
    </Card>
  )
}

// ── Sidebar ───────────────────────────────────────────────────────────────────

function HistorySidebar({
  saved, activeId, onSelect, onDelete, isAdmin, loading, error,
}: {
  saved: SavedAnalysis[]
  activeId: string | null
  onSelect: (a: SavedAnalysis) => void
  onDelete: (id: string) => void
  isAdmin: boolean
  loading: boolean
  error: string
}) {
  return (
    <Box style={{ width: 250, flexShrink: 0 }} data-tour="history">
      <Paper withBorder radius="md" p="sm" style={{ position: 'sticky', top: 16 }}>
        <Group gap={6} mb="sm">
          <IconHistory size={16} color="#7c55de" />
          <Text size="sm" fw={700} c="violet.8">Saved Articles</Text>
          {loading && <Loader size="xs" style={{ marginLeft: 'auto' }} />}
        </Group>
        <Divider mb="sm" />
        {error && <Text size="xs" c="red" mb="xs">{error}</Text>}
        <ScrollArea h={520} type="auto">
          {saved.length === 0 && !loading && (
            <Text size="xs" c="dimmed" ta="center" py="md">Articles you analyze are saved here.</Text>
          )}
          {saved.map((a) => (
            <Box key={a._id} mb={4} style={{ position: 'relative' }}>
              <MantineNavLink
                label={
                  <Stack gap={2}>
                    <Text size="xs" fw={700} lineClamp={2} c={activeId === a._id ? 'violet.9' : undefined}>
                      {a.chuukese_title || 'Untitled'}
                    </Text>
                    {a.english_title && <Text size="xs" c="dimmed" lineClamp={1}>{a.english_title}</Text>}
                    <Group gap={4} mt={2}>
                      <Badge size="xs" variant="light" color="violet">{a.paragraph_count}¶</Badge>
                      <Badge size="xs" variant="light" color="teal">{a.sentence_count}s</Badge>
                      {a.has_english && <Badge size="xs" variant="dot" color="green">EN</Badge>}
                    </Group>
                  </Stack>
                }
                active={activeId === a._id}
                onClick={() => onSelect(a)}
                style={{ borderRadius: 6, paddingRight: isAdmin ? 30 : undefined }}
              />
              {isAdmin && (
                <ActionIcon
                  size="xs" color="red" variant="subtle"
                  style={{ position: 'absolute', top: 8, right: 4 }}
                  onClick={(e) => { e.stopPropagation(); onDelete(a._id) }}
                  aria-label={`Delete ${a.chuukese_title}`}
                >
                  <IconTrash size={12} />
                </ActionIcon>
              )}
            </Box>
          ))}
        </ScrollArea>
      </Paper>
    </Box>
  )
}

// ── Page ──────────────────────────────────────────────────────────────────────

function Suggestion({ address, onUse }: { address: string; onUse: () => void }) {
  return (
    <Group gap="xs" wrap="wrap" mt={-6}>
      <Text size="xs" c="dimmed" style={{ wordBreak: 'break-all' }}>Suggested: {address}</Text>
      <Button size="compact-xs" variant="light" onClick={onUse}>Use</Button>
    </Group>
  )
}

export default function ArticleAnalysis() {
  const { role } = useUser()
  const isAdmin = role === 'admin'
  /** Admins and translators may say a spelling is the word of an existing entry. */
  const canMatch = role === 'admin' || role === 'translator'

  const [url, setUrl] = useState('')
  const [englishUrl, setEnglishUrl] = useState('')
  // True only while the English box holds something the user typed; an address
  // filled in for the last article must not follow on to the next one.
  const englishTyped = useRef(false)

  const [meta, setMeta] = useState<ArticleMeta | null>(null)
  const [paragraphs, setParagraphs] = useState<StreamedParagraph[]>([])
  const [loading, setLoading] = useState(false)
  const [done, setDone] = useState(false)
  const [error, setError] = useState('')
  const [progress, setProgress] = useState(0)
  const abortRef = useRef<AbortController | null>(null)

  const [saved, setSaved] = useState<SavedAnalysis[]>([])
  const [activeId, setActiveId] = useState<string | null>(null)
  const [sidebarLoading, setSidebarLoading] = useState(false)
  const [sidebarError, setSidebarError] = useState('')

  const [gloss, setGloss] = useState<Gloss | null>(null)
  const [selection, setSelection] = useState<Selection | null>(null)
  const [editor, setEditor] = useState<{ word: string; entry?: DictEntry | null; prefill?: EntryPrefill | null; example: string } | null>(null)
  const [suggest, setSuggest] = useState<Selection | null>(null)
  const [examplesWord, setExamplesWord] = useState<string | null>(null)

  const maps = useMemo(() => paragraphs.map(paragraphMaps), [paragraphs])
  // My own comments under the questions; the analysis is shared, these are not.
  const myComments = useStudyComments(meta?.url)

  // Page-wide maps, for the selected word's entry.
  const pageDictionary = useMemo(() => Object.assign({}, ...maps.map((m) => m.dictionary)) as Dictionary, [maps])

  const totals = useMemo(() => {
    let words = 0
    let known = 0
    paragraphs.forEach((p, pi) => p.sentences.forEach((s) => s.words.forEach((w) => {
      if (/^\d+$/.test(w.original)) return
      words += 1
      if (maps[pi]?.dictionary[(w.key || w.original).toLowerCase()]) known += 1
    })))
    return { words, known, pct: words ? Math.round((known / words) * 100) : 0 }
  }, [paragraphs, maps])
  const progressPct = meta ? Math.round((progress / meta.paragraph_count) * 100) : 0

  // Words the dictionary does not hold, each with the English it was matched
  // to in the article (the published English first, else the "reads as" line).
  const missing = useMemo(() => {
    const found = new Map<string, MissingWord>()
    const clean = (tokens: string[], at: number[]) => at
      .map((t) => (tokens[t] || '').replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, ''))
      // A capital that only opens the sentence is not part of the word.
      .map((tok, i) => (at[i] === 0 ? tok.toLowerCase() : tok))
      .filter(Boolean).join(' ')
    paragraphs.forEach((p, pi) => p.sentences.forEach((s) => {
      const lit = (s.literal_sense || '').split(/\s+/).filter(Boolean)
      s.words.forEach((w, wi) => {
        const key = (w.key || w.original).toLowerCase()
        if (/\d/.test(key) || maps[pi]?.dictionary[key]) return
        const link = (s.links || []).find((l) => l.w === wi)
        const english = link ? clean(s.english_tokens || [], link.wol) || clean(lit, link.lit) : ''
        const held = found.get(key)
        if (!held) found.set(key, { word: w.original, key, english, example: s.text_only, count: 1 })
        else { held.count += 1; if (!held.english && english) { held.english = english; held.example = s.text_only } }
      })
    }))
    // Matched words first, then by how often the article uses them.
    return [...found.values()].sort((a, b) => Number(!!b.english) - Number(!!a.english) || b.count - a.count || a.key.localeCompare(b.key))
  }, [paragraphs, maps])
  const [addMissing, setAddMissing] = useState(false)
  const [addedNote, setAddedNote] = useState('')
  const [matchTo, setMatchTo] = useState<{ word: string; key: string; to: SimilarWord } | null>(null)
  const [matchBusy, setMatchBusy] = useState(false)
  const [matchError, setMatchError] = useState('')
  // Adding the selected word to the person's own My Words list.
  const [myWord, setMyWord] = useState<{ key: string; busy?: boolean; note?: string; failed?: boolean } | null>(null)
  // The small menu that opens at a word when it is pressed, so adding it to
  // My Words does not mean going back to the top of the page.
  const [wordMenu, setWordMenu] = useState<{ sel: Selection; x: number; y: number } | null>(null)
  useEffect(() => {
    if (!wordMenu) return
    const close = () => setWordMenu(null)
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') close() }
    document.addEventListener('click', close)
    document.addEventListener('keydown', onKey)
    window.addEventListener('scroll', close, true)
    return () => {
      document.removeEventListener('click', close)
      document.removeEventListener('keydown', onKey)
      window.removeEventListener('scroll', close, true)
    }
  }, [wordMenu])
  const addToMyWords = async (sel: Selection, entry?: DictEntry) => {
    setMyWord({ key: sel.key, busy: true })
    try {
      // The dictionary's English when the word has it; otherwise the server
      // finds the English (dictionary first, then a translation).
      const res = await axios.post('/api/my-words', entry?.english
        ? { chuukese: sel.word, english: entry.english.slice(0, 300), from_dictionary: true }
        : { text: sel.word, language: 'chk' })
      setMyWord({ key: sel.key, note: res.data?.already ? 'Already in My Words' : 'Added to My Words' })
    } catch (e) {
      setMyWord({ key: sel.key, failed: true, note: errorMessage(e, 'Could not add the word') })
    }
  }

  // ── Literal sentences ───────────────────────────────────────────────────
  // Once an analysis is complete, each sentence gets a readable literal
  // English sentence, one request per paragraph, and the analysis is saved
  // again with them so this happens once per article. Each paragraph is also
  // stored as soon as it is written, so leaving part way keeps what was done.
  const paragraphsRef = useRef(paragraphs)
  paragraphsRef.current = paragraphs
  const literalTried = useRef('')
  const [literalStatus, setLiteralStatus] = useState<{ at: number; of: number } | null>(null)
  const [literalError, setLiteralError] = useState('')
  const saveRef = useRef<(m: ArticleMeta, p: StreamedParagraph[], n: number) => Promise<void>>(async () => undefined)
  // Whole-analysis saves and per-paragraph saves run one at a time, in order.
  const saveChain = useRef<Promise<void>>(Promise.resolve())
  const metaUrl = meta?.url || ''
  useEffect(() => {
    if (!done || loading || !meta || !metaUrl || literalTried.current === metaUrl) return
    const todo = paragraphsRef.current
      .map((p, pi) => ({ p, pi }))
      .filter(({ p }) => !p.is_heading && p.sentences.some((sn) => !sn.literal_sense || !sn.links))
    if (!todo.length) return
    literalTried.current = metaUrl
    let cancelled = false
    const results = new Map<number, { sentences: string[]; links: { word: number; literal: string; wol: string }[][] }>()
    const merge = (paras: StreamedParagraph[]) => paras.map((p) => {
      const got = results.get(p.index)
      if (!got || got.sentences.length !== p.sentences.length) return p
      return {
        ...p,
        sentences: p.sentences.map((sn, si) => ({
          ...sn,
          literal_sense: got.sentences[si],
          links: buildLinks(got.links[si] || [], got.sentences[si] || '', sn.english_text || '', sn.words.length),
        })),
      }
    })
    ;(async () => {
      setLiteralError('')
      for (let i = 0; i < todo.length; i++) {
        if (cancelled) return
        setLiteralStatus({ at: i + 1, of: todo.length })
        const { p } = todo[i]
        try {
          const res = await axios.post('/api/article-analysis/literal', {
            sentences: p.sentences.map((sn) => ({
              chuukese: sn.chuukese,
              // The word-by-word line as the learner sees it, one gloss per word.
              glosses: glossPerWord(sn.words, paragraphMaps(p).dictionary, paragraphMaps(p).phrases, sn.english_text || '')
                .map((g, wi) => [sn.words[wi].original, g]),
              transliteration: glossParts(sn.words, paragraphMaps(p).dictionary, paragraphMaps(p).phrases, sn.english_text || '')
                .map((part) => part.text).join(' '),
              english: sn.english_text || '',
            })),
          })
          if (cancelled) return
          results.set(p.index, { sentences: res.data?.sentences || [], links: res.data?.links || [] })
          setParagraphs(merge)
          const got = results.get(p.index)
          if (got && got.sentences.length === p.sentences.length) {
            const body = {
              url: metaUrl,
              paragraph_index: todo[i].pi,
              sentences: p.sentences.map((sn, si) => ({
                chuukese: sn.chuukese,
                literal_sense: got.sentences[si],
                links: buildLinks(got.links[si] || [], got.sentences[si] || '', sn.english_text || '', sn.words.length),
              })),
            }
            // Not stored (an analysis not saved yet, say)? The save at the end covers it.
            saveChain.current = saveChain.current.then(() => axios.post('/api/article-analyses/literal', body).then(() => undefined, () => undefined))
          }
        } catch (e) {
          if (!cancelled) setLiteralError(errorMessage(e, 'Could not write the literal sentences'))
          break
        }
      }
      if (cancelled) return
      setLiteralStatus(null)
      if (results.size) {
        const merged = merge(paragraphsRef.current)
        await saveRef.current(meta, merged, merged.reduce((n, p) => n + (p.sentence_count || 0), 0))
      }
    })()
    return () => { cancelled = true; setLiteralStatus(null) }
  }, [done, loading, metaUrl]) // eslint-disable-line react-hooks/exhaustive-deps

  // ── Layout, folding and summaries ──────────────────────────────────────
  // A question and its paragraphs fold away together, folded to begin with:
  // what stays on screen is the question and a summary of each paragraph.
  const blocks = useMemo(() => layoutArticle(paragraphs), [paragraphs])
  const blocksRef = useRef(blocks)
  blocksRef.current = blocks
  const groupHeads = useMemo(() => blocks.flatMap((b, pi) => (b && b.group === pi ? [pi] : [])), [blocks])
  const groupMembers = useMemo(() => {
    const members = new Map<number, number[]>()
    blocks.forEach((b, pi) => {
      if (!b || b.group === null) return
      members.set(b.group, [...(members.get(b.group) || []), pi])
    })
    return members
  }, [blocks])
  // Which groups are open belongs to one article; another article starts folded.
  const [openState, setOpenState] = useState<{ url: string; open: ReadonlySet<number> }>({ url: '', open: NONE_OPEN })
  const openSet = openState.url === metaUrl ? openState.open : NONE_OPEN
  const allOpen = groupHeads.length > 0 && groupHeads.every((g) => openSet.has(g))
  const toggleGroup = (g: number) => setOpenState((prev) => {
    const next = new Set(prev.url === metaUrl ? prev.open : [])
    if (next.has(g)) next.delete(g)
    else next.add(g)
    return { url: metaUrl, open: next }
  })
  const toggleAll = () => setOpenState({ url: metaUrl, open: allOpen ? NONE_OPEN : new Set(groupHeads) })

  // Once an analysis is complete, each paragraph gets a summary of a sentence
  // or two, several paragraphs to a request, and the analysis is saved again
  // with them so an article is summarized once.
  const summaryTried = useRef('')
  const [summarizing, setSummarizing] = useState(false)
  const [summaryError, setSummaryError] = useState('')
  useEffect(() => {
    if (!done || loading || !meta || !metaUrl || summaryTried.current === metaUrl) return
    const todo = paragraphsRef.current.filter((p, pi) => blocksRef.current[pi]?.kind === 'paragraph' && !p.summary && p.sentences.length > 0)
    if (!todo.length) return
    summaryTried.current = metaUrl
    let cancelled = false
    const results = new Map<number, string>()
    const merge = (paras: StreamedParagraph[]) => paras.map((p) => (results.has(p.index) ? { ...p, summary: results.get(p.index) } : p))
    ;(async () => {
      setSummaryError('')
      setSummarizing(true)
      for (let i = 0; i < todo.length; i += SUMMARY_BATCH) {
        if (cancelled) return
        try {
          const res = await axios.post('/api/article-analysis/summaries', {
            paragraphs: todo.slice(i, i + SUMMARY_BATCH).map((p) => ({ index: p.index, chuukese: p.raw_text, english: paragraphEnglish(p) })),
          })
          if (cancelled) return
          for (const item of (res.data?.summaries || []) as { index: number; summary: string }[]) {
            if (typeof item?.summary === 'string' && item.summary.trim()) results.set(item.index, item.summary.trim())
          }
          setParagraphs(merge)
        } catch (e) {
          if (!cancelled) setSummaryError(errorMessage(e, 'Could not write the summaries'))
          break
        }
      }
      if (cancelled) return
      setSummarizing(false)
      if (results.size) {
        const merged = merge(paragraphsRef.current)
        await saveRef.current(meta, merged, merged.reduce((n, p) => n + (p.sentence_count || 0), 0))
      }
    })()
    return () => { cancelled = true; setSummarizing(false) }
  }, [done, loading, metaUrl]) // eslint-disable-line react-hooks/exhaustive-deps

  // ── Saved analyses ──────────────────────────────────────────────────────
  const loadSaved = useCallback(async () => {
    setSidebarLoading(true)
    setSidebarError('')
    try {
      const res = await axios.get('/api/article-analyses')
      setSaved(Array.isArray(res.data) ? res.data : [])
    } catch (e) {
      setSidebarError(errorMessage(e, 'Could not load saved articles'))
    } finally {
      setSidebarLoading(false)
    }
  }, [])

  useEffect(() => { loadSaved() }, [loadSaved])

  const saveAnalysis = useCallback(async (metaArg: ArticleMeta, parasArg: StreamedParagraph[], sentenceCount: number) => {
    try {
      const res = await axios.post('/api/article-analyses', {
        url: metaArg.url,
        chuukese_title: metaArg.title,
        english_title: metaArg.english_title || '',
        english_url: metaArg.english_url || '',
        source_label: metaArg.source_label || '',
        has_english: metaArg.has_english,
        paragraph_count: metaArg.paragraph_count,
        sentence_count: sentenceCount,
        paragraphs: parasArg,
      })
      if (res.data?.id) setActiveId(res.data.id)
      await loadSaved()
    } catch (e) {
      setError(errorMessage(e, 'Could not save the analysis'))
    }
  }, [loadSaved])
  // The first save, the literal sentences and the summaries each save the
  // whole analysis; one at a time, so two saves never interleave their rows.
  saveRef.current = (m, p, n) => (saveChain.current = saveChain.current.then(() => saveAnalysis(m, p, n)))

  /** Show a stored analysis document (from the sidebar or a lookup). */
  const applySavedDoc = (doc: any) => {
    literalTried.current = ''
    summaryTried.current = ''
    setMeta({
      title: doc.chuukese_title,
      url: doc.url,
      source_label: doc.source_label || '',
      paragraph_count: doc.paragraph_count,
      english_url: doc.english_url,
      english_title: doc.english_title,
      has_english: doc.has_english,
    })
    setParagraphs(doc.paragraphs || [])
    setUrl(doc.url)
    englishTyped.current = false
    setEnglishUrl(doc.english_url || '')
    setDone(true)
  }

  const loadAnalysis = async (a: SavedAnalysis) => {
    setActiveId(a._id)
    setError('')
    setLoading(true)
    setSelection(null)
    setGloss(null)
    try {
      const res = await axios.get(`/api/article-analyses/${a._id}`)
      applySavedDoc(res.data)
    } catch (e) {
      setError(errorMessage(e, 'Could not open that saved analysis'))
    } finally {
      setLoading(false)
    }
  }

  const deleteAnalysis = async (id: string) => {
    try {
      await axios.delete(`/api/article-analyses/${id}`)
      if (activeId === id) { setMeta(null); setParagraphs([]); setDone(false); setActiveId(null) }
      await loadSaved()
    } catch (e) {
      setSidebarError(errorMessage(e, 'Could not delete that analysis'))
    }
  }

  // ── Dictionary changes ──────────────────────────────────────────────────
  /** After an add or edit, update every paragraph that holds the word so the
   *  tints change at once, then re-save so the change survives a reopen. */
  const applySaved = (saved: EntrySaved | EntrySaved[]) => {
    const next = ([] as EntrySaved[]).concat(saved).reduce(applyOne, paragraphs)
    setParagraphs(next)
    if (meta) {
      const count = next.reduce((n, p) => n + (p.sentence_count ?? p.sentences.length), 0)
      saveRef.current(meta, next, count)
    }
  }

  const applyOne = (paras: StreamedParagraph[], saved: EntrySaved): StreamedParagraph[] => {
    const key = saved.word.toLowerCase()
    const update = (entry: DictEntry | undefined, textKey: string): DictEntry => ({
      ...(entry || { grammar_modifier: null, status: 'translated' as const }),
      english: saved.english,
      grammar: saved.grammar,
      definition: saved.definition,
      status: saved.english ? 'translated' : 'untranslated',
      entry_id: saved.entry_id ?? entry?.entry_id ?? null,
      source: 'dictionary',
      // Adding the text's own spelling makes it a headword in its own right.
      ...(saved.mode === 'add' && textKey === key ? { variant_of: undefined, variants: undefined } : {}),
    })
    return paras.map((p) => {
      const m = paragraphMaps(p)
      const dictionary = { ...m.dictionary }
      let touched = false
      // The spelling in the text, and any text spelling matched to this headword.
      Object.keys(dictionary).forEach((k) => {
        if (k === key || dictionary[k].variant_of?.toLowerCase() === key) {
          dictionary[k] = update(dictionary[k], k)
          touched = true
        }
      })
      p.sentences.forEach((s) => s.words.forEach((w) => {
        const k = (w.key || w.original).toLowerCase()
        if (k === key && !dictionary[k]) { dictionary[k] = update(undefined, k); touched = true }
      }))
      if (!touched) return p
      const similar = { ...m.similar }
      delete similar[key]
      const sentences = p.sentences.map((s) => ({
        ...s,
        words: s.words.map((w) => {
          const k = (w.key || w.original).toLowerCase()
          const e = dictionary[k]
          if (!e || !(k === key || e.variant_of?.toLowerCase() === key)) return w
          return { ...w, found: true, english: e.english, grammar: e.grammar, definition: e.definition, entry_id: e.entry_id, source: e.source, variant_of: e.variant_of || null }
        }),
      }))
      return { ...p, dictionary, similar, phrases: m.phrases, sentences }
    })
  }

  /** A spelling of the article is confirmed as the word of an existing entry:
   *  it reads as that entry here at once, and everywhere from now on. */
  const confirmMatch = async () => {
    if (!matchTo) return
    setMatchBusy(true)
    setMatchError('')
    try {
      const res = await axios.post('/api/dictionary/match-spelling', { word: matchTo.word, headword: matchTo.to.word })
      const entry = res.data.entry as DictEntry
      const key = matchTo.key
      const next = paragraphs.map((p) => {
        if (!p.sentences.some((s) => s.words.some((w) => (w.key || w.original).toLowerCase() === key))) return p
        const m = paragraphMaps(p)
        const similar = { ...m.similar }
        delete similar[key]
        const sentences = p.sentences.map((s) => ({
          ...s,
          words: s.words.map((w) => ((w.key || w.original).toLowerCase() !== key ? w : {
            ...w, found: true, english: entry.english, grammar: entry.grammar, definition: entry.definition, entry_id: entry.entry_id, source: entry.source, variant_of: entry.variant_of || null,
          })),
        }))
        return { ...p, dictionary: { ...m.dictionary, [key]: entry }, similar, phrases: m.phrases, sentences }
      })
      setParagraphs(next)
      if (meta) saveRef.current(meta, next, next.reduce((n, p) => n + (p.sentence_count ?? p.sentences.length), 0))
      setMatchTo(null)
    } catch (e) {
      setMatchError(errorMessage(e, 'Could not save the match'))
    } finally {
      setMatchBusy(false)
    }
  }

  /** The words confirmed in the Add missing words window are now entries. */
  const missingAdded = (dictionary: Dictionary, added: string[], existing: string[]) => {
    applySaved(Object.entries(dictionary).map(([word, e]) => ({
      mode: 'add' as const, word, entry_id: e.entry_id || undefined, english: e.english, grammar: e.grammar, definition: e.definition || '',
    })))
    const held = existing.length ? ` ${existing.length} already in the dictionary, some under another accent spelling (${existing.slice(0, 5).join('; ')}${existing.length > 5 ? '…' : ''}): not added again.` : ''
    setAddedNote(`${added.length} ${added.length === 1 ? 'word' : 'words'} added to the dictionary.${held}`)
  }

  const openEditor = (sel: Selection, prefill?: EntryPrefill | null) => {
    setEditor({ word: sel.word, entry: pageDictionary[sel.key], prefill: prefill ?? null, example: sel.sentence.text_only })
  }

  // ── Fetch & analyze ─────────────────────────────────────────────────────
  const handleStop = () => {
    abortRef.current?.abort()
    setLoading(false)
    setDone(true)
  }

  const suggestedEnglish = suggestCounterpart(url, 'chk', englishUrl)
  // Only one side is offered at a time: when both are filled but disagree, the
  // Chuukese article is the one being analysed, so the English one is changed.
  const suggestedChuukese = suggestedEnglish ? null : suggestCounterpart(englishUrl, 'en', url)

  const handleAnalyze = async (opts: { force?: boolean } = {}) => {
    if (!url.trim()) { setError('Enter the article URL first'); return }
    setLoading(true); setDone(false); setError('')
    literalTried.current = ''
    summaryTried.current = ''
    // Literal sentences already written are kept: a sentence that comes back
    // with the same Chuukese and English gets its earlier one, not a new request.
    const kept = new Map<string, AnalyzedSentence>()
    for (const p of paragraphs) for (const sn of p.sentences) {
      if (sn.literal_sense && sn.links) kept.set(`${sn.chuukese}\n${sn.english_text || ''}`, sn)
    }
    const keepLiteral = (para: StreamedParagraph): StreamedParagraph => (!kept.size ? para : {
      ...para,
      sentences: para.sentences.map((sn) => {
        const old = kept.get(`${sn.chuukese}\n${sn.english_text || ''}`)
        return old && !sn.literal_sense && old.words.length === sn.words.length ? { ...sn, literal_sense: old.literal_sense, links: old.links } : sn
      }),
    })
    setMeta(null); setParagraphs([]); setProgress(0); setActiveId(null); setSelection(null); setGloss(null); setAddedNote('')
    abortRef.current = new AbortController()

    // Someone may already have analysed this article: reuse that instead of
    // fetching wol.jw.org again. The lookup also files it in this user's list.
    // Re-analyze skips this and fetches afresh.
    if (!opts.force) try {
      const existing = await axios.get('/api/article-analyses/lookup', { params: { url: url.trim() } })
      if (existing.data?.found) {
        applySavedDoc(existing.data)
        setActiveId(existing.data._id)
        setLoading(false)
        await loadSaved()
        return
      }
    } catch {
      // 404 means nobody has it yet; anything else falls through to a fresh fetch.
    }

    let finalMeta: ArticleMeta | null = null
    let finalParas: StreamedParagraph[] = []
    let finalSentenceCount = 0

    try {
      const response = await fetch('/api/sentences/analyze-url', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ url: url.trim(), english_url: englishUrl.trim() || undefined }),
        signal: abortRef.current.signal,
      })

      if (!response.ok) {
        const text = await response.text()
        try { setError(JSON.parse(text).error || 'Request failed') } catch { setError(`HTTP ${response.status}`) }
        setLoading(false)
        return
      }

      const reader = response.body!.getReader()
      const decoder = new TextDecoder()
      let buffer = ''

      const processLine = async (trimmed: string) => {
        if (!trimmed) return
        let event: Record<string, unknown>
        try { event = JSON.parse(trimmed) } catch { return }

        if (event.type === 'meta') {
          finalMeta = event as unknown as ArticleMeta
          setMeta(finalMeta)
          englishTyped.current = false
          setEnglishUrl(String(event.english_url || ''))
        } else if (event.type === 'paragraph') {
          const para = keepLiteral(event as unknown as StreamedParagraph)
          finalParas = [...finalParas, para]
          finalSentenceCount += para.sentence_count
          setParagraphs((prev) => [...prev, para])
          setProgress((prev) => prev + 1)
        } else if (event.type === 'done') {
          finalSentenceCount = Number(event.total_sentences) || finalSentenceCount
          setDone(true)
          setLoading(false)
          if (finalMeta) await saveRef.current(finalMeta, finalParas, finalSentenceCount)
        } else if (event.type === 'error') {
          setError(String(event.message))
          setLoading(false)
        }
      }

      while (true) {
        const { value, done: streamDone } = await reader.read()
        if (value) buffer += decoder.decode(value, { stream: true })
        const lines = buffer.split('\n')
        buffer = streamDone ? '' : (lines.pop() ?? '')
        for (const line of lines) await processLine(line.trim())
        if (streamDone) {
          if (buffer.trim()) await processLine(buffer.trim())
          break
        }
      }
    } catch (err) {
      if (!(err instanceof DOMException && err.name === 'AbortError')) {
        setError(err instanceof Error ? err.message : 'Could not fetch the article')
      }
      setLoading(false)
    }
  }

  // ── Render ──────────────────────────────────────────────────────────────
  const selectedEntry = selection ? pageDictionary[selection.key] : undefined
  const selectedNear = selection ? maps.find((m) => m.similar[selection.key])?.similar[selection.key] : undefined

  return (
    <Container size="xl" py="md">
      <Title order={2} mb={4}>Article Analysis</Title>
      <Text c="dimmed" size="sm" mb="lg">
        Fetch a Chuukese article from wol.jw.org: every word is checked against the dictionary and each
        sentence is shown with its English from the parallel article.
      </Text>

      <Group align="flex-start" gap="lg" wrap="nowrap" className={styles.layout}>
        <HistorySidebar
          saved={saved}
          activeId={activeId}
          onSelect={loadAnalysis}
          onDelete={deleteAnalysis}
          isAdmin={isAdmin}
          loading={sidebarLoading}
          error={sidebarError}
        />

        <Box style={{ flex: 1, minWidth: 0 }}>
          <Paper p="md" withBorder mb="md" data-tour="article-url">
            <Stack gap="sm">
              <TextInput
                label="Chuukese article"
                placeholder="https://wol.jw.org/chk/wol/d/r303/lp-te/2026281"
                value={url}
                onChange={(e) => {
                  setUrl(e.currentTarget.value)
                  if (!englishTyped.current) setEnglishUrl('')
                }}
                leftSection={<IconWorld size={16} />}
                onKeyDown={(e) => e.key === 'Enter' && !loading && handleAnalyze()}
                disabled={loading}
              />
              {suggestedChuukese && !loading && (
                <Suggestion address={suggestedChuukese} onUse={() => setUrl(suggestedChuukese)} />
              )}
              <TextInput
                label="English article"
                description="Optional — enter either article and the matching address is suggested"
                placeholder="https://wol.jw.org/en/wol/d/r1/lp-e/2026281"
                value={englishUrl}
                onChange={(e) => {
                  englishTyped.current = e.currentTarget.value !== ''
                  setEnglishUrl(e.currentTarget.value)
                }}
                leftSection={<IconLanguage size={14} />}
                disabled={loading}
              />
              {suggestedEnglish && !loading && (
                <Suggestion
                  address={suggestedEnglish}
                  onUse={() => { englishTyped.current = false; setEnglishUrl(suggestedEnglish) }}
                />
              )}
              <Group justify="space-between" wrap="wrap">
                <GlossLegend />
                <Group gap="xs">
                  {loading && <Button color="red" variant="light" onClick={handleStop}>Stop</Button>}
                  {done && activeId && (
                    <Button variant="light" leftSection={<IconRefresh size={16} />} onClick={() => handleAnalyze({ force: true })}>Re-analyze</Button>
                  )}
                  <Button onClick={() => handleAnalyze()} loading={loading} leftSection={<IconSearch size={16} />} disabled={!url.trim()}>
                    Fetch & analyze
                  </Button>
                </Group>
              </Group>
            </Stack>
          </Paper>

          {error && <Alert icon={<IconAlertCircle size={16} />} color="red" mb="md">{error}</Alert>}

          {meta && (
            <Paper withBorder radius="md" p="md" mb="md">
              <Group justify="space-between" align="flex-start" wrap="wrap">
                <Stack gap={4} style={{ flex: 1, minWidth: 240 }}>
                  <Text fw={700} size="lg" className={styles.title}>{meta.title}</Text>
                  {meta.source_label && <Text size="xs" c="dimmed">{meta.source_label}</Text>}
                  <Group gap="md" wrap="wrap">
                    <Anchor href={meta.url} target="_blank" rel="noopener noreferrer" size="xs">
                      <Group gap={4} wrap="nowrap"><IconExternalLink size={13} />Chuukese article</Group>
                    </Anchor>
                    {meta.english_url && (
                      <Anchor href={meta.english_url} target="_blank" rel="noopener noreferrer" size="xs">
                        <Group gap={4} wrap="nowrap"><IconExternalLink size={13} />{meta.english_title ? `English: ${meta.english_title}` : 'English article'}</Group>
                      </Anchor>
                    )}
                    {!meta.has_english && <Badge color="orange" variant="light" size="sm">No English article found</Badge>}
                  </Group>
                  {meta.english_note && <Text size="xs" c="orange">{meta.english_note}</Text>}
                </Stack>
                {(done || paragraphs.length > 0) && (
                  <Group gap="xs">
                    <Badge variant="light" color={totals.pct >= 80 ? 'green' : totals.pct >= 50 ? 'yellow' : 'red'} size="lg">
                      {totals.known} / {totals.words} words in dictionary
                    </Badge>
                    {isAdmin && done && missing.length > 0 && (
                      <Button size="xs" variant="light" leftSection={<IconPlus size={14} />} onClick={() => { setAddedNote(''); setAddMissing(true) }}>
                        Add missing words ({missing.length})
                      </Button>
                    )}
                  </Group>
                )}
              </Group>
              {addedNote && <Text size="xs" c="teal.8" mt="xs">{addedNote}</Text>}
              {loading && (
                <Stack gap={4} mt="sm">
                  <Text size="xs" c="dimmed">Analyzing paragraph {Math.min(progress + 1, meta.paragraph_count)} of {meta.paragraph_count}…</Text>
                  <Progress value={progressPct} animated size="sm" radius="xl" />
                </Stack>
              )}
            </Paper>
          )}

          {selection && (
            <Paper withBorder radius="md" p="sm" mb="md" className={styles.actionBar}>
              <Group gap="sm" wrap="wrap">
                <Text fw={700} className={styles.headword} c="blue.8">{selection.word}</Text>
                {selectedEntry ? (
                  <>
                    {selectedEntry.variant_of && <Badge size="sm" variant="light" color="blue">in dictionary as “{selectedEntry.variant_of}”</Badge>}
                    <Text size="sm">{selectedEntry.english || <Text component="span" c="dimmed" fs="italic">no translation yet</Text>}</Text>
                    {selectedEntry.grammar && <Badge size="xs" variant="outline">{selectedEntry.grammar}</Badge>}
                  </>
                ) : selectedNear && selectedNear.length > 0 ? (
                  <Text size="xs" c="dimmed">not in dictionary · similar: {selectedNear.slice(0, 4).map((s) => s.word).join(', ')}</Text>
                ) : (
                  <Text size="xs" c="dimmed">not in dictionary</Text>
                )}
                <Group gap={4} ml="auto" wrap="nowrap">
                  {canMatch && !selectedEntry && selectedNear && selectedNear.length > 0 && (
                    <Menu position="bottom-end" withinPortal>
                      <Menu.Target>
                        <Button size="xs" variant="light" color="blue" leftSection={<IconLink size={14} />}>Same word as…</Button>
                      </Menu.Target>
                      <Menu.Dropdown>
                        <Menu.Label>Match “{selection.word}” to an entry</Menu.Label>
                        {selectedNear.map((s) => (
                          <Menu.Item key={s.word} onClick={() => { setMatchError(''); setMatchTo({ word: selection.word, key: selection.key, to: s }) }}>
                            <Text span fw={600}>{s.word}</Text>{s.english && <Text span c="dimmed" size="sm"> — {s.english}</Text>}
                          </Menu.Item>
                        ))}
                      </Menu.Dropdown>
                    </Menu>
                  )}
                  {isAdmin && (
                    <Button size="xs" variant="light" leftSection={selectedEntry ? <IconPencil size={14} /> : <IconPlus size={14} />} onClick={() => openEditor(selection)}>
                      {selectedEntry ? 'Edit' : 'Add'}
                    </Button>
                  )}
                  {(!selectedEntry || selectedEntry.status === 'untranslated') && (
                    <Button size="xs" variant="light" color="violet" leftSection={<IconSparkles size={14} />} onClick={() => setSuggest(selection)}>
                      Suggest
                    </Button>
                  )}
                  <Button size="xs" variant="light" color="teal" leftSection={<IconQuote size={14} />} onClick={() => setExamplesWord(selection.word)}>
                    Examples
                  </Button>
                  {myWord?.key === selection.key && myWord.note && !myWord.failed ? (
                    <Badge size="lg" variant="light" color="teal" leftSection={<IconCheck size={12} />}>{myWord.note}</Badge>
                  ) : (
                    <Tooltip label={myWord?.key === selection.key && myWord.failed ? myWord.note : 'Add this word to your My Words list'}>
                      <Button size="xs" variant="light" color={myWord?.key === selection.key && myWord.failed ? 'red' : 'grape'} leftSection={<IconCards size={14} />}
                        loading={myWord?.key === selection.key && !!myWord.busy} onClick={() => void addToMyWords(selection, selectedEntry)}>
                        My Words
                      </Button>
                    </Tooltip>
                  )}
                  <Tooltip label="Clear selection">
                    <ActionIcon variant="subtle" color="gray" onClick={() => setSelection(null)} aria-label="Clear selection"><IconX size={14} /></ActionIcon>
                  </Tooltip>
                </Group>
              </Group>
            </Paper>
          )}

          {literalStatus && (
            <Group gap="xs" mb="xs">
              <Loader size="xs" />
              <Text size="xs" c="dimmed">Writing literal sentences: paragraph {literalStatus.at} of {literalStatus.of}…</Text>
            </Group>
          )}
          {literalError && (
            <Text size="xs" c="dimmed" mb="xs">Literal sentences not added: {literalError}</Text>
          )}
          {summarizing && (
            <Group gap="xs" mb="xs">
              <Loader size="xs" />
              <Text size="xs" c="dimmed">Writing a summary of each paragraph…</Text>
            </Group>
          )}
          {summaryError && (
            <Text size="xs" c="dimmed" mb="xs">Summaries not added: {summaryError}</Text>
          )}
          {paragraphs.length > 0 && (
            <Stack gap="sm">
              {groupHeads.length > 0 && (
                <Group justify="space-between" gap="xs" wrap="nowrap" data-tour="article-fold">
                  <Text size="xs" c="dimmed">Each question is folded with a summary of its paragraphs. Open one to read the paragraphs in full and sentence by sentence.</Text>
                  <Button size="xs" variant="subtle" onClick={toggleAll} style={{ flexShrink: 0 }}>{allOpen ? 'Collapse all' : 'Expand all'}</Button>
                </Group>
              )}
              {paragraphs.map((para, pi) => {
                const block = blocks[pi]
                if (!block) return null
                if (block.kind === 'reviewHeading') {
                  return (
                    <Paper key={para.index} withBorder radius="md" p="sm" className={styles.heading} mt="md">
                      <Group gap="xs">
                        <Badge variant="filled" color="violet">Review</Badge>
                        <Text fw={700} c="violet.9">{para.raw_text}</Text>
                      </Group>
                    </Paper>
                  )
                }
                if (block.kind === 'heading') {
                  return (
                    <Paper key={para.index} withBorder radius="md" p="sm" className={styles.heading}>
                      <Group gap="xs">
                        <Text fw={700} c="violet.9">{para.raw_text}</Text>
                        <Badge size="xs" variant="outline" color="violet" ml="auto">§{pi + 1}</Badge>
                      </Group>
                    </Paper>
                  )
                }
                const { kind, title, marker, prefix, showMarker, group } = block
                const head = group === pi
                const isOpen = group === null || openSet.has(group)
                if (!isOpen && !head) return null
                const members = head ? (groupMembers.get(pi) || []) : []
                const inGroup = members.filter((m) => blocks[m]?.kind === 'paragraph')
                const sentencesIn = members.reduce((n, m) => n + paragraphs[m].sentences.length, 0)
                const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`
                const markerRow = (
                  <Group gap="sm" align="center" wrap="nowrap" className={styles.paraMarker}>
                    {head && (isOpen ? <IconChevronDown size={18} className={styles.foldChevron} /> : <IconChevronRight size={18} className={styles.foldChevron} />)}
                    <Text className={styles.paraNumber}>{marker}</Text>
                    <Text size="sm" fw={600} c="violet.9" style={{ whiteSpace: 'nowrap' }}>
                      {title}
                    </Text>
                    <Divider style={{ flex: 1 }} color="violet.2" />
                    {head ? (
                      <Text size="xs" c="dimmed" style={{ whiteSpace: 'nowrap' }}>
                        {kind === 'question' ? `${plural(inGroup.length, 'paragraph')} · ` : ''}{plural(sentencesIn, 'sentence')}
                      </Text>
                    ) : kind !== 'intro' && kind !== 'supplementary' && (
                      <Text size="xs" c="dimmed">{plural(para.sentences.length, 'sentence')}</Text>
                    )}
                  </Group>
                )
                return (
                  <Fragment key={para.index}>
                    {head ? (
                      <UnstyledButton
                        className={styles.foldHead}
                        mt={pi === 0 ? 0 : 'sm'}
                        onClick={() => toggleGroup(pi)}
                        aria-expanded={isOpen}
                        aria-label={`${isOpen ? 'Collapse' : 'Expand'} ${title}`}
                      >
                        {markerRow}
                      </UnstyledButton>
                    ) : showMarker && <Box mt={pi === 0 ? 0 : 'sm'}>{markerRow}</Box>}
                    {head && (
                      // Top to bottom: each paragraph in full (once the group is
                      // open) with its summary under it, then the question.
                      <Stack gap={8} className={styles.folded}>
                        {inGroup.map((m) => (
                          <Stack key={paragraphs[m].index} gap={4}>
                            {isOpen && (
                              <Text className={styles.fullParagraph}>
                                <GlossedWords text={paragraphs[m].raw_text} dictionary={maps[m].dictionary} similar={maps[m].similar} phrases={maps[m].phrases} onGloss={setGloss} />
                              </Text>
                            )}
                            <Group gap="xs" wrap="nowrap" align="flex-start" className={isOpen ? styles.summary : undefined}>
                              {kind === 'question' && <Text size="sm" className={styles.summaryMark}>¶ {blocks[m]?.marker}</Text>}
                              <Text size="sm" c={paragraphs[m].summary ? undefined : 'dimmed'}>
                                {paragraphs[m].summary || (summarizing ? 'Writing the summary…' : 'No summary yet.')}
                              </Text>
                            </Group>
                          </Stack>
                        ))}
                        {kind === 'question' && (
                          <div>
                            <Text fw={600} className={styles.foldedQuestion}>
                              <GlossedWords text={para.raw_text} dictionary={maps[pi].dictionary} similar={maps[pi].similar} phrases={maps[pi].phrases} onGloss={setGloss} />
                            </Text>
                            {paragraphEnglish(para) && <Text size="sm" c="dimmed">{paragraphEnglish(para)}</Text>}
                          </div>
                        )}
                      </Stack>
                    )}
                    {isOpen && (
                      <>
                        {para.sentences.map((s, si) => (
                          <SentenceRow
                            key={`${para.index}-${si}`}
                            sentence={s}
                            label={kind === 'intro' ? `i${pi + 1}.${si + 1}` : `${prefix}.${si + 1}`}
                            maps={maps[pi]}
                            onGloss={setGloss}
                            onSelect={(sel, at) => { setSelection(sel); setGloss(null); setWordMenu(at ? { sel, ...at } : null) }}
                            selectedKey={selection?.sentence === s ? selection.key : null}
                            articleRef={meta?.title || meta?.url || ''}
                          />
                        ))}
                        {kind === 'question' && meta?.url && (
                          <MyComments
                            question={{ paragraph: para.index, chuukese: para.raw_text, english: para.sentences.map((s) => s.english_text || '').join(' ').trim() }}
                            store={myComments}
                            onGloss={setGloss}
                          />
                        )}
                      </>
                    )}
                  </Fragment>
                )
              })}
            </Stack>
          )}

          {loading && meta && (
            <Group gap="sm" mt="sm">
              <Loader size="sm" />
              <Text size="sm" c="dimmed">Analyzing paragraph {Math.min(progress + 1, meta.paragraph_count)} of {meta.paragraph_count}…</Text>
            </Group>
          )}
          {!isAdmin && paragraphs.length > 0 && (
            <Text size="xs" c="dimmed" mt="md">
              Click a word to see examples or send a suggested entry to the review queue. Editing entries here is for admins.
            </Text>
          )}
        </Box>
      </Group>

      <Divider my="xl" />
      <Text size="xs" c="dimmed" ta="center">
        Articles are fetched live from wol.jw.org and saved so you can reopen them here. Word tints come from our Chuukese dictionary.
      </Text>

      {gloss && <GlossCard gloss={gloss} />}
      {wordMenu && (() => {
        const { sel, x, y } = wordMenu
        const entry = pageDictionary[sel.key]
        const mine = myWord?.key === sel.key ? myWord : null
        const above = y > window.innerHeight - 170
        return (
          <Paper
            withBorder shadow="md" radius="md" p="xs" role="dialog" aria-label={`${sel.word}: actions`}
            onClick={(e) => e.stopPropagation()}
            style={{
              position: 'fixed', zIndex: 250, width: 250,
              left: Math.max(8, Math.min(x - 20, window.innerWidth - 258)),
              ...(above ? { bottom: window.innerHeight - y + 14 } : { top: y + 14 }),
            }}
          >
            <Stack gap={6}>
              <Text fw={700} className={styles.headword} c="blue.8">{sel.word}</Text>
              <Text size="sm" c={entry?.english ? undefined : 'dimmed'} lineClamp={3}>{entry?.english || 'not in dictionary'}</Text>
              {mine?.note && !mine.failed ? (
                <Badge size="lg" variant="light" color="teal" leftSection={<IconCheck size={12} />}>{mine.note}</Badge>
              ) : (
                <Button size="xs" variant="light" color="grape" leftSection={<IconCards size={14} />} loading={!!mine?.busy} onClick={() => void addToMyWords(sel, entry)}>
                  Add to My Words
                </Button>
              )}
              {mine?.failed && <Text size="xs" c="red">{mine.note}</Text>}
            </Stack>
          </Paper>
        )
      })()}

      <EntryEditor
        opened={!!editor}
        onClose={() => setEditor(null)}
        word={editor?.word || ''}
        entry={editor?.entry}
        prefill={editor?.prefill}
        example={editor?.example}
        onSaved={applySaved}
      />
      <SuggestModal
        word={suggest?.word ?? null}
        sentence={suggest?.sentence.text_only || ''}
        english={suggest?.sentence.english_text || null}
        englishSource="article"
        canAdd={isAdmin}
        onClose={() => setSuggest(null)}
        onUse={(prefill) => { const sel = suggest!; setSuggest(null); openEditor(sel, prefill) }}
      />
      <WolExamplesDrawer word={examplesWord} onClose={() => setExamplesWord(null)} />
      <Modal opened={!!matchTo} onClose={() => setMatchTo(null)} title={<Text fw={700} size="lg">Match this spelling?</Text>}>
        {matchTo && (
          <Stack gap="sm">
            <Text size="sm">
              Read <Text span fw={700}>{matchTo.word}</Text> as the dictionary entry <Text span fw={700}>{matchTo.to.word}</Text>
              {matchTo.to.english ? <> ({matchTo.to.english})</> : null}?
            </Text>
            <Text size="xs" c="dimmed">
              The spelling is kept on that entry, so it shows this definition in every article from now on. No second entry is made.
            </Text>
            {matchError && <Alert color="red">{matchError}</Alert>}
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setMatchTo(null)} disabled={matchBusy}>Cancel</Button>
              <Button leftSection={<IconLink size={16} />} onClick={confirmMatch} loading={matchBusy}>Match</Button>
            </Group>
          </Stack>
        )}
      </Modal>
      <AddMissingModal
        opened={addMissing}
        onClose={() => setAddMissing(false)}
        words={missing}
        reference={meta?.url || ''}
        onAdded={missingAdded}
      />
    </Container>
  )
}
