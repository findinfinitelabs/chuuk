/**
 * Practice — real sentences with one word left out. The English of the
 * sentence is the clue; type the missing Chuukese word. Accents and umlauts
 * are not held against the answer. Every answer is recorded
 * (POST /api/practice/answer) so the card comes back later: after a longer
 * wait each time it is right, the next day when it is wrong.
 */
import { useEffect, useRef, useState } from 'react'
import { Badge, Box, Button, Group, Modal, Progress, Stack, Text, TextInput } from '@mantine/core'
import { IconCheck, IconX } from '@tabler/icons-react'
import axios from 'axios'
import { blank, fold } from './wolStats'
import type { PracticeCard } from './wolStats'
import styles from './Practice.module.css'

export default function Practice({
  title, cards, onClose, onAnswered,
}: {
  title: string
  /** null: closed. */
  cards: PracticeCard[] | null
  onClose: () => void
  /** An answer was recorded, so the count of cards due may have changed. */
  onAnswered?: () => void
}) {
  return (
    <Modal opened={!!cards} onClose={onClose} size="lg" title={<Text fw={700}>{title}</Text>}>
      {/* Mounted afresh each time it opens, so every run starts at the first card. */}
      {cards && <Session cards={cards} onClose={onClose} onAnswered={onAnswered} />}
    </Modal>
  )
}

function Session({
  cards, onClose, onAnswered,
}: {
  cards: PracticeCard[]
  onClose: () => void
  onAnswered?: () => void
}) {
  const [index, setIndex] = useState(0)
  const [typed, setTyped] = useState('')
  const [result, setResult] = useState<boolean | null>(null)
  const [right, setRight] = useState(0)
  const input = useRef<HTMLInputElement>(null)
  const next = useRef<HTMLButtonElement>(null)

  useEffect(() => { if (result === null) input.current?.focus(); else next.current?.focus() }, [result, index])

  const list = cards
  const card = list[index]
  const finished = index >= list.length

  const check = () => {
    if (!card || result !== null || !typed.trim()) return
    const correct = fold(typed) === fold(card.answer)
    setResult(correct)
    if (correct) setRight((n) => n + 1)
    axios.post('/api/practice/answer', { ...card, correct }).then(() => onAnswered?.()).catch(() => {
      // Practising still works when the answer cannot be recorded.
    })
  }

  const advance = () => { setIndex((i) => i + 1); setTyped(''); setResult(null) }
  const [before, word, after] = card ? blank(card.chuukese, card.answer) : ['', '', '']

  return (
    <>
      {list.length === 0 && <Text c="dimmed">There is nothing to practise here yet.</Text>}

      {card && (
        <Stack gap="sm">
          <Group justify="space-between">
            <Text size="xs" c="dimmed">Sentence {index + 1} of {list.length}</Text>
            <Badge size="sm" variant="light" color="teal">{right} right</Badge>
          </Group>
          <Progress value={(index / list.length) * 100} size="xs" />

          <Text className={styles.sentence}>
            {before}
            {result === null
              ? <span className={styles.gap} aria-label="missing word">{'\u00a0'.repeat(Math.max(6, word.length + 2))}</span>
              : <span className={result ? styles.right : styles.wrong}>{word}</span>}
            {after}
          </Text>
          <Box className={styles.english}>
            <Text size="sm">{card.english}</Text>
            {card.citation && <Text size="xs" c="dimmed" mt={2}>{card.citation}</Text>}
          </Box>

          {result === null ? (
            <Group align="flex-end" gap="sm">
              <TextInput
                ref={input}
                label="The missing Chuukese word"
                description="Accents are not needed"
                value={typed}
                onChange={(e) => setTyped(e.currentTarget.value)}
                onKeyDown={(e) => e.key === 'Enter' && check()}
                autoComplete="off"
                autoCapitalize="off"
                spellCheck={false}
                style={{ flex: 1 }}
              />
              <Button onClick={check} disabled={!typed.trim()}>Check</Button>
              <Button variant="subtle" color="gray" onClick={() => { setTyped('?'); setResult(false); axios.post('/api/practice/answer', { ...card, correct: false }).then(() => onAnswered?.()).catch(() => {}) }}>
                Show me
              </Button>
            </Group>
          ) : (
            <Group justify="space-between">
              <Group gap={6}>
                {result ? <IconCheck size={18} color="#2b8a3e" /> : <IconX size={18} color="#c92a2a" />}
                <Text size="sm">
                  {result ? 'Right.' : <>The word is <strong>{word || card.answer}</strong>.</>}
                  {' '}{result ? 'It will come back after a longer wait.' : 'It will come back tomorrow.'}
                </Text>
              </Group>
              <Button ref={next} onClick={advance}>{index + 1 < list.length ? 'Next' : 'Finish'}</Button>
            </Group>
          )}
        </Stack>
      )}

      {finished && list.length > 0 && (
        <Stack gap="sm" align="center" py="md">
          <Text fw={700} size="lg">{right} of {list.length} right</Text>
          <Text size="sm" c="dimmed" ta="center">
            These sentences are now in your practice cards. Each one comes back for review:
            the next day if it was missed, after a longer wait each time it is right.
          </Text>
          <Button onClick={onClose}>Done</Button>
        </Stack>
      )}
    </>
  )
}
