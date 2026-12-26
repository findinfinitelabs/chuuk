/**
 * PhraseBank — a person's own saved phrases: constructions worth reusing,
 * with their English, how they are built and a real sentence.
 *
 * SavePhrase is the button that puts one in (POST /api/phrases; saving the
 * same phrase twice keeps the first). PhraseBankDrawer lists them, newest
 * first, with Add to talk and Remove.
 */
import { useEffect, useState } from 'react'
import { ActionIcon, Alert, Box, Button, Drawer, Group, Loader, Stack, Text, TextInput, Tooltip } from '@mantine/core'
import { IconAlertCircle, IconBookmark, IconBookmarkFilled, IconSearch, IconTrash } from '@tabler/icons-react'
import axios from 'axios'
import AddToTalk from './AddToTalk'
import { fold } from './wolStats'
import styles from './PhraseBank.module.css'

export interface SavedPhrase {
  id: string
  chuukese: string
  english: string
  /** How it is built. */
  note: string
  /** The word whose search it came from. */
  word: string
  example: string
  example_english: string
  citation: string
  created_at: string | null
}

export type NewPhrase = Omit<SavedPhrase, 'id' | 'created_at'>

export function SavePhrase({ phrase }: { phrase: NewPhrase }) {
  const [state, setState] = useState<'idle' | 'busy' | 'saved' | 'failed'>('idle')
  const save = async () => {
    setState('busy')
    try {
      await axios.post('/api/phrases', phrase)
      setState('saved')
    } catch {
      setState('failed')
    }
  }
  if (state === 'saved') {
    return (
      <Group gap={4} wrap="nowrap">
        <IconBookmarkFilled size={14} color="#376B9A" />
        <Text size="xs" c="dimmed">In my phrases</Text>
      </Group>
    )
  }
  return (
    <Button
      size="compact-xs" variant="subtle" loading={state === 'busy'} onClick={save}
      color={state === 'failed' ? 'red' : 'blue'} leftSection={<IconBookmark size={13} />}
    >
      {state === 'failed' ? 'Could not save — try again' : 'Save to my phrases'}
    </Button>
  )
}

export function PhraseBankDrawer({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const [phrases, setPhrases] = useState<SavedPhrase[] | null>(null)
  const [error, setError] = useState('')
  const [filter, setFilter] = useState('')

  // Read each time it opens, so a phrase saved a moment ago is there.
  useEffect(() => {
    if (!opened) return
    let live = true
    axios.get('/api/phrases')
      .then((r) => { if (live) { setPhrases(r.data?.phrases || []); setError('') } })
      .catch(() => { if (live) setError('Could not load your phrases') })
    return () => { live = false }
  }, [opened])

  const remove = async (id: string) => {
    try {
      await axios.delete(`/api/phrases/${id}`)
      setPhrases((list) => (list || []).filter((p) => p.id !== id))
    } catch {
      setError('Could not remove that phrase')
    }
  }

  const want = fold(filter)
  const shown = (phrases || []).filter((p) => !want || fold(`${p.chuukese} ${p.english} ${p.word}`).includes(want))

  return (
    <Drawer opened={opened} onClose={onClose} position="right" size="lg" title={<Text fw={700}>My phrases</Text>}>
      {error && <Alert icon={<IconAlertCircle size={16} />} color="red" mb="sm">{error}</Alert>}
      {phrases === null && !error && <Group justify="center" py="xl"><Loader /></Group>}
      {phrases && phrases.length === 0 && (
        <Text c="dimmed" ta="center" py="xl">
          Nothing saved yet. Search for a word, and under “How the translators use it”
          press “Save to my phrases” on a construction you want to reuse.
        </Text>
      )}
      {phrases && phrases.length > 0 && (
        <Stack gap="sm">
          <TextInput
            placeholder="Find a phrase, in Chuukese or English"
            leftSection={<IconSearch size={14} />}
            value={filter}
            onChange={(e) => setFilter(e.currentTarget.value)}
          />
          <Text size="xs" c="dimmed">{shown.length} of {phrases.length} phrase{phrases.length === 1 ? '' : 's'}</Text>
          {shown.map((p) => (
            <Box key={p.id} className={styles.phrase}>
              <Group justify="space-between" wrap="nowrap" align="flex-start">
                <Box>
                  <Text className={styles.chuukese}>{p.chuukese}</Text>
                  <Text className={styles.english}>{p.english}</Text>
                </Box>
                <Group gap={2} wrap="nowrap">
                  <AddToTalk
                    chk={p.example || p.chuukese} en={p.example ? p.example_english : p.english}
                    source="my phrases" reference={p.citation}
                  />
                  <Tooltip label="Remove from my phrases">
                    <ActionIcon size="sm" variant="subtle" color="red" onClick={() => remove(p.id)} aria-label={`Remove ${p.chuukese}`}>
                      <IconTrash size={14} />
                    </ActionIcon>
                  </Tooltip>
                </Group>
              </Group>
              {p.note && <Text className={styles.note}>{p.note}</Text>}
              {p.example && (
                <Box className={styles.example}>
                  <Text size="sm">{p.example}</Text>
                  {p.example_english && <Text size="sm" c="dimmed">{p.example_english}</Text>}
                  {p.citation && <Text className={styles.citation}>{p.citation}</Text>}
                </Box>
              )}
            </Box>
          ))}
        </Stack>
      )}
    </Drawer>
  )
}
