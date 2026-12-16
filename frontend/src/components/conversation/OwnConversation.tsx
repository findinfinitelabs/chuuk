/**
 * A conversation the person brings: paste it (or write it line by line), say
 * who is speaking, and translate all of it to Chuukese at once, so each line
 * fits what was said before it. Lines the person corrected are kept, and
 * guide the rest when it is translated again.
 */
import { useCallback, useEffect, useState } from 'react'
import { ActionIcon, Alert, Badge, Box, Button, Card, Group, Menu, Paper, Select, Stack, Switch, Text, TextInput, Textarea, Title, Tooltip } from '@mantine/core'
import { IconArrowDown, IconArrowUp, IconCheck, IconDeviceFloppy, IconEdit, IconFolderOpen, IconLanguage, IconMessages, IconPlus, IconPrinter, IconTrash, IconUserPlus, IconX } from '@tabler/icons-react'
import axios from 'axios'
import { useUser } from '../../contexts/UserContext'
import { useUserCache } from '../../hooks/useUserCache'
import AddToTalk from '../AddToTalk'
import { parseScript } from './parseScript'
import styles from './OwnConversation.module.css'

interface Person { id: string; name: string }
interface ScriptLine { id: string; person: string; en: string; chk: string; edited?: boolean }
interface Draft { id: string | null; title: string; people: Person[]; lines: ScriptLine[] }
interface SavedMeta { id: string; kind?: string; title: string; step_count: number }

const MAX_PEOPLE = 12
const COLORS = ['#1971c2', '#c2255c', '#2f9e44', '#e8590c', '#7048e8', '#0c8599', '#a61e4d', '#5c940d', '#364fc7', '#862e9c', '#846358', '#495057']
const newId = () => Math.random().toString(36).slice(2, 10)
const emptyDraft = (): Draft => ({ id: null, title: '', people: [{ id: newId(), name: 'Person 1' }, { id: newId(), name: 'Person 2' }], lines: [] })
const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase()

const errorMessage = (e: unknown, fallback: string) =>
  (axios.isAxiosError(e) && (e.response?.data?.error as string)) || fallback

function LineCard({ line, people, color, first, last, showEnglish, onChange, onMove, onRemove }: {
  line: ScriptLine; people: Person[]; color: string; first: boolean; last: boolean; showEnglish: boolean
  onChange: (patch: Partial<ScriptLine>) => void; onMove: (by: -1 | 1) => void; onRemove: () => void
}) {
  const [draft, setDraft] = useState<ScriptLine | null>(null)
  const save = () => {
    if (!draft) return
    const en = draft.en.trim()
    const chkChanged = draft.chk.trim() !== line.chk
    // New English with the old Chuukese under it would be wrong: translate it again.
    const chk = en !== line.en && !chkChanged ? '' : draft.chk.trim()
    onChange({ person: draft.person, en, chk, edited: chk ? chkChanged || line.edited : false })
    setDraft(null)
  }
  const name = people.find((p) => p.id === line.person)?.name || 'Unnamed'

  if (draft) {
    return (
      <Paper withBorder p="sm" radius="md" style={{ borderLeft: `4px solid ${color}` }}>
        <Stack gap="xs">
          <Select label="Who says it" data={people.map((p) => ({ value: p.id, label: p.name || 'Unnamed' }))} value={draft.person} onChange={(v) => v && setDraft({ ...draft, person: v })} allowDeselect={false} maw={240} />
          <Textarea autosize minRows={1} label="English" value={draft.en} onChange={(e) => setDraft({ ...draft, en: e.currentTarget.value })} />
          <Textarea autosize minRows={1} label="Chuukese" value={draft.chk} onChange={(e) => setDraft({ ...draft, chk: e.currentTarget.value })} />
          <Text size="xs" c="dimmed">Change only the English and the line is translated again. Chuukese you change yourself is kept.</Text>
          <Group gap="xs" justify="flex-end">
            <Button size="xs" variant="default" leftSection={<IconX size={14} />} onClick={() => setDraft(null)}>Cancel</Button>
            <Button size="xs" leftSection={<IconCheck size={14} />} onClick={save} disabled={!draft.en.trim() && !draft.chk.trim()}>Done</Button>
          </Group>
        </Stack>
      </Paper>
    )
  }
  return (
    <Paper withBorder p="sm" radius="md" className={styles.line} style={{ borderLeft: `4px solid ${color}` }}>
      <div className={styles.row}>
        <Box style={{ flex: 1, minWidth: 0 }}>
          <Group gap={6}>
            <Text size="sm" fw={700} style={{ color }}>{name}</Text>
            {line.edited && <Badge size="xs" variant="outline" color="green" className={styles.screenOnly}>your wording</Badge>}
          </Group>
          {line.chk
            ? <Text className={styles.chk}>{line.chk}</Text>
            : <Text size="xs" c="orange" className={styles.screenOnly}>Not translated yet</Text>}
          {(showEnglish || !line.chk) && line.en && <Text size="sm" c={line.chk ? 'dimmed' : undefined}>{line.en}</Text>}
        </Box>
        <Group gap={0} wrap="nowrap" className={styles.screenOnly}>
          {line.chk && <AddToTalk chk={line.chk} en={line.en} source="conversation" />}
          <Tooltip label="Edit"><ActionIcon variant="subtle" color="gray" aria-label="Edit line" onClick={() => setDraft(line)}><IconEdit size={16} /></ActionIcon></Tooltip>
          <ActionIcon variant="subtle" color="gray" aria-label="Move up" disabled={first} onClick={() => onMove(-1)}><IconArrowUp size={16} /></ActionIcon>
          <ActionIcon variant="subtle" color="gray" aria-label="Move down" disabled={last} onClick={() => onMove(1)}><IconArrowDown size={16} /></ActionIcon>
          <Tooltip label="Remove"><ActionIcon variant="subtle" color="red" aria-label="Remove line" onClick={onRemove}><IconTrash size={16} /></ActionIcon></Tooltip>
        </Group>
      </div>
    </Paper>
  )
}

export default function OwnConversation() {
  const { email } = useUser()
  // Kept in the browser as it is written, so leaving the page loses nothing.
  const [draft, setDraft] = useUserCache<Draft>('own_conversation', emptyDraft(), email)
  const [pasted, setPasted] = useState('')
  const [next, setNext] = useState<{ person: string | null; text: string }>({ person: null, text: '' })
  const [showEnglish, setShowEnglish] = useState(true)
  const [busy, setBusy] = useState<'translate' | 'save' | null>(null)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const [saved, setSaved] = useState<SavedMeta[]>([])
  const { people, lines } = draft

  const change = (patch: (d: Draft) => Partial<Draft>) => { setNote(''); setDraft((d) => ({ ...d, ...patch(d) })) }
  const colorOf = (id: string) => COLORS[Math.max(0, people.findIndex((p) => p.id === id)) % COLORS.length]
  const todo = lines.filter((l) => !l.chk).length
  const redo = lines.filter((l) => l.chk && !l.edited && l.en).length

  const loadSaved = useCallback(async () => {
    try { setSaved(((await axios.get('/api/conversations')).data as SavedMeta[]).filter((c) => c.kind === 'script')) } catch { /* the list only */ }
  }, [])
  useEffect(() => { loadSaved() }, [loadSaved])

  /** People already here keep their place; names nobody has used yet give way to the pasted ones. */
  const addPasted = () => {
    const found = parseScript(pasted)
    if (!found.length) return
    const all = lines.length ? [...people] : people.filter((p) => found.some((f) => same(f.name, p.name)))
    for (const f of found) if (!all.some((p) => same(p.name, f.name))) all.push({ id: newId(), name: f.name })
    if (all.length > MAX_PEOPLE) {
      setError(`That has ${all.length} people; a conversation can have ${MAX_PEOPLE} at most.`)
      return
    }
    setError('')
    change((d) => ({ people: all, lines: [...d.lines, ...found.map((f) => ({ id: newId(), person: all.find((p) => same(p.name, f.name))!.id, en: f.text, chk: '' }))] }))
    setPasted('')
  }

  // The next line is usually the other person's answer.
  const lastPerson = lines[lines.length - 1]?.person
  const suggested = people[(people.findIndex((p) => p.id === lastPerson) + 1) % Math.max(people.length, 1)]?.id || null
  const nextPerson = next.person && people.some((p) => p.id === next.person) ? next.person : suggested
  const addLine = () => {
    if (!next.text.trim() || !nextPerson) return
    change((d) => ({ lines: [...d.lines, { id: newId(), person: nextPerson, en: next.text.trim(), chk: '' }] }))
    setNext({ person: null, text: '' })
  }
  const move = (i: number, by: -1 | 1) => change((d) => {
    const to = [...d.lines]
    ;[to[i], to[i + by]] = [to[i + by], to[i]]
    return { lines: to }
  })

  /** Translate the lines that need it; `again` also redoes Claude's earlier ones, never the person's own. */
  const translate = async (again = false) => {
    const sent = lines.map((l) => ({ id: l.id, en: l.en, text: l.en || l.chk, chk: l.chk && (!again || l.edited || !l.en) ? l.chk : '', speaker: people.findIndex((p) => p.id === l.person) }))
    setBusy('translate'); setError(''); setNote('')
    try {
      const res = await axios.post('/api/conversation/translate', { lines: sent.map(({ text, chk, speaker }) => ({ text, chk, speaker })) })
      const got = new Map((res.data.lines as { index: number; chk: string; en: string }[]).map((l) => [sent[l.index].id, { ...l, was: sent[l.index].en }]))
      // A line changed while Claude was working keeps the change.
      setDraft((d) => ({ ...d, lines: d.lines.map((l) => { const g = got.get(l.id); return g && g.was === l.en && !l.edited ? { ...l, chk: g.chk, en: g.en } : l }) }))
    } catch (e) {
      setError(errorMessage(e, 'Could not translate the conversation'))
    } finally {
      setBusy(null)
    }
  }

  const title = draft.title.trim() || (lines.length ? people.filter((p) => lines.some((l) => l.person === p.id)).map((p) => p.name).join(', ') : '')
  const save = async () => {
    setBusy('save'); setError('')
    try {
      const res = await axios.post('/api/conversations', { kind: 'script', id: draft.id || undefined, title, people, lines })
      setDraft((d) => ({ ...d, id: res.data.id }))
      setNote('Saved')
      loadSaved()
    } catch (e) {
      setError(errorMessage(e, 'Could not save the conversation'))
    } finally {
      setBusy(null)
    }
  }
  const leave = () => !lines.length || note === 'Saved' || window.confirm('Leave this conversation? Changes you have not saved will be lost.')
  const open = async (id: string) => {
    if (!leave()) return
    try {
      const doc = (await axios.get(`/api/conversations/${id}`)).data
      setDraft({ id, title: doc.title || '', people: doc.people || [], lines: doc.lines || [] })
      setError(''); setNote('Saved')
    } catch (e) {
      setError(errorMessage(e, 'Could not open the conversation'))
    }
  }
  const remove = async (id: string) => {
    if (!window.confirm('Delete this saved conversation?')) return
    try {
      await axios.delete(`/api/conversations/${id}`)
      if (draft.id === id) setDraft((d) => ({ ...d, id: null }))
      loadSaved()
    } catch (e) {
      setError(errorMessage(e, 'Could not delete the conversation'))
    }
  }

  return (
    <div className={styles.page}>
      <Group justify="space-between" mb="sm" wrap="wrap">
        <div>
          <Title order={2}><IconMessages size={26} style={{ verticalAlign: 'middle' }} /> {title || 'My own conversation'}</Title>
          <Text c="dimmed" size="sm" className={styles.screenOnly}>Paste a conversation or write it line by line, then translate it all to Chuukese.</Text>
        </div>
        <Group gap="xs" className={styles.screenOnly}>
          <Switch label="English" checked={showEnglish} onChange={(e) => setShowEnglish(e.currentTarget.checked)} />
          <Menu shadow="md" width={320}>
            <Menu.Target><Button variant="default" leftSection={<IconFolderOpen size={16} />}>My conversations{saved.length ? ` (${saved.length})` : ''}</Button></Menu.Target>
            <Menu.Dropdown>
              {saved.length === 0 && <Menu.Label>Nothing saved yet</Menu.Label>}
              {saved.map((s) => (
                <Group key={s.id} gap={0} wrap="nowrap">
                  <Menu.Item onClick={() => open(s.id)}><Text size="sm" lineClamp={2}>{s.title}</Text><Text size="xs" c="dimmed">{s.step_count} lines</Text></Menu.Item>
                  <ActionIcon variant="subtle" color="red" aria-label={`Delete ${s.title}`} onClick={() => remove(s.id)}><IconTrash size={14} /></ActionIcon>
                </Group>
              ))}
            </Menu.Dropdown>
          </Menu>
          <Button variant="default" leftSection={<IconPlus size={16} />} onClick={() => { if (leave()) { setDraft(emptyDraft()); setError(''); setNote('') } }}>New</Button>
          <Button variant="light" leftSection={<IconPrinter size={16} />} onClick={() => window.print()} disabled={!lines.length}>Print</Button>
          <Button leftSection={<IconDeviceFloppy size={16} />} onClick={save} loading={busy === 'save'} disabled={!lines.length}>{note || (draft.id ? 'Save changes' : 'Save')}</Button>
        </Group>
      </Group>

      <Card withBorder radius="md" mb="sm" className={styles.screenOnly}>
        <Stack gap="sm">
          <Textarea label="Paste a conversation" description="Start each line with the person's name and a colon, for example “Debora: Hello”. People are added for you."
            placeholder={'Debora: Is it a big group?\nAndrea: Yes! The kids get to see their relatives.'} autosize minRows={lines.length ? 2 : 6} maxRows={16} value={pasted} onChange={(e) => setPasted(e.currentTarget.value)} />
          <Group justify="flex-end"><Button variant="light" leftSection={<IconPlus size={16} />} onClick={addPasted} disabled={!pasted.trim()}>{lines.length ? 'Add to the conversation' : 'Use this conversation'}</Button></Group>
        </Stack>
      </Card>

      <Card withBorder radius="md" mb="sm" className={styles.screenOnly}>
        <Group align="flex-end" gap="sm" wrap="wrap">
          {people.map((p, i) => {
            const used = lines.some((l) => l.person === p.id)
            return (
              <TextInput key={p.id} label={`Person ${i + 1}`} value={p.name} w={170} styles={{ input: { borderLeft: `4px solid ${colorOf(p.id)}` } }}
                onChange={(e) => { const name = e.currentTarget.value; change((d) => ({ people: d.people.map((x) => (x.id === p.id ? { ...x, name } : x)) })) }}
                rightSection={
                  <Tooltip label={used ? 'Still has lines' : 'Remove person'}>
                    <ActionIcon variant="subtle" color="gray" size="sm" aria-label={`Remove ${p.name || 'person'}`} data-disabled={used || people.length === 1 || undefined}
                      onClick={() => { if (!used && people.length > 1) change((d) => ({ people: d.people.filter((x) => x.id !== p.id) })) }}><IconX size={14} /></ActionIcon>
                  </Tooltip>
                } />
            )
          })}
          <Button variant="light" leftSection={<IconUserPlus size={16} />} disabled={people.length >= MAX_PEOPLE} onClick={() => change((d) => ({ people: [...d.people, { id: newId(), name: `Person ${d.people.length + 1}` }] }))}>Add person</Button>
          <TextInput label="Name of this conversation" placeholder={title || 'Optional'} value={draft.title} onChange={(e) => { const t = e.currentTarget.value; change(() => ({ title: t })) }} w={240} ml="auto" />
        </Group>
      </Card>

      {error && <Alert color="red" mb="sm" withCloseButton onClose={() => setError('')}>{error}</Alert>}

      {lines.length > 0 && (
        <Group mb="sm" gap="sm" className={styles.screenOnly}>
          {todo > 0 && <Button leftSection={<IconLanguage size={16} />} onClick={() => translate()} loading={busy === 'translate'}>{todo === lines.length ? 'Translate to Chuukese' : `Translate ${todo} new ${todo === 1 ? 'line' : 'lines'}`}</Button>}
          {todo === 0 && redo > 0 && <Button variant="light" leftSection={<IconLanguage size={16} />} onClick={() => translate(true)} loading={busy === 'translate'}>Translate again</Button>}
          <Text size="xs" c="dimmed">{busy === 'translate' ? 'Claude is reading the whole conversation first…' : 'Translated by Claude. Have someone who speaks Chuukese check it before you use it.'}</Text>
        </Group>
      )}

      <Stack gap="xs">
        {lines.map((l, i) => (
          <LineCard key={l.id} line={l} people={people} color={colorOf(l.person)} first={i === 0} last={i === lines.length - 1} showEnglish={showEnglish}
            onChange={(patch) => change((d) => ({ lines: d.lines.map((x) => (x.id === l.id ? { ...x, ...patch } : x)) }))}
            onMove={(by) => move(i, by)} onRemove={() => change((d) => ({ lines: d.lines.filter((x) => x.id !== l.id) }))} />
        ))}
      </Stack>

      <Paper withBorder p="sm" radius="md" mt="sm" className={styles.screenOnly}>
        <Group align="flex-end" gap="xs" wrap="wrap">
          <Select label="Add a line for" data={people.map((p) => ({ value: p.id, label: p.name || 'Unnamed' }))} value={nextPerson} onChange={(v) => setNext({ ...next, person: v })} allowDeselect={false} w={170} />
          <TextInput aria-label="What they say" placeholder="What they say, in English or Chuukese" value={next.text} onChange={(e) => setNext({ ...next, text: e.currentTarget.value })} onKeyDown={(e) => e.key === 'Enter' && addLine()} style={{ flex: 1, minWidth: 220 }} />
          <Button variant="light" leftSection={<IconPlus size={16} />} onClick={addLine} disabled={!next.text.trim()}>Add line</Button>
        </Group>
      </Paper>
    </div>
  )
}
