/**
 * WordMeaning — what a searched word or phrase means, side by side: the meaning
 * read off the wol.jw.org sentences and their English (worked out by Claude),
 * and what our own dictionary says. Each sense shows the English words the
 * publications used for it and one sentence that shows it; "see it" scrolls to
 * that sentence in the results below.
 *
 * The page does the fetching (POST /api/wol/meaning) and hands the state in.
 */
import { Alert, Badge, Box, Button, Group, Loader, Paper, SimpleGrid, Text } from '@mantine/core'
import { IconAlertCircle, IconBook2, IconBooks } from '@tabler/icons-react'
import type { DictEntry, SimilarWord } from './GlossedText'
import type { PhraseEntry } from './glossUtils'
import styles from './WordMeaning.module.css'

export interface MeaningSense {
  definition: string
  /** The English words the published English used for the word. */
  renderings: string[]
  /** Result numbers (places in the result list) that show this sense. */
  examples: number[]
}

export interface WolMeaning {
  part_of_speech: string
  forms: string[]
  senses: MeaningSense[]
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

function DictionarySide({ word, dictionary }: { word: string; dictionary: DictionaryForQuery }) {
  const { entry, phrase, words, similar } = dictionary
  const main = phrase || entry
  const text = main ? ((main.definition || '').trim() || main.english) : ''
  return (
    <Box>
      <Group gap={6} mb={6}>
        <IconBook2 size={15} color="#376B9A" />
        <Text className={styles.heading}>Our dictionary</Text>
      </Group>
      {main ? (
        <>
          {entry?.variant_of && !phrase && (
            <Text size="xs" c="dimmed" mb={2}>Listed as <strong>{entry.variant_of}</strong></Text>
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
              <span className={styles.chuukese}>{w.word}</span>{' '}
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
                <span className={styles.chuukese}>{s.word}</span>{' '}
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
                        <Badge key={r} size="sm" variant="light" color="blue" tt="none" fw={500}>{r}</Badge>
                      ))}
                    </Group>
                  )}
                  {shown?.ex && (
                    <Box className={styles.example}>
                      <Text className={styles.chuukese}>{shown.ex.chuukese}</Text>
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
              Forms seen: <span className={styles.chuukese}>{wol.forms.join(', ')}</span>
            </Text>
          )}
          <Text size="xs" c="dimmed" mt={6}>
            Worked out by Claude from {wol.sentences_read} sentence{wol.sentences_read === 1 ? '' : 's'} and
            their published English — {confidence(wol.confidence_pct)}.
          </Text>
        </>
      )}
    </Box>
  )
}

export default function WordMeaning({
  word, state, example, onShow, onRetry,
}: {
  word: string
  state: MeaningState | undefined
  /** The result at a given place in the list, if it has its English. */
  example: (n: number) => MeaningExample | null
  /** Scroll to that result. */
  onShow: (n: number) => void
  onRetry: () => void
}) {
  if (!state) return null
  const clean = word.replace(/^["“”]+|["“”]+$/g, '')
  return (
    <Paper withBorder radius="md" p="md" mb="md" className={styles.panel}>
      <Group gap="xs" mb="sm" wrap="wrap">
        <Text size="sm" fw={700} c="dimmed">Meaning of</Text>
        <Text className={styles.word}>{clean}</Text>
        {state.status === 'done' && state.data.wol && state.data.wol.senses.length > 0 && (
          <Badge size="sm" variant="light" color={COMPARISON[state.data.wol.comparison].color}>
            {COMPARISON[state.data.wol.comparison].label}
          </Badge>
        )}
      </Group>

      {(state.status === 'waiting' || state.status === 'loading') && (
        <Group gap={8}>
          <Loader size="xs" />
          <Text size="sm" c="dimmed">
            {state.status === 'waiting'
              ? 'Waiting for the English of these sentences…'
              : 'Reading the sentences to work out the meaning…'}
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
  )
}
