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
interface Options {
  levels: { level: number; label: string }[]
  tenses: string[]
  persons: { id: string; en: string }[]
  inferred: string[]
  to_do: string
}

export default function LanguageGenerator() {
  const [options, setOptions] = useState<Options | null>(null)
  const [level, setLevel] = useState<string>('1')
  const [person, setPerson] = useState<string>('')
  const [tense, setTense] = useState<string>('')
  const [count, setCount] = useState<number | string>(10)
  const [seed, setSeed] = useState<number | string>('')
  const [sentences, setSentences] = useState<Sentence[]>([])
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

        {(options.inferred.length > 0 || options.to_do) && (
          <Alert color="gray" title="Still to check">
            {options.inferred.length > 0 && (
              <Text size="sm">Not on the sheet, so a speaker should check: {options.inferred.join('; ')}.</Text>
            )}
            {options.to_do && <Text size="sm" mt={options.inferred.length ? 'xs' : 0}>{options.to_do}</Text>}
          </Alert>
        )}
      </Stack>
    </Container>
  )
}
