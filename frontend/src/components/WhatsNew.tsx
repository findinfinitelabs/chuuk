/**
 * WhatsNew.tsx
 * Purpose: the window that opens first after a release. For each change it
 * names the page, says how it works and gives an example with steps to try.
 * The text comes from the features of each entry in src/data/releases.json.
 * The last version seen is kept in this browser, so it opens once per
 * release on each device; Release Notes can open it again.
 */

import { useEffect, useState } from 'react'
import { Badge, Button, Group, List, Modal, Stack, Text, Title } from '@mantine/core'
import { useMediaQuery } from '@mantine/hooks'
import { IconArrowRight, IconBulb } from '@tabler/icons-react'
import { useNavigate } from 'react-router-dom'
import { CURRENT_VERSION, RELEASES } from '../pages/ReleaseNotes'
import type { Release } from '../pages/ReleaseNotes'
import styles from './WhatsNew.module.css'

const SEEN_KEY = 'whatsNewSeen'
/** With nothing remembered (first visit on this device), show this many releases at most. */
const FIRST_TIME = 2

/** 1 if a is the newer version, -1 if older, 0 if the same. */
export function compareVersions(a: string, b: string): number {
  const x = a.split('.').map(Number), y = b.split('.').map(Number)
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    const d = (x[i] || 0) - (y[i] || 0)
    if (d) return d > 0 ? 1 : -1
  }
  return 0
}

/** The releases a person has not been shown yet, newest first; only those that explain their changes. */
export function unseenReleases(seen: string | null, releases: Release[] = RELEASES): Release[] {
  const explained = releases.filter((r) => r.features?.length)
  return seen ? explained.filter((r) => compareVersions(r.version, seen) > 0) : explained.slice(0, FIRST_TIME)
}

function readSeen(): string | null {
  try { return window.localStorage.getItem(SEEN_KEY) } catch { return null }
}

function writeSeen() {
  try { window.localStorage.setItem(SEEN_KEY, CURRENT_VERSION) } catch { /* private window: it will show again */ }
}

interface Props { opened: boolean; onClose: () => void; releases: Release[] }

/** The window itself: one block per change, grouped by release. */
export function WhatsNewModal({ opened, onClose, releases }: Props) {
  const navigate = useNavigate()
  const phone = useMediaQuery('(max-width: 600px)')
  const open = (path: string) => { onClose(); navigate(path) }

  return (
    <Modal opened={opened} onClose={onClose} size="lg" fullScreen={phone} centered
      title={<Text fw={700} size="lg">What's new</Text>}>
      <Stack gap="lg">
        {releases.map((r) => (
          <section key={r.version}>
            <Group gap="xs" align="baseline" mb="xs">
              <Badge variant="light">Version {r.version}</Badge>
              {r.title && <Text size="sm" c="gray.7" style={{ flex: 1, minWidth: 200 }}>{r.title}</Text>}
            </Group>
            <Stack gap="sm">
              {(r.features || []).map((f, i) => (
                <div key={i} className={styles.feature}>
                  <Text size="xs" fw={700} tt="uppercase" c="gray.7">{f.page}</Text>
                  <Title order={4} mt={2}>{f.title}</Title>
                  <Text size="sm" mt={6}><b>How it works.</b> {f.how}</Text>
                  <div className={styles.example}>
                    <Text size="sm" fw={700}><IconBulb size={16} className={styles.bulb} /> Try it</Text>
                    <Text size="sm" mt={2}>{f.example.goal}</Text>
                    <List type="ordered" size="sm" spacing={2} mt={6}>
                      {f.example.steps.map((s, n) => <List.Item key={n}>{s}</List.Item>)}
                    </List>
                  </div>
                  {f.path && (
                    <Button size="xs" variant="light" mt="sm" rightSection={<IconArrowRight size={14} />} onClick={() => open(f.path)}>
                      Open {f.page === 'Every page' ? 'Release Notes' : f.page}
                    </Button>
                  )}
                </div>
              ))}
            </Stack>
          </section>
        ))}
        <Group justify="flex-end">
          <Button onClick={onClose}>Got it</Button>
        </Group>
      </Stack>
    </Modal>
  )
}

/** Opens the window once after a release, before anything else on the page. */
export default function WhatsNewOnUpdate() {
  const [releases, setReleases] = useState<Release[]>([])

  useEffect(() => {
    const seen = readSeen()
    if (seen === CURRENT_VERSION) return
    const fresh = unseenReleases(seen)
    if (fresh.length) setReleases(fresh)
    else writeSeen()
  }, [])

  const close = () => { writeSeen(); setReleases([]) }
  return <WhatsNewModal opened={releases.length > 0} onClose={close} releases={releases} />
}
