import { useEffect, useState } from 'react'
import { useAuth } from '../auth/AuthContext'
import type { CallPreview, CallPreviewBody, CallRules } from '../api/types'

/** What the settings in a form would do, asked of the API (nothing is saved): the same resolution the phones are built from, so the sentence under the form is always what the
 *  phones would do. Asked again, a moment after the last change, whenever the form changes; an answer that arrives after a newer question is ignored. `rules` null with
 *  `skip` set (the form has a problem) asks nothing. `failed`: the last question did not get an answer (the form still works, without its sentence).
 *  `check`: the answer for what the form says now, asked at once when it is not here yet (Save waits for it, so a setting the phones would refuse is never saved on a guess);
 *  null when it cannot be had. */
export function useCallPreview(base: string, scope: CallPreviewBody['scope'], key: string | undefined, rules: CallRules | null, voicemail: boolean | undefined, skip: boolean) {
  const { api } = useAuth()
  const [got, setGot] = useState<{ ask: string; preview: CallPreview } | null>(null)
  const [failed, setFailed] = useState(false)
  const ask = JSON.stringify([scope, key, rules, voicemail])
  const body: CallPreviewBody = { scope, ...(key ? { key } : {}), call_rules: rules, ...(voicemail === undefined ? {} : { voicemail }) }
  useEffect(() => {
    if (skip) return
    let current = true
    const t = window.setTimeout(() => {
      api.post<CallPreview>(`${base}/phone-system/call-rules/preview`, body)
        .then((preview) => { if (current) { setGot({ ask, preview }); setFailed(false) } })
        .catch(() => { if (current) setFailed(true) })
    }, got ? 250 : 0)
    return () => { current = false; window.clearTimeout(t) }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, base, ask, skip])
  const fresh = !skip && got?.ask === ask
  const check = async (): Promise<CallPreview | null> => {
    if (fresh && got) return got.preview
    try {
      const preview = await api.post<CallPreview>(`${base}/phone-system/call-rules/preview`, body)
      setGot({ ask, preview })        // kept with the question it answers: a form changed meanwhile does not take it for its own
      setFailed(false)
      return preview
    } catch {
      setFailed(true)
      return null
    }
  }
  return { preview: got?.preview ?? null, /** The answer is for what the form says now (not for an earlier state of it). */ fresh, failed, check }
}
