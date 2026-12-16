import axios from 'axios'

export interface Translations { claude?: string; google?: string }

/** Translate one way with the site's engines: Claude's answer, else Google's, else ''. */
export async function machineTranslate(text: string, direction: 'en_to_chk' | 'chk_to_en'): Promise<string> {
  const res = await axios.post('/api/translate', { text, direction })
  const t: Translations = res.data?.translations || {}
  return (t.claude || t.google || '').trim()
}
