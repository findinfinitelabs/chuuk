// The guide over a page: the page darkens, one part of it stays lit, and a
// card beside that part says what it is for. Next and Back move through the
// steps; Escape or Skip closes it.
//
// A guide opens by itself the first time a person visits a page in this
// browser, and again whenever they press "How to use this page".

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Button, Group, Portal, Text } from '@mantine/core'
import { TOURS, markTourSeen, tourSeen } from './tours'
import styles from './PageTour.module.css'

interface Box { top: number; left: number; width: number; height: number }

const PAD = 8
const CARD_WIDTH = 360
const GAP = 14
const AUTO_DELAY = 900

/** Where the lit part of the page is, or null when it is not on screen. */
function findBox(target?: string): Box | null {
  if (!target) return null
  const el = document.querySelector<HTMLElement>(`[data-tour="${target}"]`)
  if (!el) return null
  const r = el.getBoundingClientRect()
  if (r.width < 2 || r.height < 2) return null
  // Off screen (a closed menu, or a part still scrolling into view).
  if (r.right <= 0 || r.bottom <= 0 || r.left >= window.innerWidth || r.top >= window.innerHeight) return null
  const top = Math.max(r.top - PAD, 4)
  const left = Math.max(r.left - PAD, 4)
  return {
    top,
    left,
    width: Math.min(r.right + PAD, window.innerWidth - 4) - left,
    height: Math.min(r.bottom + PAD, window.innerHeight - 4) - top,
  }
}

/** The card goes under the lit part when there is room, else above it, else
 *  in the middle of the screen. */
function cardPlace(box: Box | null, cardHeight: number): { top: number; left: number } {
  const vw = window.innerWidth
  const vh = window.innerHeight
  const width = Math.min(CARD_WIDTH, vw - 24)
  if (!box) return { top: Math.max((vh - cardHeight) / 2, 12), left: (vw - width) / 2 }
  const left = Math.min(Math.max(box.left, 12), vw - width - 12)
  const below = box.top + box.height + GAP
  if (below + cardHeight <= vh - 12) return { top: below, left }
  const above = box.top - GAP - cardHeight
  if (above >= 12) return { top: above, left }
  // The lit part fills the screen: sit over its lower edge.
  return { top: Math.max(vh - cardHeight - 12, 12), left }
}

export function PageTour({ path, start }: { path: string; start: boolean }) {
  const tour = TOURS[path]
  // Asked for from the header: open at once (this component is made anew for
  // each page and each press).
  const [step, setStep] = useState<number | null>(() => (tour && start ? 0 : null))
  const [box, setBox] = useState<Box | null>(null)
  const [cardHeight, setCardHeight] = useState(180)
  const cardRef = useRef<HTMLDivElement>(null)
  const open = tour && step !== null
  const current = open ? tour.steps[step] : null
  const target = current?.target

  const close = useCallback(() => {
    markTourSeen(path)
    setStep(null)
  }, [path])

  // First visit to this page in this browser: open by itself, once the page
  // has had a moment to draw, and not on top of another dialog (What's New).
  useEffect(() => {
    if (!tour || start || tourSeen(path)) return
    const timer = window.setTimeout(() => {
      if (document.querySelector('[role="dialog"][aria-modal="true"]')) return
      setStep((s) => (s === null ? 0 : s))
    }, AUTO_DELAY)
    return () => window.clearTimeout(timer)
  }, [tour, start, path])

  // Once opened, the guide does not open by itself again on this page.
  useEffect(() => { if (open) markTourSeen(path) }, [open, path])

  // Bring the part into view, then keep the light on it while the page
  // settles, scrolls or is resized.
  useEffect(() => {
    if (!open) return
    const el = target ? document.querySelector<HTMLElement>(`[data-tour="${target}"]`) : null
    el?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    const measure = () => setBox(findBox(target))
    const frame = window.requestAnimationFrame(measure)
    const timer = window.setInterval(measure, 250)
    window.addEventListener('resize', measure)
    window.addEventListener('scroll', measure, true)
    return () => {
      window.cancelAnimationFrame(frame)
      window.clearInterval(timer)
      window.removeEventListener('resize', measure)
      window.removeEventListener('scroll', measure, true)
    }
  }, [open, target, step])

  useLayoutEffect(() => {
    const h = cardRef.current?.offsetHeight
    if (h && Math.abs(h - cardHeight) > 1) setCardHeight(h) // eslint-disable-line react-hooks/set-state-in-effect
  }, [step, box, cardHeight])

  const last = open ? step === tour.steps.length - 1 : false
  const next = useCallback(() => {
    if (!tour) return
    setStep((s) => (s === null ? s : s + 1 < tour.steps.length ? s + 1 : null))
  }, [tour])
  const back = useCallback(() => setStep((s) => (s === null ? s : Math.max(s - 1, 0))), [])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') close()
      else if (e.key === 'ArrowRight') { if (last) close(); else next() }
      else if (e.key === 'ArrowLeft') back()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, last, close, next, back])

  useEffect(() => { if (open) cardRef.current?.focus() }, [open, step])

  if (!open || !current) return null
  const place = cardPlace(box, cardHeight)
  return (
    <Portal>
      {/* Catches clicks so the page underneath is not used by accident. */}
      <div className={styles.shield} aria-hidden="true" />
      {box
        ? <div className={styles.spot} style={{ top: box.top, left: box.left, width: box.width, height: box.height }} aria-hidden="true" />
        : <div className={styles.dim} aria-hidden="true" />}
      <div
        ref={cardRef}
        className={styles.card}
        style={{ top: place.top, left: place.left }}
        role="dialog"
        aria-modal="true"
        aria-label={`How to use ${tour.page}: ${current.title}`}
        tabIndex={-1}
      >
        <Text className={styles.count}>{tour.page} · {step + 1} of {tour.steps.length}</Text>
        <Text className={styles.title}>{current.title}</Text>
        <Text className={styles.body}>{current.body}</Text>
        <Group justify="space-between" mt="md" gap="xs" wrap="nowrap">
          <Button size="xs" variant="subtle" color="gray" onClick={close}>{last ? 'Close' : 'Skip'}</Button>
          <Group gap="xs" wrap="nowrap">
            {step > 0 && <Button size="xs" variant="default" onClick={back}>Back</Button>}
            <Button size="xs" onClick={last ? close : next}>{last ? 'Done' : 'Next'}</Button>
          </Group>
        </Group>
      </div>
    </Portal>
  )
}
