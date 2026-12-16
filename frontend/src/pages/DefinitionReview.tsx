/**
 * DefinitionReview — proposals for better dictionary definitions.
 *
 * Claude drafts a definition for each entry in the house style, using the
 * dictionary's own example sentences and Bible verses as evidence, and says how
 * sure it is. An admin assigns proposals to translators; a translator sees only
 * the ones assigned to them. Nothing in the dictionary changes until a person
 * accepts a proposal, optionally after editing it.
 */
import { useCallback, useContext, useEffect, useState } from 'react'
import {
  Container, Title, Text, Group, Stack, Badge, Button, Paper, Select, TextInput, Textarea,
  Loader, Alert, Pagination, Collapse, ActionIcon, Tooltip,
} from '@mantine/core'
import { IconCheck, IconX, IconRotate, IconChevronDown, IconChevronUp, IconAlertCircle } from '@tabler/icons-react'
import { notifications } from '@mantine/notifications'
import axios from 'axios'
import { UserContext } from '../contexts/UserContext'

interface Example { chuukese: string; english: string }
interface Sense { definition: string; examples: Example[] }
interface Proposed {
  gloss: string
  senses: Sense[]
  form: string
  literal: string
  see: string
  grammar_note: string
  wol_refs: string[]
}
interface Row {
  id: string
  headword: string
  status: 'pending' | 'applied' | 'rejected'
  verified: boolean
  confidence_pct: number
  confidence: 'high' | 'medium' | 'low'
  assignee: string | null
  current: { gloss?: string; definition?: string; grammar?: string }
  proposed: Proposed
  evidence: {
    summary?: string
    note?: string
    dropped?: string[]
    sentences?: { chuukese: string; english: string; source: string }[]
    problems?: string[]
  }
}
interface Summary {
  total: number
  status: Record<string, number>
  pending_bands: { high: number; medium: number; low: number }
  unassigned?: number
  assigned?: Record<string, number>
}
interface Person { email: string; name: string; role: string }

const BAND_COLOR = { high: 'teal', medium: 'yellow', low: 'red' } as const
const BANDS: Record<string, { min_conf?: number; max_conf?: number }> = {
  high: { min_conf: 85 },
  medium: { min_conf: 50, max_conf: 84 },
  low: { max_conf: 49 },
}

function wolUrl(code: string) {
  const m = /^W(\d+)(?:\.(\d+))?$/.exec(code)
  return m ? `https://wol.jw.org/chk/wol/d/r303/lp-te/${m[1]}${m[2] ? `#p=${m[2]}` : ''}` : '#'
}

function Card({ row, people, isAdmin, onDecide, onAssign }: {
  row: Row
  people: Person[]
  isAdmin: boolean
  onDecide: (r: Row, action: 'accept' | 'reject' | 'reopen', proposed?: Proposed) => Promise<void>
  onAssign: (r: Row, who: string | null) => Promise<void>
}) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [draft, setDraft] = useState<Proposed>(row.proposed)
  const pending = row.status === 'pending'
  const edited = JSON.stringify(draft) !== JSON.stringify(row.proposed)
  const ev = row.evidence || {}

  const run = async (action: 'accept' | 'reject' | 'reopen') => {
    setBusy(true)
    try {
      await onDecide(row, action, action === 'accept' && edited ? draft : undefined)
    } finally {
      setBusy(false)
    }
  }
  const setSense = (i: number, text: string) =>
    setDraft({ ...draft, senses: draft.senses.map((s, k) => (k === i ? { ...s, definition: text } : s)) })

  return (
    <Paper withBorder p="md" radius="md">
      <Group justify="space-between" align="flex-start" wrap="nowrap">
        <Stack gap={6} style={{ flex: 1, minWidth: 0 }}>
          <Group gap="xs">
            <Text fw={700} size="lg" style={{ fontFamily: 'Georgia, serif' }}>{row.headword}</Text>
            {row.current.grammar && <Badge variant="light" color="gray">{row.current.grammar}</Badge>}
            <Tooltip label={ev.note || 'How sure Claude is that the proposed definition is right'} multiline w={320}>
              <Badge color={BAND_COLOR[row.confidence]}>{row.confidence_pct}% {row.confidence}</Badge>
            </Tooltip>
            {row.verified && <Badge variant="outline" color="blue">verified: restyle only</Badge>}
            {row.status !== 'pending' && <Badge color={row.status === 'applied' ? 'teal' : 'red'}>{row.status}</Badge>}
            {row.assignee && <Badge variant="light" color="grape">{row.assignee}</Badge>}
            {(ev.problems?.length ?? 0) > 0 && <Badge color="orange" leftSection={<IconAlertCircle size={10} />}>style check</Badge>}
          </Group>

          <Group gap="xl" align="flex-start" wrap="wrap">
            <Stack gap={2} style={{ minWidth: 220, flex: 1 }}>
              <Text size="xs" c="dimmed" tt="uppercase">Now</Text>
              <Text size="sm">{row.current.gloss || '—'}</Text>
              <Text size="xs" c="dimmed" style={{ whiteSpace: 'pre-wrap' }}>{row.current.definition || ''}</Text>
            </Stack>
            <Stack gap={4} style={{ minWidth: 280, flex: 2 }}>
              <Text size="xs" c="dimmed" tt="uppercase">Proposed{pending ? ' (edit before accepting)' : ''}</Text>
              <TextInput label="Gloss" size="xs" value={draft.gloss} disabled={!pending}
                onChange={(e) => setDraft({ ...draft, gloss: e.currentTarget.value })} />
              {draft.senses.map((s, i) => (
                <Textarea key={i} size="xs" autosize minRows={1} disabled={!pending}
                  label={draft.senses.length > 1 ? `Definition ${i + 1}` : 'Definition'}
                  value={s.definition} onChange={(e) => setSense(i, e.currentTarget.value)} />
              ))}
              <Group gap="xs" grow>
                <TextInput label="Form" size="xs" value={draft.form} disabled={!pending}
                  onChange={(e) => setDraft({ ...draft, form: e.currentTarget.value })} />
                <TextInput label="Literally" size="xs" value={draft.literal} disabled={!pending}
                  onChange={(e) => setDraft({ ...draft, literal: e.currentTarget.value })} />
                <TextInput label="See" size="xs" value={draft.see} disabled={!pending}
                  onChange={(e) => setDraft({ ...draft, see: e.currentTarget.value })} />
              </Group>
              {draft.wol_refs.length > 0 && (
                <Group gap={6}>
                  <Text size="xs" c="dimmed">WOL:</Text>
                  {draft.wol_refs.map((c) => (
                    <Badge key={c} size="xs" variant="light" component="a" href={wolUrl(c)} target="_blank" style={{ cursor: 'pointer' }}>{c}</Badge>
                  ))}
                </Group>
              )}
            </Stack>
          </Group>
        </Stack>

        <Stack gap={6} align="flex-end">
          {pending ? (
            <Group gap="xs" wrap="nowrap">
              <Button size="xs" color="teal" leftSection={<IconCheck size={14} />} loading={busy} onClick={() => run('accept')}>
                {edited ? 'Accept edited' : 'Accept'}
              </Button>
              <Button size="xs" variant="light" color="red" leftSection={<IconX size={14} />} loading={busy} onClick={() => run('reject')}>
                Reject
              </Button>
            </Group>
          ) : (
            <Button size="xs" variant="subtle" leftSection={<IconRotate size={14} />} loading={busy} onClick={() => run('reopen')}>Reopen</Button>
          )}
          {isAdmin && (
            <Select size="xs" placeholder="Assign to…" clearable w={190} value={row.assignee}
              data={people.map((p) => ({ value: p.email.toLowerCase(), label: p.name }))}
              onChange={(v) => onAssign(row, v)} />
          )}
          <ActionIcon variant="subtle" onClick={() => setOpen(!open)} aria-label="Evidence">
            {open ? <IconChevronUp size={16} /> : <IconChevronDown size={16} />}
          </ActionIcon>
        </Stack>
      </Group>

      <Collapse in={open}>
        <Stack gap={6} mt="sm">
          {ev.summary && <Text size="sm"><b>Evidence:</b> {ev.summary}</Text>}
          {ev.note && <Text size="sm"><b>Why this confidence:</b> {ev.note}</Text>}
          {ev.dropped && ev.dropped.length > 0 && <Text size="xs" c="dimmed">Left out: {ev.dropped.join('; ')}</Text>}
          {ev.problems && ev.problems.map((p) => <Text key={p} size="xs" c="orange">{p}</Text>)}
          {(ev.sentences || []).map((s, i) => (
            <Text key={i} size="xs">
              <b>{i + 1}.</b> <i>{s.chuukese}</i> — {s.english} <Text span c="dimmed">({s.source})</Text>
            </Text>
          ))}
          {(ev.sentences || []).length === 0 && <Text size="xs" c="dimmed">No example sentence or verse used this word.</Text>}
        </Stack>
      </Collapse>
    </Paper>
  )
}

export default function DefinitionReview() {
  const { role } = useContext(UserContext)
  const isAdmin = role === 'admin'
  const [rows, setRows] = useState<Row[]>([])
  const [total, setTotal] = useState(0)
  const [summary, setSummary] = useState<Summary | null>(null)
  const [people, setPeople] = useState<Person[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [page, setPage] = useState(1)
  const [status, setStatus] = useState<string>('pending')
  const [band, setBand] = useState<string>('')
  const [who, setWho] = useState<string>('')
  const [q, setQ] = useState('')
  const [bulkTo, setBulkTo] = useState<string | null>(null)
  const perPage = 25

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const params: Record<string, string | number> = { status, page, per_page: perPage }
      if (band) Object.assign(params, BANDS[band])
      if (who) params.assignee = who
      if (q.trim()) params.q = q.trim()
      const [list, sum] = await Promise.all([
        axios.get('/api/definition-reviews', { params }),
        axios.get('/api/definition-reviews/summary'),
      ])
      setRows(list.data.items)
      setTotal(list.data.total)
      setSummary(sum.data)
    } catch (e) {
      setError(axios.isAxiosError(e) ? e.response?.data?.error || e.message : String(e))
    } finally {
      setLoading(false)
    }
  }, [status, band, who, q, page])

  useEffect(() => { load() }, [load])
  useEffect(() => {
    if (isAdmin) axios.get('/api/definition-reviews/assignees').then((r) => setPeople(r.data.assignees)).catch(() => {})
  }, [isAdmin])

  const decide = async (r: Row, action: 'accept' | 'reject' | 'reopen', proposed?: Proposed) => {
    try {
      await axios.post(`/api/definition-reviews/${r.id}/decide`, { action, proposed })
      notifications.show({ message: action === 'accept' ? `${r.headword} updated` : `${r.headword}: ${action}`, color: 'teal' })
      load()
    } catch (e) {
      notifications.show({ title: 'Not saved', message: axios.isAxiosError(e) ? e.response?.data?.error || e.message : String(e), color: 'red' })
    }
  }
  const assign = async (r: Row, to: string | null) => {
    try {
      await axios.post('/api/definition-reviews/assign', { ids: [r.id], assignee: to })
      load()
    } catch (e) {
      notifications.show({ title: 'Not assigned', message: axios.isAxiosError(e) ? e.response?.data?.error || e.message : String(e), color: 'red' })
    }
  }
  const assignShown = async () => {
    if (!bulkTo) return
    const flt: Record<string, unknown> = { unassigned: true, limit: 100, ...(band ? BANDS[band] : {}) }
    if (!band) flt.max_conf = 100
    try {
      const res = await axios.post('/api/definition-reviews/assign', { filter: flt, assignee: bulkTo })
      notifications.show({ message: `Assigned ${res.data.assigned} definitions`, color: 'teal' })
      load()
    } catch (e) {
      notifications.show({ title: 'Not assigned', message: axios.isAxiosError(e) ? e.response?.data?.error || e.message : String(e), color: 'red' })
    }
  }
  const acceptHigh = async () => {
    if (!window.confirm('Accept up to 50 pending definitions that are 90% confident or higher? Each keeps its previous wording in the entry history.')) return
    try {
      const res = await axios.post('/api/definition-reviews/bulk-accept', { min_conf: 90, limit: 50 })
      notifications.show({ message: `Accepted ${res.data.accepted}${res.data.failed.length ? `, ${res.data.failed.length} need a person` : ''}`, color: 'teal' })
      load()
    } catch (e) {
      notifications.show({ title: 'Not accepted', message: axios.isAxiosError(e) ? e.response?.data?.error || e.message : String(e), color: 'red' })
    }
  }

  const pages = Math.max(1, Math.ceil(total / perPage))
  return (
    <Container size="lg" py="md">
      <Stack gap="md">
        <div>
          <Title order={2}>Definition review</Title>
          <Text c="dimmed" size="sm">
            Proposed definitions in the dictionary's house style, with a confidence for each. Nothing changes until a proposal is accepted.
            {!isAdmin && ' You see the definitions assigned to you.'}
          </Text>
        </div>

        {summary && (
          <Group gap="xs">
            <Badge size="lg" variant="light">{summary.status.pending ?? 0} waiting</Badge>
            <Badge size="lg" variant="light" color="teal">{summary.pending_bands.high} high</Badge>
            <Badge size="lg" variant="light" color="yellow">{summary.pending_bands.medium} medium</Badge>
            <Badge size="lg" variant="light" color="red">{summary.pending_bands.low} low</Badge>
            <Badge size="lg" variant="outline" color="teal">{summary.status.applied ?? 0} accepted</Badge>
            <Badge size="lg" variant="outline" color="gray">{summary.status.rejected ?? 0} rejected</Badge>
            {isAdmin && <Badge size="lg" variant="light" color="grape">{summary.unassigned ?? 0} unassigned</Badge>}
          </Group>
        )}

        <Group align="flex-end" wrap="wrap">
          <Select label="Status" w={140} value={status} onChange={(v) => { setStatus(v || 'pending'); setPage(1) }}
            data={[{ value: 'pending', label: 'Waiting' }, { value: 'applied', label: 'Accepted' }, { value: 'rejected', label: 'Rejected' }]} />
          <Select label="Confidence" w={160} clearable placeholder="All" value={band || null} onChange={(v) => { setBand(v || ''); setPage(1) }}
            data={[{ value: 'high', label: 'High (85+)' }, { value: 'medium', label: 'Medium (50–84)' }, { value: 'low', label: 'Low (under 50)' }]} />
          {isAdmin && (
            <Select label="Assigned to" w={200} clearable placeholder="Anyone" value={who || null} onChange={(v) => { setWho(v || ''); setPage(1) }}
              data={[{ value: 'none', label: 'Unassigned' }, ...people.map((p) => ({ value: p.email.toLowerCase(), label: p.name }))]} />
          )}
          <TextInput label="Word" w={160} value={q} onChange={(e) => { setQ(e.currentTarget.value); setPage(1) }} />
        </Group>

        {isAdmin && (
          <Paper withBorder p="sm" radius="md">
            <Group align="flex-end" wrap="wrap">
              <Select label="Assign the next 100 unassigned (in the chosen confidence)" w={320} clearable placeholder="Translator…"
                value={bulkTo} onChange={setBulkTo} data={people.map((p) => ({ value: p.email.toLowerCase(), label: p.name }))} />
              <Button variant="light" disabled={!bulkTo} onClick={assignShown}>Assign</Button>
              <Button variant="light" color="teal" onClick={acceptHigh}>Accept up to 50 at 90%+</Button>
            </Group>
          </Paper>
        )}

        {error && <Alert color="red" icon={<IconAlertCircle size={16} />}>{error}</Alert>}
        {loading ? <Loader /> : rows.length === 0 ? (
          <Text c="dimmed">Nothing here{!isAdmin ? ' — no definitions are assigned to you right now' : ''}.</Text>
        ) : (
          <Stack gap="sm">
            {rows.map((r) => (
              <Card key={r.id + r.status + (r.assignee ?? '')} row={r} people={people} isAdmin={isAdmin} onDecide={decide} onAssign={assign} />
            ))}
          </Stack>
        )}
        {pages > 1 && <Pagination value={page} onChange={setPage} total={pages} />}
      </Stack>
    </Container>
  )
}
