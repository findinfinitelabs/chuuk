import type { ReactNode } from 'react'
import { Box, Text } from '@mantine/core'
import styles from './analysis.module.css'

/** One of the lines under a sentence: a small label, then the text. */
export function ReadingLine({ label, tone, children }: { label: string; tone: 'gloss' | 'literal'; children: ReactNode }) {
  return (
    <Box className={styles.reading} style={{ borderLeft: `3px solid var(--mantine-color-${tone === 'gloss' ? 'gray-4' : 'violet-3'})` }}>
      <Text size="10px" fw={700} c="dimmed" tt="uppercase" mb={4} style={{ letterSpacing: 0.6 }}>{label}</Text>
      <Text component="div" size="sm" className={styles.readingText} fs={tone === 'gloss' ? 'italic' : undefined} c={tone === 'gloss' ? 'dimmed' : undefined}>{children}</Text>
    </Box>
  )
}
