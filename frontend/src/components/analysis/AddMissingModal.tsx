/**
 * AddMissingModal — the confirm step before words an article analysis found
 * missing are added to the dictionary. Lists each missing word with the
 * English it was matched to in the article; the person ticks the ones to add
 * and may correct the English first. Nothing is written until they confirm,
 * and the server leaves alone any word the dictionary already holds.
 */
import { useEffect, useState } from 'react'
import { Alert, Button, Checkbox, Group, Modal, ScrollArea, Stack, Table, Text, TextInput } from '@mantine/core'
import { IconPlus } from '@tabler/icons-react'
import axios from 'axios'
import type { Dictionary } from '../GlossedText'

/** A word of the article the dictionary does not hold. */
export interface MissingWord {
  /** As written in the article. */
  word: string
  key: string
  /** The English it was matched to in the article, when a match was made. */
  english: string
  /** A sentence of the article it stands in. */
  example: string
  /** How many times the article uses it. */
  count: number
}

interface Row { english: string; on: boolean }

export function AddMissingModal({
  opened, onClose, words, reference, onAdded,
}: {
  opened: boolean
  onClose: () => void
  words: MissingWord[]
  /** The article's address, kept with each new entry. */
  reference: string
  /** The entries now in the dictionary, keyed by lowercase word. */
  onAdded: (dictionary: Dictionary, added: string[], skipped: string[]) => void
}) {
  const [rows, setRows] = useState<Record<string, Row>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  // Start from the article's matches each time the window opens.
  useEffect(() => {
    if (!opened) return
    setRows(Object.fromEntries(words.map((w) => [w.key, { english: w.english, on: !!w.english }])))
    setError('')
  }, [opened]) // eslint-disable-line react-hooks/exhaustive-deps

  const set = (key: string, patch: Partial<Row>) => setRows((prev) => ({ ...prev, [key]: { ...prev[key], ...patch } }))
  const chosen = words.filter((w) => rows[w.key]?.on && rows[w.key].english.trim())
  const matched = words.filter((w) => w.english).length

  const confirm = async () => {
    setBusy(true)
    setError('')
    try {
      const res = await axios.post('/api/dictionary/add-missing', {
        reference,
        words: chosen.map((w) => ({ chuukese: w.word, english: rows[w.key].english.trim(), example: w.example })),
      })
      const lookalikes = ((res.data?.accent_matches || []) as { word: string; entries: string[] }[]).map((m) => `${m.word} = ${m.entries.join(', ')}`)
      onAdded(res.data?.dictionary || {}, res.data?.added || [], [...(res.data?.existing || []), ...lookalikes])
      onClose()
    } catch (e) {
      setError(axios.isAxiosError(e) ? e.response?.data?.error || 'Could not add the words' : 'Could not add the words')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      opened={opened}
      onClose={onClose}
      size="xl"
      title={<Text fw={700} size="lg">Add missing words to the dictionary?</Text>}
    >
      <Stack gap="sm">
        <Text size="sm">
          {words.length} {words.length === 1 ? 'word' : 'words'} of this article {words.length === 1 ? 'is' : 'are'} not in the dictionary.
          {' '}{matched} {matched === 1 ? 'was' : 'were'} matched to English in the article and {matched === 1 ? 'is' : 'are'} ticked.
          Check each one, correct the English where needed, and untick any you do not want.
        </Text>
        <Text size="xs" c="dimmed">
          Nothing is added twice: a word the dictionary already holds is left as it is. Newer publications drop some accents,
          so a word that differs from an entry only by accents is treated as that entry: it is shown on the page under it and is not listed here.
        </Text>
        <ScrollArea.Autosize mah={420} type="auto">
          <Table verticalSpacing={4} withRowBorders>
            <Table.Thead>
              <Table.Tr>
                <Table.Th w={36} />
                <Table.Th>Chuukese</Table.Th>
                <Table.Th>English</Table.Th>
                <Table.Th>In the article</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {words.map((w) => {
                const row = rows[w.key] || { english: w.english, on: false }
                return (
                  <Table.Tr key={w.key}>
                    <Table.Td>
                      <Checkbox
                        checked={row.on}
                        onChange={(e) => set(w.key, { on: e.currentTarget.checked })}
                        aria-label={`Add ${w.word}`}
                      />
                    </Table.Td>
                    <Table.Td>
                      <Text fw={600} style={{ fontFamily: 'Georgia, serif' }}>{w.word}</Text>
                      {w.count > 1 && <Text size="xs" c="dimmed">{w.count} times</Text>}
                    </Table.Td>
                    <Table.Td>
                      <TextInput
                        size="xs"
                        value={row.english}
                        placeholder="English"
                        aria-label={`English for ${w.word}`}
                        onChange={(e) => set(w.key, { english: e.currentTarget.value, on: e.currentTarget.value.trim() !== '' })}
                      />
                    </Table.Td>
                    <Table.Td><Text size="xs" c="dimmed" lineClamp={2}>{w.example}</Text></Table.Td>
                  </Table.Tr>
                )
              })}
            </Table.Tbody>
          </Table>
        </ScrollArea.Autosize>
        {error && <Alert color="red">{error}</Alert>}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose} disabled={busy}>Cancel</Button>
          <Button leftSection={<IconPlus size={16} />} onClick={confirm} loading={busy} disabled={chosen.length === 0}>
            Add {chosen.length} {chosen.length === 1 ? 'word' : 'words'}
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}
