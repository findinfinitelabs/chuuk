import { useCallback, useEffect, useRef, useState } from 'react'
import { Group, Text, type AutocompleteProps } from '@mantine/core'
import axios from 'axios'

interface Suggestion {
  chuukese: string
  english: string
  grammar: string
  type: string
}

/** Dictionary words and phrases offered while someone types in a search box.
 *  Spread `inputProps` on an Autocomplete. `onText` gets typed text, `onPick` the
 *  word chosen and its English. Waits for a short pause, and drops an answer that arrives after
 *  newer typing or `clear`. `url` chooses what is offered (all entries, or verbs only). */
export function useSuggestions(onText: (text: string) => void, onPick: (word: string, english: string) => void, url = '/api/database/suggest') {
  const [suggestions, setSuggestions] = useState<Suggestion[]>([])
  const timer = useRef<number | undefined>(undefined)
  const latest = useRef(0)
  const picked = useRef(false)

  const clear = useCallback(() => {
    window.clearTimeout(timer.current)
    latest.current += 1
    setSuggestions([])
  }, [])

  const suggest = useCallback((text: string) => {
    window.clearTimeout(timer.current)
    const mine = ++latest.current
    if (text.trim().length < 2) {
      setSuggestions([])
      return
    }
    timer.current = window.setTimeout(async () => {
      try {
        const { data } = await axios.get(url, { params: { q: text } })
        if (mine === latest.current) setSuggestions(data.suggestions || [])
      } catch {
        // searching still works without suggestions
        if (mine === latest.current) setSuggestions([])
      }
    }, 200)
  }, [url])

  useEffect(() => () => {
    window.clearTimeout(timer.current)
    latest.current += 1
  }, [])

  const type = (text: string) => {
    onText(text)
    suggest(text)
  }

  const inputProps: AutocompleteProps = {
    data: suggestions.map(s => s.chuukese),
    filter: ({ options }) => options, // already chosen and ordered by the server
    maxDropdownHeight: 360,
    onChange: (text) => {
      // Autocomplete also reports the option just picked as typed text
      if (picked.current) picked.current = false
      else type(text)
    },
    onOptionSubmit: (word) => {
      picked.current = true
      const english = suggestions.find(x => x.chuukese === word)?.english || ''
      clear()
      onPick(word, english)
    },
    renderOption: ({ option }) => {
      const s = suggestions.find(x => x.chuukese === option.value)
      return (
        <Group justify="space-between" wrap="nowrap" gap="md" w="100%">
          <div style={{ minWidth: 0 }}>
            <Text size="sm" fw={600} truncate>{option.value}</Text>
            <Text size="xs" c="dimmed" truncate>{s?.english}</Text>
          </div>
          <Text size="xs" c="dimmed" style={{ flexShrink: 0 }}>{s?.grammar || s?.type}</Text>
        </Group>
      )
    },
  }

  return { inputProps, type, clear }
}
