/**
 * Admin view of the Translation Game rewards: the thresholds, who has
 * reached what, and a mark for each reward once it has been sent. Cards are
 * sent by the admin outside this site; nothing here sends anything.
 */
import { useCallback, useEffect, useState } from 'react'
import { ActionIcon, Badge, Button, Group, NumberInput, Paper, Stack, Table, Text, TextInput, Title, Tooltip } from '@mantine/core'
import { IconCheck, IconPlus, IconTrash } from '@tabler/icons-react'
import axios from 'axios'

interface Tier { words: number; amount: number; label: string }
interface Reward extends Tier { earned: boolean; sent: boolean; sent_at: string | null }
interface Person { email: string; name: string; trusted: boolean; counted: number; waiting: number; rewards: Reward[] }

const money = (n: number) => `$${Number.isInteger(n) ? n : n.toFixed(2)}`

function message(e: unknown, fallback: string): string {
  return axios.isAxiosError(e) ? e.response?.data?.error || fallback : fallback
}

/** `version` changes when a translator mark is switched on the Users table above. */
export default function RewardsAdmin({ version }: { version: number }) {
  const [people, setPeople] = useState<Person[]>([])
  const [tiers, setTiers] = useState<Tier[]>([])
  const [note, setNote] = useState('')
  const [saving, setSaving] = useState(false)

  const load = useCallback(async () => {
    try {
      const res = await axios.get('/api/admin/rewards')
      setPeople(res.data.people || [])
      setTiers(res.data.tiers || [])
    } catch (e) {
      setNote(message(e, 'Could not load the rewards'))
    }
  }, [])

  useEffect(() => { void load() }, [load, version])

  const saveTiers = async () => {
    setSaving(true)
    setNote('')
    try {
      const res = await axios.put('/api/admin/rewards/tiers', { tiers })
      setTiers(res.data.tiers)
      setNote('Rewards saved.')
      await load()
    } catch (e) {
      setNote(message(e, 'Could not save the rewards'))
    } finally {
      setSaving(false)
    }
  }

  const mark = async (email: string, words: number, sent: boolean) => {
    setNote('')
    try {
      await axios.request({ url: '/api/admin/rewards/sent', method: sent ? 'POST' : 'DELETE', data: { email, words } })
      await load()
    } catch (e) {
      setNote(message(e, 'Could not change that reward'))
    }
  }

  const change = (i: number, patch: Partial<Tier>) => setTiers((all) => all.map((t, n) => (n === i ? { ...t, ...patch } : t)))
  const owed = people.flatMap((p) => p.rewards.filter((r) => r.earned && !r.sent).map((r) => ({ p, r })))

  return (
    <Paper shadow="sm" p="md" withBorder mt="lg">
      <Title order={3} mb={4}>Translation Game rewards</Title>
      <Text size="sm" c="dimmed" mb="md">
        People earn a word each time they link a Chuukese word to its English in a confirmed match. Words count for a translator or
        native speaker (the switch in the table above) at once, and for anyone else when such a person has made the same link.
        You send the cards yourself; mark each one here when it has gone.
      </Text>

      <Text fw={700} size="sm" mb={6}>Rewards</Text>
      <Stack gap={6} mb="xs">
        {tiers.map((t, i) => (
          <Group key={i} gap="xs" align="flex-end" wrap="wrap">
            <NumberInput label={i === 0 ? 'Words' : undefined} aria-label="Words" value={t.words} min={1} w={110} onChange={(v) => change(i, { words: Number(v) || 0 })} />
            <NumberInput label={i === 0 ? 'Amount ($)' : undefined} aria-label="Amount in dollars" value={t.amount} min={1} w={110} onChange={(v) => change(i, { amount: Number(v) || 0 })} />
            <TextInput label={i === 0 ? 'What it is' : undefined} aria-label="What it is" value={t.label} w={220} placeholder="gift card" onChange={(e) => change(i, { label: e.currentTarget.value })} />
            <Tooltip label="Remove this reward"><ActionIcon variant="subtle" color="gray" aria-label="Remove this reward" onClick={() => setTiers((all) => all.filter((_, n) => n !== i))}><IconTrash size={16} /></ActionIcon></Tooltip>
          </Group>
        ))}
      </Stack>
      <Group gap="xs" mb="md">
        <Button size="xs" variant="default" leftSection={<IconPlus size={14} />} onClick={() => setTiers((all) => [...all, { words: (all[all.length - 1]?.words || 0) + 500, amount: 10, label: 'gift card' }])}>Add a reward</Button>
        <Button size="xs" onClick={() => void saveTiers()} loading={saving}>Save rewards</Button>
        {note && <Text size="xs" c="dimmed">{note}</Text>}
      </Group>

      <Text fw={700} size="sm" mb={6}>To send{owed.length ? ` (${owed.length})` : ''}</Text>
      {owed.length === 0 ? <Text size="sm" c="dimmed" mb="md">Nobody is waiting for a card.</Text> : (
        <Stack gap={6} mb="md">
          {owed.map(({ p, r }) => (
            <Group key={`${p.email}-${r.words}`} gap="xs" wrap="wrap">
              <Text size="sm"><b>{p.name || p.email}</b> ({p.email}) reached {r.words.toLocaleString()} words: {money(r.amount)} {r.label}</Text>
              <Button size="compact-xs" leftSection={<IconCheck size={12} />} onClick={() => void mark(p.email, r.words, true)}>Mark as sent</Button>
            </Group>
          ))}
        </Stack>
      )}

      <Text fw={700} size="sm" mb={6}>Everyone playing</Text>
      {people.length === 0 ? <Text size="sm" c="dimmed">No words have been linked since rewards began.</Text> : (
        <Table.ScrollContainer minWidth={560}>
          <Table verticalSpacing={6}>
            <Table.Thead>
              <Table.Tr><Table.Th>Person</Table.Th><Table.Th>Verified words</Table.Th><Table.Th>Waiting</Table.Th><Table.Th>Rewards</Table.Th></Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {people.map((p) => (
                <Table.Tr key={p.email}>
                  <Table.Td><Text size="sm">{p.name || p.email}</Text>{p.trusted && <Badge size="xs" variant="light" color="blue">translator / native speaker</Badge>}</Table.Td>
                  <Table.Td>{p.counted.toLocaleString()}</Table.Td>
                  <Table.Td>{p.waiting.toLocaleString()}</Table.Td>
                  <Table.Td>
                    <Group gap={6}>
                      {p.rewards.filter((r) => r.earned).map((r) => (
                        r.sent
                          ? <Tooltip key={r.words} label="Take back the sent mark"><Badge variant="light" color="blue" style={{ cursor: 'pointer' }} onClick={() => void mark(p.email, r.words, false)}>{money(r.amount)} sent</Badge></Tooltip>
                          : <Badge key={r.words} color="blue">{money(r.amount)} to send</Badge>
                      ))}
                      {p.rewards.every((r) => !r.earned) && <Text size="xs" c="dimmed">none yet</Text>}
                    </Group>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
    </Paper>
  )
}
