// Office hours as people here write them ("8am-5pm", "8:00 AM - 12:00 PM, 1pm to 5pm", "08:00-17:00") and as the phone system keeps them ("08:00-17:00", in the site's
// time zone; api/app/document/model.py Hours: a span ends after it starts, and 24:00 is the end of the day). Hours decide who a call reaches, so nothing is guessed:
// "8-5" without AM or PM is not read, and neither are "1:00-5:00" (1:00 in the afternoon is 13:00 on a 24-hour clock) and "1:00 - 5:00 PM", whose start says neither.

const TIME = /^(\d{1,2})(?::(\d{2}))?(am|pm)?$/
const bare = (text: string): string => text.toLowerCase().replace(/\./g, '').replace(/\s+/g, '')
/** How one end is written: with AM or PM, on a 24-hour clock with two digits ("08:00", as the phone system keeps it), or as a word that goes with either; null: it can't be told. */
const style = (t: string): 'ampm' | '24h' | 'word' | null =>
  (t === 'noon' || t === 'midnight' ? 'word' : /[ap]m$/.test(t) ? 'ampm' : /^\d{2}:\d{2}$/.test(t) ? '24h' : null)

/** One end of a span as "HH:MM", or null. `end`: midnight there is the end of the day. */
function time(t: string, end: boolean): string | null {
  if (t === 'noon') return '12:00'
  if (t === 'midnight') return end ? '24:00' : '00:00'
  const m = TIME.exec(t)
  if (!m) return null
  let h = Number(m[1])
  const min = m[2] ?? '00'
  if (Number(min) > 59) return null
  if (m[3]) {
    if (h < 1 || h > 12) return null
    h = (h % 12) + (m[3] === 'pm' ? 12 : 0)
    if (end && h === 0 && min === '00') return '24:00'
  }
  if (h > 24 || (h === 24 && (!end || min !== '00'))) return null
  return `${String(h).padStart(2, '0')}:${min}`
}

/** The open times typed for a day, and whether all of them could be read. */
export function readSpans(text: string): { spans: string[]; bad: boolean } {
  const spans: string[] = []
  let bad = false
  for (const part of text.split(',').map((x) => x.trim()).filter(Boolean)) {
    const ends = part.split(/\s*(?:-|–|\bto\b)\s*/i).map(bare)
    const how = ends.map(style)
    const told = ends.length === 2 && !how.includes(null) && !(how.includes('ampm') && how.includes('24h'))        // both ends the same way: "8:00 - 5:00 PM" leaves the start open
    const from = told ? time(ends[0], false) : null
    const to = told ? time(ends[1], true) : null
    if (from === null || to === null || to <= from) bad = true
    else spans.push(`${from}-${to}`)
  }
  return { spans, bad }
}

const say = (t: string): string => {
  if (t === '24:00' || t === '00:00') return 'midnight'
  if (t === '12:00') return 'noon'
  const [h, m] = t.split(':')
  return `${Number(h) % 12 || 12}:${m} ${Number(h) < 12 ? 'AM' : 'PM'}`
}

/** A kept span in words: "8:00 AM - 5:00 PM". `readSpans` reads it back to the same span. */
export const saySpan = (span: string): string => span.split('-').map(say).join(' - ')
