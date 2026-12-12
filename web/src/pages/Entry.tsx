import { TokenPanel } from '../components/TokenPanel'

/** The PhotonEntry connection (photonaccess docs/VOX.md): a token PhotonEntry uses to read this organization's door stations (with their SIP
 *  accounts) and who answered a door's call. Shown once, kept by PhotonVox only as a hash; revoking it disconnects PhotonEntry at once. */
export function EntryPage() {
  return (
    <section aria-label="PhotonEntry connection">
      <h2>PhotonEntry connection</h2>
      <p>PhotonEntry reads this organization’s doors (Call flows → Doors) to set up their intercoms, and asks who answered a door’s call so its
        log can say who opened the door. Make a token here and paste it into PhotonEntry (Settings → PhotonVox).</p>
      <TokenPanel kind="entry-tokens" label="PhotonEntry"
        revokeWords="Revoke this token? PhotonEntry stops reading the doors until it is given a new one; the intercoms keep working." />
    </section>
  )
}
