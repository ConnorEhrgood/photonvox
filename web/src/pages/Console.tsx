import { config } from '../config'
import { TokenPanel } from '../components/TokenPanel'

/** The address PhotonConsole reads (api/app/routes/console.py; contract/console-feed). */
export const feedUrl = () => `${config.apiUrl.replace(/\/+$/, '')}/integrations/console/v1/phone-systems`

/** The PhotonConsole connection (STEP5-PLAN §3.11, WP10): a token with scope `vox:read` that PhotonConsole uses to read this organization's
 *  phone system as the monitor last saw it. Shown once, kept by PhotonVox only as a hash; revoking it disconnects PhotonConsole at once.
 *  PhotonConsole's own side (its PhotonVox source) is Photon's to set up for now (STEP5-PLAN §8, GATE 5), so the page says where the token
 *  goes in those words. */
export function ConsolePage() {
  return (
    <section aria-label="PhotonConsole connection" className="pv-console">
      <h2>PhotonConsole connection</h2>
      <p>PhotonConsole shows this phone system beside the building’s other systems and runs your own alert rules on it. With a token made
        here it reads:</p>
      <ul className="pv-console-reads">
        <li>which extensions and door stations have a phone registered;</li>
        <li>calls in progress, calls in the last 7 days and the month’s busiest moment;</li>
        <li>minutes on each outside line, today and this month;</li>
        <li>each site’s phones offline, and the problems the Dashboard shows.</li>
      </ul>
      <p className="ph-hint">It only reads: it never changes the phone system, and it never sees a caller’s full number or a phone’s address.
        Photon sets up PhotonConsole’s side for now: give the token to Photon support, with this address.</p>
      <p><code className="pv-secret">{feedUrl()}</code></p>
      <TokenPanel kind="console-tokens" label="PhotonConsole"
        revokeWords="Revoke this token? PhotonConsole stops showing this phone system until it is given a new one; the phones keep working." />
    </section>
  )
}
