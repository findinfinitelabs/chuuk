/**
 * The player's standing in the Translation Game: how many of the words they
 * linked count, how far that is toward the next reward, and which rewards
 * they have reached. A word counts when the player is a translator or native
 * speaker, or when one has made the same link; the rest wait.
 */
import { useEffect, useState } from 'react'
import { Badge, Group, Paper, Progress, Text } from '@mantine/core'
import { IconGift } from '@tabler/icons-react'
import axios from 'axios'

interface Reward { words: number; amount: number; label: string; earned: boolean; sent: boolean }
interface Standing { counted: number; waiting: number; trusted: boolean; rewards: Reward[]; next: Reward | null }

const money = (n: number) => `$${Number.isInteger(n) ? n : n.toFixed(2)}`

/** `version` changes whenever the player saves word pairs, to read the count again. */
export default function GameRewards({ version }: { version: number }) {
  const [standing, setStanding] = useState<Standing | null>(null)

  useEffect(() => {
    let live = true
    axios.get('/api/game/rewards')
      .then((res) => { if (live) setStanding(res.data) })
      .catch(() => { /* the game works without the count */ })
    return () => { live = false }
  }, [version])

  if (!standing || standing.rewards.length === 0) return null
  const { counted, waiting, next, rewards, trusted } = standing
  const earned = rewards.filter((r) => r.earned)
  return (
    <Paper withBorder radius="md" p="sm" data-tour="game-rewards" style={{ borderColor: '#B7C3CE', background: '#EDF3F8' }}>
      <Group justify="space-between" gap="xs" wrap="wrap">
        <Group gap={6} wrap="nowrap">
          <IconGift size={18} color="#376B9A" />
          <Text size="sm" fw={700} c="#293241">
            {counted.toLocaleString()} verified {counted === 1 ? 'word' : 'words'}
          </Text>
          {waiting > 0 && <Text size="xs" c="dimmed">· {waiting.toLocaleString()} waiting for a translator to confirm</Text>}
        </Group>
        <Text size="sm" c="#293241">
          {next
            ? `${(next.words - counted).toLocaleString()} more for a ${money(next.amount)} ${next.label}`
            : 'You have reached every reward'}
        </Text>
      </Group>
      {next && (
        <Progress
          value={Math.min((counted / next.words) * 100, 100)} mt={8} size="md" radius="xl" color="#376B9A"
          aria-label={`${counted} of ${next.words} words toward a ${money(next.amount)} ${next.label}`}
        />
      )}
      {earned.length > 0 && (
        <Group gap={6} mt={8}>
          {earned.map((r) => (
            <Badge key={r.words} variant={r.sent ? 'light' : 'filled'} color="blue">
              {money(r.amount)} {r.label} · {r.sent ? 'sent' : 'earned, on its way'}
            </Badge>
          ))}
        </Group>
      )}
      <Text size="xs" c="dimmed" mt={6}>
        {trusted
          ? 'Each Chuukese word you link to its English in a confirmed match counts once.'
          : 'Each Chuukese word you link to its English in a confirmed match is yours once. It counts when a translator or native speaker has made the same link.'}
      </Text>
    </Paper>
  )
}
