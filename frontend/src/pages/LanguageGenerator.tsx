/**
 * LanguageGenerator — random Chuukese sentences from slot patterns.
 *
 * Follows the "Universal Language Generators" sheet: each level adds a slot
 * (description, tense, where and when, with, want-to). Sentences are shown
 * with their English meaning and in the sheet's columns.
 */
import { useCallback, useEffect, useState } from 'react'
import { Container, Title, Text, Group, Stack, Button, Paper, Select, NumberInput, Table, Alert, Anchor, Loader } from '@mantine/core'
import { IconRefresh, IconAlertCircle } from '@tabler/icons-react'
import axios from 'axios'

interface Slot { role: string; chuukese: string; english: string }
interface Sentence { chuukese: string; english: string; person: string; tense: string; slots: Slot[] }
interface Word { slot: string; chuukese: string; english: string; sheet: string; dictionary: string; missing: string[]; source: string }
interface Options {
  levels: { level: number; label: string }[]
  tenses: string[]
  persons: { id: string; en: string }[]
  words: Word[]
  findings: Finding[]
}

type Finding = {
  sheet: string; chk: string; means: string; use: string
  chuukese: string; literal: string; english: string; citation: string; link: string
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

  // Every role any sentence has, each placed before the role that follows it in its sentence.
  const columns = sentences.reduce<string[]>((cols, s) => {
    s.slots.forEach((sl, i) => {
      if (cols.includes(sl.role)) return
      const next = s.slots.slice(i + 1).find(x => cols.includes(x.role))
      cols.splice(next ? cols.indexOf(next.role) : cols.length, 0, sl.role)
    })
    return cols
  }, [])
  const shownWords = (options?.words || []).filter(w => !source || (source === 'missing' ? w.missing.length > 0 : w.source === source))
  const tenseUsed = Number(level) >= 3

  if (!options) return <Container py="lg">{error ? <Alert color="red">{error}</Alert> : <Loader />}</Container>

  return (
    <Container size="lg" py="lg">
      <Stack gap="md">
        <div>
          <Title order={2}>Language Generator</Title>
          <Text c="dimmed" size="sm">
            Builds Chuukese sentences from a pattern, one slot at a time. Words are paired only when they fit, and the patterns follow real Chuukese sentences.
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
                    <Table.Tr key={i}>{columns.map(c => <Table.Td key={c}>{s.slots.find(sl => sl.role === c)?.chuukese}</Table.Td>)}</Table.Tr>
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
              <Text size="sm" c="dimmed">What the dictionary says about each word, and where its English came from. A speaker should check the inferred ones and those the dictionary does not have.</Text>
            </div>
            <Select label="Source" value={source} onChange={v => setSource(v || '')} clearable placeholder="All" w={200}
              data={['sheet', 'dictionary', 'WOL', 'inferred', { value: 'missing', label: 'Not in the dictionary' }]} />
          </Group>
          <Table.ScrollContainer minWidth={600} mah={420}>
            <Table verticalSpacing={4} stickyHeader>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Chuukese</Table.Th><Table.Th>English</Table.Th><Table.Th>Dictionary</Table.Th>
                  <Table.Th>Slot</Table.Th><Table.Th>Source</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {shownWords.map((w, i) => (
                  <Table.Tr key={i}>
                    <Table.Td>{w.chuukese}{w.sheet && <Text size="xs" c="dimmed">sheet: {w.sheet}</Text>}</Table.Td>
                    <Table.Td>{w.english}</Table.Td>
                    <Table.Td>
                      {w.dictionary && <Text size="sm">{w.dictionary}</Text>}
                      {w.missing.length > 0 && <Text size="sm" c="dimmed">Not in the dictionary: {w.missing.join(', ')}</Text>}
                    </Table.Td>
                    <Table.Td>{w.slot}</Table.Td><Table.Td>{w.source}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        </Paper>

        {options.findings.length > 0 && (
          <Paper withBorder p="md">
            <Text fw={600}>Words looked up on the Watchtower Online Library</Text>
            <Text size="sm" c="dimmed" mb="sm">Each sheet word in a real sentence: the Chuukese, what it says word by word, and the English of the same sentence.</Text>
            <Table.ScrollContainer minWidth={700}>
              <Table verticalSpacing="xs">
                <Table.Thead>
                  <Table.Tr><Table.Th w={130}>Sheet</Table.Th><Table.Th w={170}>Meaning</Table.Th><Table.Th>Sentence</Table.Th><Table.Th w={260}>In the generator</Table.Th></Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {options.findings.map(f => (
                    <Table.Tr key={f.sheet} style={{ verticalAlign: 'top' }}>
                      <Table.Td>{f.sheet}</Table.Td>
                      <Table.Td><b>{f.chk}</b><br />{f.means}</Table.Td>
                      <Table.Td>
                        <Text size="sm" fw={500}>{f.chuukese}</Text>
                        <Text size="sm" c="dimmed">Word by word: {f.literal}</Text>
                        <Text size="sm">{f.english}</Text>
                        {f.link
                          ? <Anchor size="xs" href={f.link} target="_blank" rel="noopener noreferrer">{f.citation}</Anchor>
                          : <Text size="xs" c="dimmed">{f.citation}</Text>}
                      </Table.Td>
                      <Table.Td><Text size="sm">{f.use}</Text></Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          </Paper>
        )}
      </Stack>
    </Container>
  )
}
