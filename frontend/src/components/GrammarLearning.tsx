/**
 * GrammarLearning — the "How Chuukese works" cards on the home page.
 *
 * Draws public/data/grammar/language_guide.json: each section is a card that
 * opens to its text, tables and examples. Change the language content there.
 * Every example, and every Chuukese word in a table, links to a wol.jw.org page
 * that has it.
 */
import { useEffect, useState } from 'react'
import { Anchor, Badge, Box, Card, Grid, Group, Modal, Stack, Table, Text, Title, Tooltip, UnstyledButton } from '@mantine/core'
import axios from 'axios'

interface Source { citation: string; link: string; link_en: string }
interface Example extends Source { chuukese: string; literal: string; english: string }
interface WordSource extends Source { chuukese: string; english: string }
interface Block {
  type: 'text' | 'table' | 'examples'
  title?: string
  text?: string
  columns?: string[]
  rows?: string[][]
  chuukese?: number[]
  sources?: Record<string, WordSource>
  items?: Example[]
}
interface Section { id: string; title: string; category: string; summary: string; blocks: Block[] }
interface Guide { title: string; overview: string; source: string; sections: Section[] }

/** The reference, opening the Chuukese page, with the same page in English beside it. */
function Citation({ source }: { source: Source }) {
  return (
    <Text size="xs" c="dimmed" mt={2}>
      <Anchor inherit href={source.link} target="_blank" rel="noopener noreferrer">{source.citation}</Anchor>
      {' · '}
      <Anchor inherit href={source.link_en} target="_blank" rel="noopener noreferrer" aria-label={`${source.citation} in English`}>English</Anchor>
    </Text>
  )
}

/** A table word that opens a page where it is used; the sentence shows on hover or focus. */
function SourcedWord({ word, source }: { word: string; source: WordSource }) {
  return (
    <Tooltip
      multiline w={320} withArrow events={{ hover: true, focus: true, touch: false }}
      label={<><Text size="sm" fw={600}>{source.chuukese}</Text><Text size="sm">{source.english}</Text><Text size="xs" mt={4}>{source.citation}</Text></>}
    >
      <Anchor inherit href={source.link} target="_blank" rel="noopener noreferrer" lang="chk">{word}</Anchor>
    </Tooltip>
  )
}

function GuideBlock({ block }: { block: Block }) {
  if (block.type === 'text') return <Text>{block.text}</Text>
  if (block.type === 'examples') {
    return (
      <div>
        <Title order={4} size="h5" mb="xs">{block.title}</Title>
        <Stack gap="md">
          {block.items?.map(x => (
            <div key={x.chuukese}>
              <Text fw={600} lang="chk">{x.chuukese}</Text>
              <Text size="sm" c="dimmed">{x.literal}</Text>
              <Text size="sm">{x.english}</Text>
              <Citation source={x} />
            </div>
          ))}
        </Stack>
      </div>
    )
  }
  return (
    <div>
      {block.title && <Title order={4} size="h5" mb="xs">{block.title}</Title>}
      <Table.ScrollContainer minWidth={Math.max(320, (block.columns?.length || 1) * 105)}>
        <Table verticalSpacing={6} withTableBorder>
          <Table.Thead>
            <Table.Tr>{block.columns?.map((c, i) => <Table.Th key={i}>{c}</Table.Th>)}</Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {block.rows?.map((row, i) => (
              <Table.Tr key={i}>
                {row.map((cell, j) => (
                  <Table.Td key={j} fw={block.chuukese?.includes(j) ? 600 : undefined}>{block.chuukese?.includes(j) && block.sources?.[cell] ? <SourcedWord word={cell} source={block.sources[cell]} /> : cell}</Table.Td>
                ))}
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    </div>
  )
}

function GrammarLearning() {
  const [guide, setGuide] = useState<Guide | null>(null)
  const [open, setOpen] = useState<Section | null>(null)

  useEffect(() => {
    axios.get('/data/grammar/language_guide.json')
      .then(r => setGuide(r.data))
      .catch(error => console.error('Failed to load language guide:', error))
  }, [])

  if (!guide?.sections) return null

  return (
    <>
      <Stack gap="md">
        <div>
          <Title order={2}>{guide.title}</Title>
          <Text mt={4}>{guide.overview}</Text>
          <Text size="sm" c="dimmed" mt={4}>{guide.source}</Text>
        </div>
        <Grid>
          {guide.sections.map(s => (
            <Grid.Col key={s.id} span={{ base: 12, sm: 6, md: 4 }}>
              <UnstyledButton onClick={() => setOpen(s)} h="100%" w="100%">
                <Card withBorder radius="md" p="md" h="100%" className="dictionary-card">
                  <Text size="xs" c="dimmed">{s.category}</Text>
                  <Title order={3} size="h4" mt={2} mb={6}>{s.title}</Title>
                  <Text size="sm">{s.summary}</Text>
                </Card>
              </UnstyledButton>
            </Grid.Col>
          ))}
        </Grid>
      </Stack>

      <Modal
        opened={!!open}
        onClose={() => setOpen(null)}
        size="xl"
        title={open && (
          <Group gap="sm">
            <Text fw={700} size="lg">{open.title}</Text>
            <Badge variant="light">{open.category}</Badge>
          </Group>
        )}
      >
        {open && (
          <Box pb="sm">
            <Stack gap="lg">
              <Text c="dimmed">{open.summary}</Text>
              {open.blocks.map((b, i) => <GuideBlock key={i} block={b} />)}
            </Stack>
          </Box>
        )}
      </Modal>
    </>
  )
}

export default GrammarLearning
