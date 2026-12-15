/**
 * Usage — an admin view of how the app is used: active people, pages opened,
 * features used and documents processed. Counts only; nothing anyone typed.
 */
import { useCallback, useEffect, useState } from 'react'
import { Alert, Box, Button, Group, Loader, Paper, ScrollArea, SegmentedControl, SimpleGrid, Stack, Table, Text, Title, Tooltip } from '@mantine/core'
import { IconAlertCircle, IconRefresh } from '@tabler/icons-react'
import axios from 'axios'
import styles from './Usage.module.css'

interface Day { day: string; users: number; views: number; actions: number }
interface Count { name: string; count: number; users: number; errors?: number; avg_ms?: number }
interface Person { email: string; name: string; views: number; actions: number; active_days: number; top_page: string; last_seen: string | null; last_login: string | null }
interface Summary {
  days: number
  since: string | null
  environment: string
  totals: { active_users: number; page_views: number; actions: number; errors: number }
  daily: Day[]
  pages: Count[]
  features: Count[]
  users: Person[]
  documents: { label: string; total: number; in_period: number }[]
}

const PAGE_NAMES: Record<string, string> = {
  '/': 'Home', '/lookup': 'Word Lookup', '/sentences': 'Sentence Analysis', '/article-analysis': 'Article Analysis',
  '/verbs': 'Verbs', '/verb-lookup': 'Verb Lookup', '/scripture': 'Scripture Lookup', '/wol-search': 'Library Search',
  '/translate': 'AI Translation', '/database': 'Database', '/publications': 'Publications', '/publications/new': 'New Publication',
  '/publications/:id': 'Publication detail', '/game': 'Translation Game', '/grammar': 'Grammar', '/compose': 'Compose',
  '/admin/users': 'Users', '/admin/reviews': 'Translation Review', '/admin/usage': 'Usage', '/ai-training': 'AI Training',
  '/conversation': 'Conversation Builder', '/talks': 'Talk Builder', '/release-notes': 'Release Notes',
}

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '—')
const shortDay = (day: string) => new Date(`${day}T12:00:00`).toLocaleDateString([], { month: 'short', day: 'numeric' })

function Stat({ label, value }: { label: string; value: number }) {
  return (
    <Paper withBorder radius="md" p="md">
      <Text size="sm" c="dimmed">{label}</Text>
      <Text fz={30} fw={700}>{value.toLocaleString()}</Text>
    </Paper>
  )
}

function Columns({ title, days, value }: { title: string; days: Day[]; value: (d: Day) => number }) {
  const max = Math.max(1, ...days.map(value))
  return (
    <Paper withBorder radius="md" p="md">
      <Group justify="space-between" mb="xs">
        <Text fw={600} size="sm">{title}</Text>
        <Text size="xs" c="dimmed">peak {Math.max(0, ...days.map(value)).toLocaleString()}</Text>
      </Group>
      <div className={styles.columns} data-dense={days.length > 100 || undefined}>
        {days.map((d) => (
          <Tooltip key={d.day} label={`${shortDay(d.day)}: ${value(d).toLocaleString()}`}>
            <div className={styles.slot} tabIndex={0} aria-label={`${shortDay(d.day)}: ${value(d)}`}>
              {value(d) > 0 && <div className={styles.column} style={{ height: `${(value(d) / max) * 100}%` }} />}
            </div>
          </Tooltip>
        ))}
      </div>
      <Group justify="space-between" mt={4}>
        <Text size="xs" c="dimmed">{days.length ? shortDay(days[0].day) : ''}</Text>
        <Text size="xs" c="dimmed">{days.length ? shortDay(days[days.length - 1].day) : ''}</Text>
      </Group>
    </Paper>
  )
}

function Ranked({ title, rows, empty }: { title: string; rows: { label: string; count: number; note: string }[]; empty: string }) {
  const max = Math.max(1, ...rows.map((r) => r.count))
  return (
    <Paper withBorder radius="md" p="md">
      <Text fw={600} size="sm" mb="sm">{title}</Text>
      {rows.length === 0 && <Text size="sm" c="dimmed">{empty}</Text>}
      <Stack gap="sm">
        {rows.map((r) => (
          <Box key={r.label}>
            <Group justify="space-between" wrap="nowrap" gap="xs">
              <Text size="sm" truncate>{r.label}</Text>
              <Text size="sm" fw={600}>{r.count.toLocaleString()}</Text>
            </Group>
            <div className={styles.track}><div className={styles.bar} style={{ width: `${(r.count / max) * 100}%` }} /></div>
            <Text size="xs" c="dimmed">{r.note}</Text>
          </Box>
        ))}
      </Stack>
    </Paper>
  )
}

const people = (n: number) => `${n} ${n === 1 ? 'person' : 'people'}`

export default function Usage() {
  const [days, setDays] = useState('30')
  const [data, setData] = useState<Summary | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [asTable, setAsTable] = useState(false)

  const load = useCallback(async () => {
    setLoading(true); setError('')
    try {
      const res = await axios.get('/api/admin/usage', { params: { days, tz: -new Date().getTimezoneOffset() } })
      setData(res.data)
    } catch (e) {
      setError(axios.isAxiosError(e) ? e.response?.data?.error || e.message : 'Could not load usage')
    } finally {
      setLoading(false)
    }
  }, [days])

  useEffect(() => { load() }, [load])

  return (
    <Stack gap="md">
      <Group justify="space-between" wrap="wrap">
        <Title order={2}>Usage</Title>
        <Group gap="xs">
          <SegmentedControl value={days} onChange={setDays} data={[{ value: '7', label: '7 days' }, { value: '30', label: '30 days' }, { value: '90', label: '90 days' }, { value: '365', label: '1 year' }]} />
          <Button variant="light" leftSection={<IconRefresh size={16} />} onClick={load} loading={loading}>Refresh</Button>
        </Group>
      </Group>

      {error && <Alert color="red" icon={<IconAlertCircle size={16} />}>{error}</Alert>}
      {!data && loading && <Loader />}

      {data && (
        <>
          <Text size="sm" c="dimmed">
            {data.since ? `Activity recorded since ${when(data.since)} in this period.` : 'No activity recorded yet in this period; counting starts when this version is first used.'}
            {data.environment !== 'production' && ' Showing local activity only.'}
          </Text>

          <SimpleGrid cols={{ base: 2, md: 4 }}>
            <Stat label="Active people" value={data.totals.active_users} />
            <Stat label="Pages opened" value={data.totals.page_views} />
            <Stat label="Features used" value={data.totals.actions} />
            <Stat label="Failed requests" value={data.totals.errors} />
          </SimpleGrid>

          <Group justify="flex-end">
            <Button size="compact-sm" variant="subtle" onClick={() => setAsTable((v) => !v)}>{asTable ? 'Show charts' : 'Show daily table'}</Button>
          </Group>
          {asTable ? (
            <Paper withBorder radius="md" p="md">
              <ScrollArea h={320}>
                <Table>
                  <Table.Thead><Table.Tr><Table.Th>Day</Table.Th><Table.Th>People</Table.Th><Table.Th>Pages</Table.Th><Table.Th>Features</Table.Th></Table.Tr></Table.Thead>
                  <Table.Tbody>
                    {[...data.daily].reverse().map((d) => (
                      <Table.Tr key={d.day}><Table.Td>{shortDay(d.day)}</Table.Td><Table.Td>{d.users}</Table.Td><Table.Td>{d.views}</Table.Td><Table.Td>{d.actions}</Table.Td></Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </ScrollArea>
            </Paper>
          ) : (
            <SimpleGrid cols={{ base: 1, lg: 3 }}>
              <Columns title="Active people per day" days={data.daily} value={(d) => d.users} />
              <Columns title="Pages opened per day" days={data.daily} value={(d) => d.views} />
              <Columns title="Features used per day" days={data.daily} value={(d) => d.actions} />
            </SimpleGrid>
          )}

          <SimpleGrid cols={{ base: 1, md: 3 }}>
            <Ranked title="Pages accessed" empty="No pages yet." rows={data.pages.slice(0, 12).map((p) => ({ label: PAGE_NAMES[p.name] || p.name, count: p.count, note: people(p.users) }))} />
            <Ranked title="Features used" empty="No features used yet." rows={data.features.slice(0, 12).map((f) => ({ label: f.name, count: f.count, note: `${people(f.users)}${f.errors ? ` · ${f.errors} failed` : ''}` }))} />
            <Ranked title="Documents processed" empty="Nothing yet." rows={data.documents.map((d) => ({ label: d.label, count: d.in_period, note: `${d.total.toLocaleString()} all time` }))} />
          </SimpleGrid>

          <Paper withBorder radius="md" p="md">
            <Text fw={600} size="sm" mb="sm">People</Text>
            <ScrollArea>
              <Table miw={720}>
                <Table.Thead><Table.Tr><Table.Th>Person</Table.Th><Table.Th>Pages</Table.Th><Table.Th>Features</Table.Th><Table.Th>Active days</Table.Th><Table.Th>Most opened</Table.Th><Table.Th>Last seen</Table.Th><Table.Th>Last sign-in</Table.Th></Table.Tr></Table.Thead>
                <Table.Tbody>
                  {data.users.map((u) => (
                    <Table.Tr key={u.email}>
                      <Table.Td><Text size="sm">{u.name}</Text>{u.name !== u.email && <Text size="xs" c="dimmed">{u.email}</Text>}</Table.Td>
                      <Table.Td>{u.views}</Table.Td><Table.Td>{u.actions}</Table.Td><Table.Td>{u.active_days}</Table.Td>
                      <Table.Td>{PAGE_NAMES[u.top_page] || u.top_page || '—'}</Table.Td>
                      <Table.Td>{when(u.last_seen)}</Table.Td><Table.Td>{when(u.last_login)}</Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </ScrollArea>
          </Paper>
        </>
      )}
    </Stack>
  )
}
