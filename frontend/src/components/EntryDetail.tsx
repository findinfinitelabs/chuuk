/**
 * EntryDetail — everything the Database page knows about one entry: numbered
 * definitions, how the word is built, its spellings, verses from both
 * testaments and a sentence from wol.jw.org.
 *
 * The evidence comes from /api/database/evidence, which reads a prepared file
 * (scripts/build_word_evidence.py), not the database or wol.jw.org.
 */
import { useEffect, useState } from 'react'
import { Anchor, Box, Group, Loader, SimpleGrid, Stack, Text } from '@mantine/core'
import axios from 'axios'

export interface Sense { definition: string; examples: { chuukese: string; english: string }[] }
export interface DetailEntry {
  chuukese_word: string
  senses?: Sense[]
  form?: string
  literal?: string
  see_also?: string
  grammar_note?: string
  notes?: string
}
interface Verses {
  count: number
  refs: { ref: string; agrees: boolean; link: string }[]
  verse: { ref: string; chuukese: string; english: string; form: string } | null
}
interface Evidence {
  via: string
  spellings: { form: string; count: number; kind?: string }[]
  old_testament: Verses | null
  new_testament: Verses | null
  example: { chuukese: string; english: string; citation: string; link: string; link_en: string; form: string } | null
}

/** The sentence with the entry's word in bold. */
function WithWord({ text, word }: { text: string; word: string }) {
  const at = text.toLowerCase().indexOf(word.toLowerCase())
  if (!word || at < 0) return <>{text}</>
  return <>{text.slice(0, at)}<b>{text.slice(at, at + word.length)}</b>{text.slice(at + word.length)}</>
}

function Heading({ children }: { children: React.ReactNode }) {
  return <Text size="sm" fw={600} mb={4}>{children}</Text>
}

/** Numbered meanings, each on its own line. */
export function Senses({ senses, type }: { senses?: Sense[]; type?: string }) {
  // a whole sentence or verse has a translation, not a definition
  if (!senses?.length) return <Text size="sm" c="dimmed">{/^(sentence|scripture|question)$/.test(type ?? '') ? '—' : 'No definition yet'}</Text>
  if (senses.length === 1) return <Text size="sm">{senses[0].definition}</Text>
  return (
    <Box component="ol" m={0} pl="md">
      {senses.map((s, i) => <Text component="li" size="sm" key={i}>{s.definition}</Text>)}
    </Box>
  )
}

function Testament({ title, part }: { title: string; part: Verses | null }) {
  return (
    <div>
      <Heading>{title}{part ? ` (${part.count.toLocaleString()} ${part.count === 1 ? 'verse' : 'verses'})` : ''}</Heading>
      {!part && <Text size="sm" c="dimmed">Not found in the stored text.</Text>}
      {part?.verse && (
        <Box mb={6}>
          <Text size="sm" lang="chk"><WithWord text={part.verse.chuukese} word={part.verse.form} /></Text>
          <Text size="sm" c="dimmed">{part.verse.english}</Text>
        </Box>
      )}
      {part && (
        <Text size="sm">
          {part.refs.map((r, i) => (
            <span key={r.ref}>
              {i > 0 && ', '}
              <Anchor size="sm" href={r.link} target="_blank" rel="noopener noreferrer">{r.ref}</Anchor>{!r.agrees && '*'}
            </span>
          ))}
        </Text>
      )}
    </div>
  )
}

/** Evidence already read in this visit, so an entry opened again shows it at once. */
const seen = new Map<string, Evidence>()

/** Evidence read on an earlier visit, kept in this browser: shown at once and
 *  read again behind it. */
const evidenceKey = (word: string) => `entryEvidence:${word.toLowerCase()}`
function keptEvidence(word: string): Evidence | undefined {
  try {
    const kept = JSON.parse(localStorage.getItem(evidenceKey(word)) || 'null')
    return kept && Array.isArray(kept.spellings) ? kept : undefined
  } catch {
    return undefined
  }
}

export default function EntryDetail({ entry }: { entry: DetailEntry }) {
  const word = entry.chuukese_word
  const [got, setGot] = useState<{ word: string; evidence?: Evidence; failed?: boolean } | null>(null)
  const [kept] = useState(() => ({ word, evidence: keptEvidence(word) }))
  const evidence = seen.get(word) || (got?.word === word ? got.evidence : undefined) || (kept.word === word ? kept.evidence : undefined) || null
  const failed = !evidence && got?.word === word && !!got.failed

  useEffect(() => {
    if (seen.has(word)) return
    let current = true
    axios.get('/api/database/evidence', { params: { word } })
      .then(r => {
        seen.set(word, r.data)
        try { localStorage.setItem(evidenceKey(word), JSON.stringify(r.data)) } catch { /* read again next time */ }
        if (current) setGot({ word, evidence: r.data })
      })
      .catch(() => { if (current) setGot({ word, failed: true }) })
    return () => { current = false }
  }, [word])

  const facts = [
    ['How it is built', entry.form], ['Literally', entry.literal], ['See', entry.see_also], ['Grammar', entry.grammar_note], ['Notes', entry.notes],
  ].filter(([, v]) => v)
  const examples = (entry.senses || []).flatMap(s => s.examples)
  const uncertain = [evidence?.old_testament, evidence?.new_testament].some(p => p?.refs.some(r => !r.agrees))

  return (
    <Stack gap="md" p="sm">
      <div>
        <Heading>Definition</Heading>
        <Senses senses={entry.senses} />
        {facts.map(([label, v]) => <Text size="sm" key={label} mt={4}><Text span c="dimmed">{label}:</Text> {v}</Text>)}
        {examples.map((x, i) => (
          <Text size="sm" key={i} mt={4}><b lang="chk">{x.chuukese}</b>{x.english && <Text span c="dimmed"> {x.english}</Text>}</Text>
        ))}
      </div>
      {failed && <Text size="sm" c="dimmed">The verses and spellings could not be loaded.</Text>}
      {!evidence && !failed && <Loader size="sm" />}
      {evidence && (
        <>
          <div>
            <Heading>Spellings</Heading>
            <Group gap="md">
              {evidence.spellings.map(s => (
                <Text size="sm" key={s.form}>
                  <span lang="chk">{s.form}</span>{' '}
                  <Text span size="xs" c="dimmed">{s.count ? `seen ${s.count.toLocaleString()} ${s.count === 1 ? 'time' : 'times'}` : s.kind === 'headword' ? 'this entry' : s.kind}</Text>
                </Text>
              ))}
            </Group>
          </div>
          {evidence.via && (
            <Text size="sm" c="dimmed">This form was not found in the stored texts. The examples below are for its base word, <b>{evidence.via}</b>.</Text>
          )}
          <div>
            <Heading>Example from wol.jw.org</Heading>
            {evidence.example ? (
              <>
                <Text size="sm" lang="chk"><WithWord text={evidence.example.chuukese} word={evidence.example.form} /></Text>
                <Text size="sm" c="dimmed">{evidence.example.english}</Text>
                <Text size="xs" mt={2}>
                  <Anchor inherit href={evidence.example.link} target="_blank" rel="noopener noreferrer">{evidence.example.citation}</Anchor>
                  {evidence.example.link_en && <>{' · '}<Anchor inherit href={evidence.example.link_en} target="_blank" rel="noopener noreferrer">English</Anchor></>}
                </Text>
              </>
            ) : <Text size="sm" c="dimmed">No sentence collected yet.</Text>}
          </div>
          <SimpleGrid cols={{ base: 1, md: 2 }}>
            <Testament title="Old Testament" part={evidence.old_testament} />
            <Testament title="New Testament" part={evidence.new_testament} />
          </SimpleGrid>
          {uncertain && <Text size="xs" c="dimmed">* The word is in this verse, but the English uses a different word.</Text>}
        </>
      )}
    </Stack>
  )
}
