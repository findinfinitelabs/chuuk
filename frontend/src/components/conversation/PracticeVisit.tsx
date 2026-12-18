/**
 * Practice a visit: the person says or types in English what they would say at
 * the door, sees it in Chuukese, and Claude answers as the householder. A
 * saved visit is an ordinary own conversation, so it can be edited and printed.
 */
import { useEffect, useRef, useState } from 'react'
import { ActionIcon, Alert, Box, Button, Card, Group, Loader, Paper, Select, Stack, Switch, Text, TextInput, Textarea, Title, Tooltip } from '@mantine/core'
import { IconArrowBackUp, IconDeviceFloppy, IconDoor, IconMicrophone, IconPlayerStop, IconPlus, IconSend } from '@tabler/icons-react'
import axios from 'axios'
import { Link } from 'react-router-dom'
import { useUser } from '../../contexts/UserContext'
import { useUserCache } from '../../hooks/useUserCache'
import AddToTalk from '../AddToTalk'
import { useDictation } from './useDictation'
import styles from './OwnConversation.module.css'

interface Turn { who: 'visitor' | 'householder'; chk: string; en: string }
interface Visit { savedId: string | null; mood: string; notes: string; turns: Turn[]; over: boolean }

// The keys are HOUSEHOLDERS in src/translation/claude_translator.py.
const MOODS = [
  { value: 'any', label: 'Surprise me' },
  { value: 'friendly', label: 'Friendly' },
  { value: 'curious', label: 'Curious, asks questions' },
  { value: 'busy', label: 'Busy' },
  { value: 'church', label: 'Has their own church' },
  { value: 'doubtful', label: 'Doubts that God cares' },
  { value: 'grieving', label: 'Lost someone in death' },
  { value: 'not_interested', label: 'Not interested' },
]
const newVisit = (mood = 'any', notes = ''): Visit => ({ savedId: null, mood, notes, turns: [], over: false })
const errorMessage = (e: unknown, fallback: string) => (axios.isAxiosError(e) && (e.response?.data?.error as string)) || fallback

function Bubble({ turn, showEnglish }: { turn: Turn; showEnglish: boolean }) {
  const [open, setOpen] = useState(false)
  const mine = turn.who === 'visitor'
  return (
    <Paper withBorder p="sm" radius="md" className={`${styles.bubble} ${mine ? styles.mine : ''}`}>
      <Group justify="space-between" gap="xs" wrap="nowrap">
        <Text size="xs" fw={700} c="dimmed">{mine ? 'You' : 'Householder'}</Text>
        {turn.chk && <AddToTalk chk={turn.chk} en={turn.en} source="conversation" />}
      </Group>
      {turn.chk && <Text className={styles.chk}>{turn.chk}</Text>}
      {showEnglish || open || !turn.chk
        ? <Text size="sm" c="dimmed">{turn.en}</Text>
        : <Button size="compact-xs" variant="subtle" onClick={() => setOpen(true)}>Show English</Button>}
    </Paper>
  )
}

export default function PracticeVisit() {
  const { email } = useUser()
  const [visit, setVisit] = useUserCache<Visit>('practice_visit', newVisit(), email)
  const [text, setText] = useState('')
  const [showEnglish, setShowEnglish] = useState(true)
  const [saying, setSaying] = useState('') // what was sent and has no answer yet
  const [saving, setSaving] = useState(false)
  const [savedTurns, setSavedTurns] = useState(0)
  const [error, setError] = useState('')
  const run = useRef(0) // a new visit must not get the old one's answer
  const end = useRef<HTMLDivElement>(null)
  const before = useRef('') // what was typed before the microphone was turned on
  const mic = useDictation((heard) => setText(`${before.current} ${heard}`.trim()))
  const { turns } = visit

  useEffect(() => { if (turns.length || saying) end.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }) }, [turns.length, saying])

  const say = async () => {
    const said = text.trim()
    if (!said || saying) return
    mic.cancel()
    const mine = ++run.current
    setText(''); setSaying(said); setError('')
    try {
      const { data } = await axios.post('/api/conversation/householder', { turns, text: said, mood: visit.mood, notes: visit.notes })
      if (mine !== run.current) return
      setVisit((v) => ({ ...v, over: !!data.over, turns: [...v.turns, { who: 'visitor', ...data.visitor }, { who: 'householder', ...data.householder }] }))
    } catch (e) {
      if (mine !== run.current) return
      setText((t) => t || said) // nothing said is lost
      setError(errorMessage(e, 'The householder did not answer. Try again.'))
    }
    setSaying('')
  }

  const startOver = () => {
    if (turns.length > savedTurns && !window.confirm('Start a new visit? This one is not saved.')) return
    run.current += 1
    mic.cancel()
    setVisit((v) => newVisit(v.mood, v.notes)); setText(''); setSaying(''); setSavedTurns(0); setError('')
  }
  /** Take back the last exchange, to say it another way. */
  const takeBack = () => {
    setText(turns[turns.length - 2]?.en || '')
    setVisit((v) => ({ ...v, over: false, turns: v.turns.slice(0, -2) }))
    setSavedTurns(0)
  }
  const save = async () => {
    setSaving(true); setError('')
    try {
      const { data } = await axios.post('/api/conversations', {
        kind: 'script', id: visit.savedId || undefined, title: `Practice visit: ${turns[0].en.slice(0, 60)}`,
        people: [{ id: 'visitor', name: 'Me' }, { id: 'householder', name: 'Householder' }],
        lines: turns.map((t, i) => ({ id: `p${i}`, person: t.who, en: t.en, chk: t.chk })),
      })
      setVisit((v) => ({ ...v, savedId: data.id })); setSavedTurns(turns.length)
    } catch (e) {
      setError(errorMessage(e, 'Could not save the visit'))
    } finally {
      setSaving(false)
    }
  }
  const isSaved = savedTurns > 0 && savedTurns === turns.length

  return (
    <div className={styles.page}>
      <Group justify="space-between" mb="sm" wrap="wrap">
        <div>
          <Title order={2}><IconDoor size={26} style={{ verticalAlign: 'middle' }} /> Practice a visit</Title>
          <Text c="dimmed" size="sm">Say in English what you would say at the door. You see it in Chuukese, and the householder answers.</Text>
        </div>
        <Group gap="xs">
          <Switch label="English" checked={showEnglish} onChange={(e) => setShowEnglish(e.currentTarget.checked)} />
          <Button variant="default" leftSection={<IconPlus size={16} />} onClick={startOver} disabled={!turns.length && !saying}>New visit</Button>
          <Button leftSection={<IconDeviceFloppy size={16} />} onClick={save} loading={saving} disabled={!turns.length || isSaved || !!saying}>{isSaved ? 'Saved' : 'Save'}</Button>
        </Group>
      </Group>

      {turns.length === 0 && !saying && (
        <Card withBorder radius="md" mb="sm">
          <Group align="flex-start" gap="sm" wrap="wrap">
            <Select label="Who opens the door" data={MOODS} value={visit.mood} onChange={(mood) => mood && setVisit((v) => ({ ...v, mood }))} allowDeselect={false} w={230} />
            <TextInput label="More about the person or the visit (optional)" placeholder="A grandmother cooking for her family; I want to talk about Christmas" maxLength={300} value={visit.notes}
              onChange={(e) => { const notes = e.currentTarget.value; setVisit((v) => ({ ...v, notes })) }} style={{ flex: 1, minWidth: 240 }} />
          </Group>
        </Card>
      )}

      <Stack gap="xs" aria-live="polite">
        {turns.map((t, i) => <Bubble key={i} turn={t} showEnglish={showEnglish} />)}
        {saying && (
          <>
            <Bubble turn={{ who: 'visitor', chk: '', en: saying }} showEnglish />
            <Group gap={8}><Loader size="xs" /><Text size="sm" c="dimmed">Putting it in Chuukese; the householder is listening…</Text></Group>
          </>
        )}
      </Stack>

      {visit.over && !saying && <Text size="sm" c="dimmed" mt="sm">The householder ended the visit. Start a new one, or take back your last words and try another way.</Text>}
      {error && <Alert color="red" mt="sm" withCloseButton onClose={() => setError('')}>{error}</Alert>}
      {isSaved && <Text size="sm" mt="sm">Saved. Find it under <Link to="/conversation?mode=own">My own conversation</Link>, in My conversations, to edit or print it.</Text>}

      <Paper withBorder p="sm" radius="md" mt="sm">
        <Group align="flex-end" gap="xs" wrap="nowrap">
          <Box style={{ flex: 1, minWidth: 0 }}>
            <Textarea label="What you say" placeholder={turns.length ? 'Your answer, in English' : 'Hello! We are visiting your neighbors today.'} autosize minRows={2} maxRows={6} maxLength={1000} value={text}
              onChange={(e) => { mic.cancel(); setText(e.currentTarget.value) }}
              onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); say() } }} />
          </Box>
          {mic.supported && (
            <Tooltip label={mic.listening ? 'Stop listening' : 'Speak in English'}>
              <ActionIcon size={42} radius="xl" variant={mic.listening ? 'filled' : 'light'} color={mic.listening ? 'red' : undefined} aria-label={mic.listening ? 'Stop listening' : 'Speak in English'} disabled={!!saying}
                onClick={() => { if (mic.listening) mic.stop(); else { before.current = text.trim(); mic.start() } }}>
                {mic.listening ? <IconPlayerStop size={20} /> : <IconMicrophone size={20} />}
              </ActionIcon>
            </Tooltip>
          )}
          <Tooltip label="Say it (Enter)"><ActionIcon size={42} radius="xl" aria-label="Say it" onClick={say} disabled={!text.trim() || !!saying}><IconSend size={20} /></ActionIcon></Tooltip>
        </Group>
        <Group justify="space-between" mt={6} gap="xs">
          <Text size="xs" c={mic.problem ? 'red' : 'dimmed'}>
            {mic.problem || (mic.listening ? 'Listening… check the words, then send them.' : mic.supported ? 'Your browser turns speech into text, usually through its own online service.' : 'This browser cannot turn speech into text; Chrome, Edge and Safari can.')}
          </Text>
          {turns.length > 0 && !saying && <Button size="compact-xs" variant="subtle" leftSection={<IconArrowBackUp size={14} />} onClick={takeBack}>Take back my last words</Button>}
        </Group>
      </Paper>
      <Text size="xs" c="dimmed" mt="xs">The Chuukese and the householder are Claude’s. Have someone who speaks Chuukese check the wording before you use it.</Text>
    </div>
  )
}
