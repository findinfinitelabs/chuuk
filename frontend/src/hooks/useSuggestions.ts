import { useCallback, useEffect, useRef, useState } from 'react'
import axios from 'axios'

export interface Suggestion {
  chuukese: string
  english: string
  grammar: string
  type: string
}

/** Dictionary words and phrases to offer while someone types. Waits for a short
 *  pause, and drops an answer that arrives after newer typing or `clear`. */
export function useSuggestions() {
  const [suggestions, setSuggestions] = useState<Suggestion[]>([])
  const timer = useRef<number | undefined>(undefined)
  const latest = useRef(0)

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
        const { data } = await axios.get('/api/database/suggest', { params: { q: text } })
        if (mine === latest.current) setSuggestions(data.suggestions || [])
      } catch {
        // searching still works without suggestions
        if (mine === latest.current) setSuggestions([])
      }
    }, 200)
  }, [])

  useEffect(() => () => {
    window.clearTimeout(timer.current)
    latest.current += 1
  }, [])

  return { suggestions, suggest, clear }
}
