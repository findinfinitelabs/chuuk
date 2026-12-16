/**
 * LanguageGenerator — random Chuukese sentences from slot patterns.
 *
 * Follows the "Universal Language Generators" sheet: each level adds a slot
 * (description, tense, where and when, with, want-to). Sentences are shown
 * with their English meaning and in the sheet's columns.
 */
import { useCallback, useEffect, useState } from 'react'
import { Container, Title, Text, Group, Stack, Button, Paper, Select, NumberInput, Table, Alert, Loader } from '@mantine/core'
import { IconRefresh, IconAlertCircle } from '@tabler/icons-react'
import axios from 'axios'

interface Slot { role: string; chuukese: string; english: string }
interface Sentence { chuukese: string; english: string; person: string; tense: string; slots: Slot[] }
interface Word { slot: string; chuukese: string; english: string; dictionary: string; source: string }
interface Options {
  levels: { level: number; label: string }[]
  tenses: string[]
  persons: { id: string; en: string }[]
  words: Word[]
  unresolved: { chk: string; note: string }[]
}

export default function LanguageGenerator() {
  const [options, setOptions] = useState<Options | null>(null)
  const [level, setLevel] = useState<string>('1')
  const [person, setPerson] = useState<string>('')
  const [tense, setTense] = useState<string>('')
  const [count, setCount] = useState<number | string>(10)
  const [seed, setSeed] = useState<number | string>('')
  const [sentences, setSentences] = useState<Sentence[]>([])
  const [source, setSource] = useState<string>('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    axios.get('/api/language-generator/options').then(r => setOptions(r.data)).catch(() => setError('Could not load the generator.'))
  }, [])

  const generate = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const r = await axios.post('/api/language-generator/generate', {
        level: Number(level), person, tense, count: Number(count) || 10, seed: seed === '' ? null : Number(seed),
      })
      setSentences(r.data.sentences)
    } catch (e: any) {
      setError(e?.response?.data?.error || 'Could not generate sentences.')
    } finally {
      setLoading(false)
    }
  }, [level, person, tense, count, seed])

  useEffect(() => { if (options) generate() }, [options]) // eslint-disable-line react-hooks/exhaustive-deps

  const columns = sentences.length ? sentences[0].slots.map(s => s.role) : []
  const tenseUsed = Number(level) >= 3

  if (!options) return <Container py="lg">{error ? <Alert color="red">{error}</Alert> : <Loader />}</Container>

  return (
    <Container size="lg" py="lg">
      <Stack gap="md">
        <div>
          <Title order={2}>Language Generator</Title>
          <Text c="dimmed" size="sm">
            Builds Chuukese sentences from a pattern, one slot at a time. They are grammatical in shape but may be silly in meaning.
          </Text>
        </div>

        <Paper withBorder p="md">
          <Group align="flex-end" wrap="wrap">
            <Select label="Level" value={level} onChange={v => setLevel(v || '1')} allowDeselect={false}
              data={options.levels.map(l => ({ value: String(l.level), label: `${l.level}. ${l.label}` }))} w={320} />
            <Select label="Person" value={person} onChange={v => setPerson(v || '')} clearable placeholder="Any"
              data={options.persons.map(p => ({ value: p.id, label: p.en }))} w={170} />
            <Select label="Tense" value={tense} onChange={v => setTense(v || '')} clearable placeholder="Any"
              disabled={!tenseUsed && Number(level) !== 6}
              data={(Number(level) === 6 ? ['future', 'negative'] : options.tenses).map(t => ({ value: t, label: t }))} w={140} />
            <NumberInput label="How many" value={count} onChange={setCount} min={1} max={50} w={100} />
            <NumberInput label="Seed (repeat a set)" value={seed} onChange={setSeed} placeholder="Random" w={150} />
            <Button leftSection={<IconRefresh size={16} />} onClick={generate} loading={loading}>Generate</Button>
          </Group>
        </Paper>

        {error && <Alert color="red" icon={<IconAlertCircle size={16} />}>{error}</Alert>}

        <Paper withBorder p="md">
          <Table.ScrollContainer minWidth={600}>
            <Table striped verticalSpacing="xs">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Chuukese</Table.Th>
                  <Table.Th>English</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {sentences.map((s, i) => (
                  <Table.Tr key={i}>
                    <Table.Td><Text fw={500}>{s.chuukese}</Text></Table.Td>
                    <Table.Td><Text c="dimmed">{s.english}</Text></Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        </Paper>

        {sentences.length > 0 && (
          <Paper withBorder p="md">
            <Text fw={600} mb="xs">The sheet's columns</Text>
            <Table.ScrollContainer minWidth={600}>
              <Table verticalSpacing={2} withTableBorder>
                <Table.Thead>
                  <Table.Tr>{columns.map(c => <Table.Th key={c}>{c}</Table.Th>)}</Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {sentences.map((s, i) => (
                    <Table.Tr key={i}>{s.slots.map((sl, j) => <Table.Td key={j}>{sl.chuukese}</Table.Td>)}</Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          </Paper>
        )}

        <Paper withBorder p="md">
          <Group justify="space-between" align="flex-end" mb="xs">
            <div>
              <Text fw={600}>Word list</Text>
              <Text size="sm" c="dimmed">Where each English meaning came from. A speaker should check the inferred ones.</Text>
            </div>
            <Select label="Source" value={source} onChange={v => setSource(v || '')} clearable placeholder="All" w={160}
              data={['sheet', 'dictionary', 'WOL', 'inferred']} />
          </Group>
          <Table.ScrollContainer minWidth={600} mah={420}>
            <Table verticalSpacing={4} stickyHeader>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Chuukese</Table.Th><Table.Th>Dictionary spelling</Table.Th><Table.Th>English</Table.Th>
                  <Table.Th>Slot</Table.Th><Table.Th>Source</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {options.words.filter(w => !source || w.source === source).map((w, i) => (
                  <Table.Tr key={i}>
                    <Table.Td>{w.chuukese}</Table.Td><Table.Td>{w.dictionary}</Table.Td><Table.Td>{w.english}</Table.Td>
                    <Table.Td>{w.slot}</Table.Td><Table.Td>{w.source}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        </Paper>

        {options.unresolved.length > 0 && (
          <Alert color="gray" title="On the sheet but not used yet">
            {options.unresolved.map(u => <Text size="sm" key={u.chk}><b>{u.chk}</b>: {u.note}.</Text>)}
          </Alert>
        )}
      </Stack>
    </Container>
  )
}
