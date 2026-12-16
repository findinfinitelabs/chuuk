/**
 * EditEntry — add or change a dictionary entry, laid out like the entry itself
 * (EntryDetail): the word and its translation, numbered definitions with their
 * examples, how the word is built, then references and confidence.
 */
import { useState } from 'react'
import { ActionIcon, Box, Button, Checkbox, Divider, Group, Modal, NumberInput, Select, SimpleGrid, Stack, Text, TextInput, Textarea } from '@mantine/core'
import { IconPlus, IconTrash, IconX } from '@tabler/icons-react'
import type { Sense } from './EntryDetail'

export interface EntryForm {
  chuukese_word: string
  english_translation: string
  definition: string
  senses?: Sense[]
  form: string
  literal: string
  see_also: string
  grammar_note: string
  type: string
  grammar: string
  grammar_modifier: string
  examples: string[]
  notes: string
  scripture: string
  references: string
  confidence_score?: number
  user_confirmed: boolean
  is_base_word: boolean
}

const TYPES = ['word', 'phrase', 'sentence', 'paragraph', 'question', 'scripture']
const GRAMMAR = [
  'noun', 'verb', 'adjective', 'adverb', 'pronoun', 'possessive', 'preposition', 'conjunction', 'interjection', 'auxiliary', 'particle',
  'article', 'demonstrative', 'interrogative', 'quantifier', 'classifier', 'number', 'numeral', 'prefix', 'suffix', 'phrase', 'idiom', 'expression',
]
/** The usual choices, with the entry's own value when it is another one. */
const withOwn = (list: string[], own?: string) => (own && !list.includes(own) ? [own, ...list] : list)
const isText = (type: string) => ['sentence', 'paragraph', 'question', 'scripture'].includes(type)
const NO_SENSE: Sense = { definition: '', examples: [] }

function toForm(entry: Partial<EntryForm> | null): EntryForm {
  const e = entry || {}
  return {
    chuukese_word: e.chuukese_word || '', english_translation: e.english_translation || '', definition: e.definition || '',
    senses: e.senses?.length ? e.senses : [NO_SENSE],
    form: e.form || '', literal: e.literal || '', see_also: e.see_also || '', grammar_note: e.grammar_note || '',
    type: e.type || (entry ? '' : 'word'), grammar: e.grammar || '', grammar_modifier: e.grammar_modifier || '',
    examples: Array.isArray(e.examples) ? e.examples : [], notes: e.notes || '', scripture: e.scripture || '', references: e.references || '',
    confidence_score: e.confidence_score, user_confirmed: e.user_confirmed || false, is_base_word: e.is_base_word || false,
  }
}

function Heading({ children }: { children: React.ReactNode }) {
  return <Text size="sm" fw={600}>{children}</Text>
}

export default function EditEntry({ entry, isNew, onClose, onSave, onDelete }: {
  entry: Partial<EntryForm> | null
  isNew: boolean
  onClose: () => void
  onSave: (form: EntryForm) => Promise<void>
  onDelete?: () => void
}) {
  const [form, setForm] = useState<EntryForm>(() => toForm(entry))
  const [saving, setSaving] = useState(false)
  const set = (change: Partial<EntryForm>) => setForm(f => ({ ...f, ...change }))
  const senses = form.senses || []
  const setSense = (i: number, change: Partial<Sense>) => set({ senses: senses.map((s, k) => (k === i ? { ...s, ...change } : s)) })
  const setExample = (i: number, j: number, change: Partial<Sense['examples'][0]>) =>
    setSense(i, { examples: senses[i].examples.map((x, k) => (k === j ? { ...x, ...change } : x)) })
  const whole = isText(form.type)

  const save = async () => {
    setSaving(true)
    try {
      // a sentence or verse has a translation, not a definition
      await onSave(whole ? { ...form, senses: undefined } : form)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal opened onClose={onClose} size="xl" title={<Text size="lg" fw={700}>{isNew ? 'Add entry' : 'Edit entry'}</Text>}>
      <Stack gap="md">
        <SimpleGrid cols={{ base: 1, sm: 2 }}>
          <Textarea label="Chuukese" required autosize minRows={1} lang="chk" value={form.chuukese_word} onChange={e => set({ chuukese_word: e.currentTarget.value })} />
          <Textarea label="English translation" required autosize minRows={1} value={form.english_translation} onChange={e => set({ english_translation: e.currentTarget.value })} />
        </SimpleGrid>
        <SimpleGrid cols={{ base: 1, sm: 3 }}>
          <Select label="Type" data={withOwn(TYPES, form.type)} value={form.type || null} onChange={v => set({ type: v || '' })} clearable />
          <Select label="Grammar" data={withOwn(GRAMMAR, form.grammar)} value={form.grammar || null} onChange={v => set({ grammar: v || '' })} searchable clearable />
          <TextInput label="Grammar detail" placeholder="transitive, possessive…" value={form.grammar_modifier} onChange={e => set({ grammar_modifier: e.currentTarget.value })} />
        </SimpleGrid>

        {!whole && (
          <>
            <Stack gap="xs">
              <Heading>Definition</Heading>
              {senses.map((s, i) => (
                <Group key={i} align="flex-start" wrap="nowrap" gap="xs">
                  <Text size="sm" w={18} pt={7}>{senses.length > 1 ? `${i + 1}.` : ''}</Text>
                  <Stack gap={6} style={{ flex: 1 }}>
                    <Textarea
                      aria-label={`Definition ${i + 1}`} autosize minRows={1} placeholder="To see or notice something with the eyes."
                      value={s.definition} onChange={e => setSense(i, { definition: e.currentTarget.value })}
                    />
                    {s.examples.map((x, j) => (
                      <Group key={j} gap="xs" wrap="nowrap" align="flex-start">
                        <Textarea style={{ flex: 1 }} size="xs" autosize minRows={1} lang="chk" placeholder="Example in Chuukese" aria-label="Example in Chuukese" value={x.chuukese} onChange={e => setExample(i, j, { chuukese: e.currentTarget.value })} />
                        <Textarea style={{ flex: 1 }} size="xs" autosize minRows={1} placeholder="In English" aria-label="Example in English" value={x.english} onChange={e => setExample(i, j, { english: e.currentTarget.value })} />
                        <ActionIcon variant="subtle" color="gray" aria-label="Remove example" onClick={() => setSense(i, { examples: s.examples.filter((_, k) => k !== j) })}><IconX size={14} /></ActionIcon>
                      </Group>
                    ))}
                    <Box>
                      <Button size="compact-xs" variant="subtle" leftSection={<IconPlus size={12} />} onClick={() => setSense(i, { examples: [...s.examples, { chuukese: '', english: '' }] })}>Example</Button>
                    </Box>
                  </Stack>
                  {senses.length > 1 && (
                    <ActionIcon mt={4} variant="subtle" color="gray" aria-label={`Remove definition ${i + 1}`} onClick={() => set({ senses: senses.filter((_, k) => k !== i) })}><IconX size={16} /></ActionIcon>
                  )}
                </Group>
              ))}
              <Box ml={26}>
                <Button size="compact-sm" variant="light" leftSection={<IconPlus size={14} />} onClick={() => set({ senses: [...senses, NO_SENSE] })}>Another meaning</Button>
              </Box>
            </Stack>
            <SimpleGrid cols={{ base: 1, sm: 2 }}>
              <TextInput label="How it is built" value={form.form} onChange={e => set({ form: e.currentTarget.value })} />
              <TextInput label="Literally" value={form.literal} onChange={e => set({ literal: e.currentTarget.value })} />
              <TextInput label="See" placeholder="Base word" lang="chk" value={form.see_also} onChange={e => set({ see_also: e.currentTarget.value })} />
              <TextInput label="Grammar note" value={form.grammar_note} onChange={e => set({ grammar_note: e.currentTarget.value })} />
            </SimpleGrid>
          </>
        )}

        <Divider />
        <SimpleGrid cols={{ base: 1, sm: 2 }}>
          <TextInput label="Scripture" placeholder="Matthew 24:14" description="Fills in the Chuukese and English from this verse" value={form.scripture} onChange={e => set({ scripture: e.currentTarget.value })} />
          <Textarea label="Other references" description="Verses that go with this entry" autosize minRows={1} maxRows={4} value={form.references} onChange={e => set({ references: e.currentTarget.value })} />
        </SimpleGrid>
        {form.examples.length > 0 && (
          <Textarea label="Older examples" description="One on each line" autosize minRows={1} maxRows={6} value={form.examples.join('\n')} onChange={e => set({ examples: e.currentTarget.value.split('\n') })} />
        )}
        <Textarea label="Notes" autosize minRows={1} value={form.notes} onChange={e => set({ notes: e.currentTarget.value })} />
        <Group gap="lg" align="flex-end">
          <NumberInput label="Confidence" w={120} min={0} max={100} suffix="%" value={form.confidence_score ?? ''} onChange={v => set({ confidence_score: v === '' ? undefined : Number(v) })} />
          <Checkbox mb={8} label="Verified by a person" color="teal" checked={form.user_confirmed} onChange={e => set({ user_confirmed: e.currentTarget.checked })} />
          <Checkbox mb={8} label="Base word" color="violet" checked={form.is_base_word} onChange={e => set({ is_base_word: e.currentTarget.checked })} />
        </Group>

        <Group justify="space-between">
          {onDelete ? <Button variant="subtle" color="red" leftSection={<IconTrash size={16} />} onClick={onDelete}>Delete</Button> : <div />}
          <Group gap="sm">
            <Button variant="default" onClick={onClose}>Cancel</Button>
            <Button onClick={save} loading={saving} disabled={!form.scripture && (!form.chuukese_word.trim() || !form.english_translation.trim())}>Save</Button>
          </Group>
        </Group>
      </Stack>
    </Modal>
  )
}
