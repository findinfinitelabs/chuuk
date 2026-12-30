import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Group, Loader, Modal, Select, Stack, Text, TextInput, Textarea } from '@mantine/core'
import { IconCheck, IconSparkles } from '@tabler/icons-react'
import axios from 'axios'
import { GRAMMAR_OPTIONS } from './analysis/grammar'

export interface WordToAdd {
  word: string
  /** English already linked to the word, or proposed for it. */
  english: string
  grammar: string
  /** The dictionary holds the word already, without a definition. */
  known?: boolean
}

export interface AddedWord {
  word: string
  english: string
  grammar: string
  definition: string
}

interface Props {
  /** The word being added; null keeps the window closed. */
  target: WordToAdd | null
  chuukeseSentence: string
  englishSentence: string
  onClose: () => void
  /** Saves the entry; throws when it could not be saved. */
  onSave: (entry: AddedWord) => Promise<void>
}

const message = (e: unknown, fallback: string) =>
  (axios.isAxiosError(e) && (e.response?.data as { error?: string } | undefined)?.error) || fallback

/** Add a word the dictionary does not hold, from the Match Words window: its
 *  English, grammar and definition, with a suggestion worked out from the two
 *  sentences. Nothing is saved until the person presses Add. */
export default function AddGameWordModal({ target, chuukeseSentence, englishSentence, onClose, onSave }: Props) {
  const [english, setEnglish] = useState('')
  const [grammar, setGrammar] = useState<string | null>('noun')
  const [definition, setDefinition] = useState('')
  const [suggesting, setSuggesting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const asked = useRef(0)

  /** Ask for a suggestion. `fill` only fills what is still empty (the first,
   *  automatic request); pressing Suggest replaces what is there. */
  const suggest = async (word: string, chosen: string, fill: boolean) => {
    const turn = ++asked.current
    setSuggesting(true)
    setError('')
    try {
      const res = await axios.post('/api/dictionary/suggest-definition', {
        word, chuukese_sentence: chuukeseSentence, english_sentence: englishSentence, english: chosen,
      })
      if (turn !== asked.current) return
      const got = res.data || {}
      if (got.english) setEnglish((prev) => (fill && prev.trim() ? prev : got.english))
      if (got.grammar) setGrammar(got.grammar)
      if (got.definition) setDefinition((prev) => (fill && prev.trim() ? prev : got.definition))
      if (!got.english && !got.definition) setError('No suggestion could be made from this sentence. Type the meaning yourself.')
    } catch (e) {
      if (turn === asked.current) setError(message(e, 'Could not get a suggestion. You can still type the meaning yourself.'))
    } finally {
      if (turn === asked.current) setSuggesting(false)
    }
  }

  const word = target?.word || ''
  useEffect(() => {
    asked.current++
    if (!target) return
    setEnglish(target.english)
    setGrammar(GRAMMAR_OPTIONS.includes(target.grammar) ? target.grammar : 'noun')
    setDefinition('')
    setSaving(false)
    setSuggesting(false)
    setError('')
    suggest(target.word, target.english, true)
  }, [word]) // eslint-disable-line react-hooks/exhaustive-deps

  const save = async () => {
    if (!target || !english.trim()) return
    setSaving(true)
    setError('')
    try {
      await onSave({ word: target.word, english: english.trim(), grammar: grammar || 'noun', definition: definition.trim() })
      onClose()
    } catch (e) {
      setError(message(e, 'The word was not added. Please try again.'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal opened={!!target} onClose={onClose} title={<Text fw={600}>{target?.known ? 'Define' : 'Add'} <span className="chuukese-text-style">{word}</span>{target?.known ? '' : ' to the dictionary'}</Text>} size="lg" zIndex={300}>
      <Stack gap="sm">
        <Text size="sm" c="dimmed">
          The suggestion comes from the two sentences you are matching. Check it, change what is wrong, then save it.
        </Text>
        <Text size="sm" className="chuukese-text-style">{chuukeseSentence}</Text>
        <Text size="sm">{englishSentence}</Text>
        <TextInput label="English" description="One to three short equivalents, separated by commas" value={english} onChange={(e) => setEnglish(e.currentTarget.value)} required />
        <Select label="Grammar" data={GRAMMAR_OPTIONS} value={grammar} onChange={setGrammar} allowDeselect={false} comboboxProps={{ zIndex: 400 }} />
        <Textarea label="Definition" description="What the word means, in a plain line" value={definition} onChange={(e) => setDefinition(e.currentTarget.value)} minRows={2} autosize />
        {error && <Alert color="orange" p="xs">{error}</Alert>}
        <Group justify="space-between" mt="xs">
          <Button variant="light" leftSection={suggesting ? <Loader size={14} /> : <IconSparkles size={16} />} disabled={suggesting || saving} onClick={() => suggest(word, english.trim(), false)}>
            {suggesting ? 'Working out a suggestion…' : 'Suggest again'}
          </Button>
          <Group gap="xs">
            <Button variant="subtle" onClick={onClose}>Cancel</Button>
            <Button leftSection={<IconCheck size={16} />} onClick={save} loading={saving} disabled={!english.trim()}>{target?.known ? 'Save definition' : 'Add to dictionary'}</Button>
          </Group>
        </Group>
      </Stack>
    </Modal>
  )
}
