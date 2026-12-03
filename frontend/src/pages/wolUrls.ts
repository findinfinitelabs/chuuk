// The Chuukese and English editions of a wol.jw.org page differ only in the
// language part of the address, so one can be worked out from the other
// without contacting the site.

export type Lang = 'chk' | 'en'

const EDITIONS: Record<Lang, { library: string; bible: string }> = {
  chk: { library: 'r303/lp-te', bible: 'nwt' },
  en: { library: 'r1/lp-e', bible: 'nwtsty' },
}

/** The language-neutral part of an article or Bible chapter address. */
function pageKey(address: string, lang: Lang): string | null {
  let url: URL
  try { url = new URL(address.trim()) } catch { return null }
  if (url.hostname !== 'wol.jw.org' || !url.pathname.startsWith(`/${lang}/wol/`)) return null
  const doc = url.pathname.match(/\/wol\/d\/[^/]+\/[^/]+\/(\d{5,})/)
  if (doc) return `d/${doc[1]}`
  const chapter = url.pathname.match(/\/wol\/b\/[^/]+\/[^/]+\/[^/]+\/(\d+)\/(\d+)/)
  return chapter ? `b/${chapter[1]}/${chapter[2]}` : null
}

/**
 * The address in the other language to offer for `address`, or null when there
 * is nothing to offer: the address is not an article or chapter, or `current`
 * already points at the matching page.
 */
export function suggestCounterpart(address: string, from: Lang, current: string): string | null {
  const key = pageKey(address, from)
  if (!key) return null
  const to: Lang = from === 'chk' ? 'en' : 'chk'
  if (pageKey(current, to) === key) return null
  const [kind, ...rest] = key.split('/')
  const { library, bible } = EDITIONS[to]
  const page = kind === 'd' ? rest[0] : `${bible}/${rest.join('/')}`
  return `https://wol.jw.org/${to}/wol/${kind}/${library}/${page}`
}
