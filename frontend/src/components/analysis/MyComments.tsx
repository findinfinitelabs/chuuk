/**
 * MyComments.tsx
 * Purpose: a person's own comments under a study question on the Article
 * Analysis page. The article analysis is shared by everyone; these are not.
 * Each comment is typed in English or Chuukese, and comes back in Chuukese
 * with its dictionary glosses, the English of each word in Chuukese order, a
 * close-to-Chuukese reading, and similar stored sentences from wol.jw.org.
 */

import { useCallback, useEffect, useState } from 'react'
import { ActionIcon, Alert, Anchor, Badge, Box, Button, Collapse, Group, Paper, Stack, Text, Textarea, Tooltip } from '@mantine/core'
import { IconLock, IconMessagePlus, IconPencil, IconTrash } from '@tabler/icons-react'
import axios from 'axios'
import { GlossedWords } from '../GlossedText'
import type { Dictionary, Gloss, SimilarMap } from '../GlossedText'
import type { PhraseMap } from '../glossUtils'
import { glossParts } from '../../pages/readingLine'
import { ReadingLine } from './ReadingLine'
import styles from './analysis.module.css'

const MAX_TEXT = 800

interface CommentSentence { chk: string; en: string; reads_as: string; words: { original: string; key: string }[] }
interface Example { chk: string; en: string; source: string; reference: string; link: string }
export interface StudyComment {
  id: string
  /** The index of the question's paragraph in the analysis. */
  paragraph: number
  text: string
  written_in: 'english' | 'chuukese'
  sentences: CommentSentence[]
  examples: Example[]
}
export interface CommentMaps { dictionary: Dictionary; similar: SimilarMap; phrases: PhraseMap }
interface Reply extends CommentMaps { comment: StudyComment }
interface Question { paragraph: number; chuukese: string; english: string }

const NO_MAPS: CommentMaps = { dictionary: {}, similar: {}, phrases: {} }

function problem(e: unknown, fallback: string): string {
  return axios.isAxiosError(e) ? e.response?.data?.error || fallback : fallback
}

/** My comments on one article, loaded once and kept in step with what is added, changed or deleted. */
export function useStudyComments(url: string | undefined) {
  const [comments, setComments] = useState<StudyComment[]>([])
  const [maps, setMaps] = useState<CommentMaps>(NO_MAPS)

  useEffect(() => {
    setComments([]); setMaps(NO_MAPS)
    if (!url) return
    let cancelled = false
    axios.get<{ comments: StudyComment[] } & CommentMaps>('/api/article-comments', { params: { url } })
      .then(({ data }) => {
        if (cancelled) return
        setComments(data.comments || [])
        setMaps({ dictionary: data.dictionary || {}, similar: data.similar || {}, phrases: data.phrases || {} })
      })
      .catch(() => { /* the article still reads without them */ })
    return () => { cancelled = true }
  }, [url])

  const learn = (r: Reply) => setMaps((m) => ({
    dictionary: { ...m.dictionary, ...r.dictionary }, similar: { ...m.similar, ...r.similar }, phrases: { ...m.phrases, ...r.phrases },
  }))

  const add = useCallback(async (q: Question, text: string) => {
    const { data } = await axios.post<Reply>('/api/article-comments', { url, paragraph: q.paragraph, text, question: q.chuukese, question_english: q.english })
    learn(data); setComments((all) => [...all, data.comment])
  }, [url])

  const change = useCallback(async (id: string, q: Question, text: string) => {
    const { data } = await axios.put<Reply>(`/api/article-comments/${id}`, { text, question: q.chuukese, question_english: q.english })
    learn(data); setComments((all) => all.map((c) => (c.id === id ? data.comment : c)))
  }, [])

  const remove = useCallback(async (id: string) => {
    await axios.delete(`/api/article-comments/${id}`)
    setComments((all) => all.filter((c) => c.id !== id))
  }, [])

  return { comments, maps, add, change, remove }
}

export type StudyComments = ReturnType<typeof useStudyComments>

/** The box a comment is typed in, for a new comment or a change to one. */
function CommentForm({ initial = '', saveLabel, onSave, onCancel }: { initial?: string; saveLabel: string; onSave: (text: string) => Promise<void>; onCancel: () => void }) {
  const [text, setText] = useState(initial)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const save = async () => {
    setBusy(true); setError('')
    try { await onSave(text.trim()) } catch (e) { setError(problem(e, 'Could not save your comment. Please try again.')); setBusy(false) }
  }

  return (
    <Stack gap="xs">
      <Textarea label="My comment" description="In English or Chuukese. Only you see it." placeholder="Jehovah's principles as found in the Bible help us make good decisions."
        autosize minRows={2} maxRows={8} maxLength={MAX_TEXT} value={text} onChange={(e) => setText(e.currentTarget.value)} disabled={busy} autoFocus />
      {error && <Alert color="red" p="xs">{error}</Alert>}
      <Group gap="xs">
        <Button size="xs" onClick={save} loading={busy} disabled={!text.trim() || text.trim() === initial.trim()}>{saveLabel}</Button>
        <Button size="xs" variant="default" onClick={onCancel} disabled={busy}>Cancel</Button>
        {busy && <Text size="xs" c="dimmed">Translating, looking up each word and finding similar sentences. This takes about half a minute.</Text>}
      </Group>
    </Stack>
  )
}

/** One sentence of a comment: the Chuukese, the English of each word under it in Chuukese order, then how it reads. */
function CommentLine({ sentence, maps, typedInChuukese, onGloss }: { sentence: CommentSentence; maps: CommentMaps; typedInChuukese: boolean; onGloss: (g: Gloss | null) => void }) {
  const [hover, setHover] = useState<string | null>(null)
  const parts = glossParts(sentence.words, maps.dictionary, maps.phrases, sentence.en)
  const words = sentence.words.filter((w) => !/^\d+$/.test(w.original))
  const known = words.filter((w) => maps.dictionary[w.key]).length

  return (
    <Box>
      <Text className={styles.sentence}>
        <GlossedWords text={sentence.chk} dictionary={maps.dictionary} similar={maps.similar} phrases={maps.phrases}
          onGloss={(g) => { onGloss(g); setHover(g ? g.word.toLowerCase() : null) }} />
      </Text>
      <ReadingLine label="Word by word, in Chuukese order" tone="gloss">
        <div className={styles.wordCells}>
          {parts.map((p, i) => {
            const on = !!hover && sentence.words.slice(p.start, p.end).some((w) => w.key === hover)
            const cell = (
              <div className={styles.wordCell}>
                <div className={`${styles.wordCellHead} ${on ? styles.englishHit : ''}`}>{p.original}</div>
                <div className={`${styles.wordCellText} ${p.definition ? '' : styles.wordCellNone}`}>{p.text}</div>
              </div>
            )
            return p.definition && p.definition !== p.text
              ? <Tooltip key={i} label={p.definition} multiline maw={320} withArrow openDelay={150}>{cell}</Tooltip>
              : <div key={i}>{cell}</div>
          })}
        </div>
      </ReadingLine>
      {sentence.reads_as && <ReadingLine label="Reads as" tone="literal">{sentence.reads_as}</ReadingLine>}
      <Text size="10px" fw={700} c="dimmed" tt="uppercase" mt="sm" style={{ letterSpacing: 0.6 }}>{typedInChuukese ? 'English' : 'What I wrote'}</Text>
      <Box className={styles.english}><Text className={styles.englishText}>{sentence.en}</Text></Box>
      {known < words.length && (
        <Text size="xs" c="dimmed" mt={4}>
          {words.length - known} of {words.length} words {words.length - known === 1 ? 'is' : 'are'} not in the dictionary (shown in brackets), so check {words.length - known === 1 ? 'it' : 'them'} before you use this.
        </Text>
      )}
    </Box>
  )
}

function CommentCard({ comment, maps, question, store, onGloss }: { comment: StudyComment; maps: CommentMaps; question: Question; store: StudyComments; onGloss: (g: Gloss | null) => void }) {
  const [editing, setEditing] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [showExamples, setShowExamples] = useState(false)
  const [error, setError] = useState('')

  const remove = async () => {
    try { await store.remove(comment.id) } catch (e) { setError(problem(e, 'Could not delete the comment.')); setConfirming(false) }
  }

  return (
    <Paper withBorder radius="md" p="md" className={styles.myComment} data-reading>
      <Group gap="xs" mb="xs" wrap="wrap">
        <Badge size="sm" variant="outline" color="gray" leftSection={<IconLock size={10} />}>My comment · only you see this</Badge>
        <Group gap={4} ml="auto">
          {confirming ? (
            <>
              <Text size="xs">Delete this comment?</Text>
              <Button size="compact-xs" color="red" onClick={remove}>Delete</Button>
              <Button size="compact-xs" variant="default" onClick={() => setConfirming(false)}>Keep</Button>
            </>
          ) : !editing && (
            <>
              <Tooltip label="Change my comment"><ActionIcon variant="subtle" size="sm" aria-label="Change my comment" onClick={() => setEditing(true)}><IconPencil size={14} /></ActionIcon></Tooltip>
              <Tooltip label="Delete my comment"><ActionIcon variant="subtle" size="sm" color="red" aria-label="Delete my comment" onClick={() => setConfirming(true)}><IconTrash size={14} /></ActionIcon></Tooltip>
            </>
          )}
        </Group>
      </Group>
      {error && <Alert color="red" p="xs" mb="xs">{error}</Alert>}
      {editing ? (
        <CommentForm initial={comment.text} saveLabel="Translate and save" onCancel={() => setEditing(false)}
          onSave={async (text) => { await store.change(comment.id, question, text); setEditing(false) }} />
      ) : (
        <Stack gap="md">
          {comment.sentences.map((s, i) => <CommentLine key={i} sentence={s} maps={maps} typedInChuukese={comment.written_in === 'chuukese'} onGloss={onGloss} />)}
          <Box>
            {comment.examples.length > 0 ? (
              <>
                <Button size="compact-xs" variant="subtle" onClick={() => setShowExamples((v) => !v)}>
                  {showExamples ? 'Hide' : 'Show'} {comment.examples.length} similar sentence{comment.examples.length === 1 ? '' : 's'} from wol.jw.org
                </Button>
                <Collapse in={showExamples}>
                  <Stack gap="xs" mt="xs">
                    {comment.examples.map((x, i) => (
                      <Box key={i} className={styles.english}>
                        <Text size="sm" fw={600}>{x.chk}</Text>
                        <Text size="sm" c="gray.7">{x.en}</Text>
                        {(x.reference || x.link) && (
                          <Text size="xs" c="dimmed">
                            {x.link ? <Anchor href={x.link} target="_blank" rel="noreferrer" size="xs">{x.reference || 'wol.jw.org'}</Anchor> : x.reference}
                          </Text>
                        )}
                      </Box>
                    ))}
                  </Stack>
                </Collapse>
              </>
            ) : <Text size="xs" c="dimmed">No similar sentence was found in the sentences stored from wol.jw.org.</Text>}
          </Box>
        </Stack>
      )}
    </Paper>
  )
}

/** Under a study question: my comments on it, and a way to write one. */
export function MyComments({ question, store, onGloss }: { question: Question; store: StudyComments; onGloss: (g: Gloss | null) => void }) {
  const [writing, setWriting] = useState(false)
  const mine = store.comments.filter((c) => c.paragraph === question.paragraph)

  return (
    <Stack gap="xs" className={styles.myComments}>
      {mine.map((c) => <CommentCard key={c.id} comment={c} maps={store.maps} question={question} store={store} onGloss={onGloss} />)}
      {writing ? (
        <Paper withBorder radius="md" p="md" className={styles.myComment}>
          <CommentForm saveLabel="Translate and save" onCancel={() => setWriting(false)}
            onSave={async (text) => { await store.add(question, text); setWriting(false) }} />
        </Paper>
      ) : (
        <Group>
          <Button size="xs" variant="light" leftSection={<IconMessagePlus size={14} />} onClick={() => setWriting(true)}>
            {mine.length ? 'Write another comment' : 'Write my comment'}
          </Button>
        </Group>
      )}
    </Stack>
  )
}
