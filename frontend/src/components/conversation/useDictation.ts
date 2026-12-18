import { useEffect, useRef, useState } from 'react'

// The browser's own speech recognition (Chrome, Edge, Safari). TypeScript has no types for it.
interface Heard { results: ArrayLike<ArrayLike<{ transcript: string }>> }
interface Recognizer {
  lang: string; interimResults: boolean; continuous: boolean
  start: () => void; stop: () => void; abort: () => void
  onresult: ((e: Heard) => void) | null; onend: (() => void) | null; onerror: ((e: { error: string }) => void) | null
}
type RecognizerClass = new () => Recognizer
const speech = () => {
  const w = window as unknown as { SpeechRecognition?: RecognizerClass; webkitSpeechRecognition?: RecognizerClass }
  return w.SpeechRecognition || w.webkitSpeechRecognition
}

const REASONS: Record<string, string> = {
  'not-allowed': 'The microphone is blocked. Allow it for this site in your browser, then try again.',
  'service-not-allowed': 'The microphone is blocked. Allow it for this site in your browser, then try again.',
  'audio-capture': 'No microphone was found.',
  'no-speech': 'Nothing was heard. Try again.',
  network: 'Your browser could not reach its speech service. Try again, or type instead.',
}

/** Spoken English as text. `onText` gets everything heard so far, growing while the person speaks. */
export function useDictation(onText: (text: string) => void) {
  const [listening, setListening] = useState(false)
  const [problem, setProblem] = useState('')
  const current = useRef<Recognizer | null>(null)
  const report = useRef(onText)
  useEffect(() => { report.current = onText })
  useEffect(() => () => current.current?.abort(), [])

  const start = () => {
    const Speech = speech()
    if (!Speech || current.current) return
    const r = new Speech()
    r.lang = 'en-US'; r.interimResults = true; r.continuous = true
    r.onresult = (e) => { if (current.current === r) report.current(Array.from(e.results).map((x) => x[0].transcript.trim()).join(' ').trim()) }
    r.onerror = (e) => { if (e.error !== 'aborted') setProblem(REASONS[e.error] || 'Speech did not work. Type instead.') }
    r.onend = () => { if (current.current === r) { current.current = null; setListening(false) } }
    setProblem('')
    current.current = r
    try { r.start(); setListening(true) } catch { current.current = null; setProblem('Speech did not work. Type instead.') }
  }
  /** Finish listening; the last words still arrive. */
  const stop = () => current.current?.stop()
  /** Drop it: nothing more arrives. */
  const cancel = () => { const r = current.current; current.current = null; setListening(false); r?.abort() }
  return { supported: !!speech(), listening, problem, start, stop, cancel }
}
