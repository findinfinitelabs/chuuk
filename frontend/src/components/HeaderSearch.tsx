import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Autocomplete, Box } from '@mantine/core'
import { IconSearch } from '@tabler/icons-react'
import { useSuggestions } from '../hooks/useSuggestions'

/** The search box in the page header: suggests while typing, and opens the Lookup page. */
export default function HeaderSearch({ className, onFocus }: { className?: string; onFocus?: () => void }) {
  const navigate = useNavigate()
  const [text, setText] = useState('')

  const search = (word: string) => {
    if (!word.trim()) return
    setText('')
    navigate(`/lookup?q=${encodeURIComponent(word.trim())}`)
  }
  const { inputProps, clear } = useSuggestions(setText, search)

  return (
    <Box component="form" visibleFrom="xs" onSubmit={(e: React.FormEvent) => { e.preventDefault(); clear(); search(text) }}>
      <Autocomplete
        {...inputProps}
        aria-label="Search the dictionary"
        placeholder="Search..."
        leftSection={<IconSearch size={16} />}
        value={text}
        onFocus={onFocus}
        className={className}
        comboboxProps={{ width: 340, position: 'bottom-end' }}
        styles={{
          root: { width: 'clamp(120px, 20vw, 250px)' },
          input: { backgroundColor: 'rgba(255, 255, 255, 0.1)', color: 'white', borderColor: 'rgba(255, 255, 255, 0.3)' },
        }}
      />
    </Box>
  )
}
