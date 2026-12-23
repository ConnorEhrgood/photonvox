# 911 when the carrier's trunk is dead: what we know, and a second way out

Written 2026-12-22 for the December audit, VOX-B-2 (High). **Status: part 1 is built; vox-agent 0.7.0 is on staging and the probe was tried there on 2026-12-23
(beside a stand-in trunk, taken away again); part 2 is a design with open questions; part 3 is a draft for Connor.** Nothing here has been run on the live engine. Never dial 911 to test any of it.

**The problem.** Hickory's 911 leaves through one trunk, HTC's, and there is no second. When HTC's switch or the path to it stops answering, every
outside call fails, 911 too, and nobody is told: the trunk signs in by address, so FreeSWITCH never asks HTC anything and calls the trunk UP for
ever. Hickory makes one or two outside calls a day, so the other sign (three failed calls in a row) can take days.

## 1. Knowing it: a true state for the trunk

**Not the way the audit proposed.** FreeSWITCH can ask a trunk every so often whether it is there (`ping`, a SIP OPTIONS). Read in FreeSWITCH 1.11.1's
own code on 2026-12-22: when that question goes unanswered it marks the gateway DOWN, and then **refuses every call through it by itself**, 911
included, without trying (`mod_sofia.c`: "Gateway is down!"). A carrier that takes calls but does not answer OPTIONS, or answers them a little too late,
would lose us 911 that works today. **Confirmed on staging on 2026-12-23:** 35 seconds after a ping went unanswered every call on that trunk was refused, not one was tried, while the
same trunk without a ping went on carrying calls. **Never set `ping` on a trunk that carries 911.** `scripts/staging-check.sh`, `engine/live/a1-check.sh`,
`apps-profile.sh verify`, `gateway-probe.sh check` and `switch-precheck.sh` fail on one. That goes for Telnyx too, and for the gateways PhotonVox makes itself
(`api/app/engine/upstreams.py`).

Instead, a **probe**: a second gateway to the same place, on the same SIP profile, from the same address and port, with ping on, that no dial plan names.
It can go DOWN without stopping a call.

| Piece | What | State |
|---|---|---|
| `engine/live/gateway-probe.sh check\|apply\|undo <gateway name>` | writes the probe beside a trunk (one row, a rescan of that profile), says whether the carrier answers, takes it away | built, tested against fakes |
| vox-agent 0.7.0 | each gateway in `status` and `live` gains `reach` (`up`, `down`, `not_checked`) and `checked_by` (`registration`, `ping`, `probe`, null). The probe itself is not listed | built, tested |
| The monitor and the dashboard (`api/app/monitor/rules.py`, `api/app/dashboard.py`) | `down` counts as down, in two reads in a row: staff see "The carrier gateway … is down (NO ANSWER)", and every organization on it gets the "911 calls will not go through" notice it already had. An older agent changes nothing | built, tested |
| The words, when nobody asks (`not_checked`, or an older agent and the state NOREG) | the customer's dashboard says "Calls in and out are working" only when a call went through in the last day or the carrier answers (branch `audit/vox-web`, same release). The Platform page still shows staff no difference between "answers" and "nobody asks" | **staff's half not built** |

**Order:** the agent and the monitor may be deployed in either order (the fields are new, and both sides do without them). The probe goes last, because an
older agent would list it as one more trunk, called UP. Staging first: a probe on `sipp-upstream` with the SIPp stand-in running (`the carrier ANSWERS`), stopped
(DOWN within about 3 minutes, while a call through the real gateway still goes out when SIPp takes INVITE and not OPTIONS), and an inbound call from
the stand-in still answered: read in 1.11.1's and 1.11.5's `sofia.c`, FreeSWITCH matches a call coming in to a gateway only by a `gw` mark that
a registering gateway's address carries, never by the carrier's address, so two gateways to one address are no trouble; the call proves it.

**Seen on staging on 2026-12-23,** with a stand-in trunk on the engine itself: calls out and in went through with the probe UP, DOWN and taken away in the middle of a call, and all 20 calls out placed while
it was going DOWN, was DOWN or came back reached the trunk. With the trunk gone altogether each call was still tried (and failed after 8 s), never refused. The probe is DOWN 44 s after the carrier falls silent when it had answered once, 3 min 6 s when it had
answered three times or more, and was UP again 10 s after the carrier was back. A refusal (403) counts as an answer. After an engine restart it says nothing for about a minute.

**Before the live one:** HTC has said yes to question 1 below. A switch that takes a question every 30 seconds from our address for an attack could block
the address, and with it the one trunk that carries 911. And run `chat-off-kit/backup.sh` (ENGINE-CHAT-OFF.md, step 2): `other differences: 0`, because
the rescan also loads whatever else somebody changed for that profile in FusionPBX's pages. Then, with Connor's go, on CT 600:
```bash
CT600() { ssh py "pct exec 600 -- bash -c $(printf %q "$1")"; }          # each command needs Connor's go
CT600 'bash /root/photon-changes/gateway-probe.sh check htc'                                     # read only
CT600 'bash /root/photon-changes/gateway-probe.sh apply htc --target <hostname>'                 # then an inbound and an outbound call, both HTC
```
If HTC never answers (`does NOT answer the question` while calls work), **take the probe away the same minute**: with it, the church is told that 911 will
not go through. Then ask HTC again (question 1). Until then the trunk honestly reads "not checked".

## 2. The second way out (design, not decided)

**What it would do:** the emergency route tries HTC, and when HTC does not take the call within a few seconds, tries Telnyx, which is on the same engine.
The caller hears nothing of it but a short wait.

- **The dial plan can do it already.** A route's plan carries a list of gateways, tried in order (`fusionpbx.py` `route`). The emergency route's list has one
  entry (`compile.py`, `emergency_gateway`). It would get a second, `emergency_backup_gateway`, only for a site whose emergency number passes the check below.
- **The wait is the hard part.** An INVITE nobody answers fails after 32 seconds, far too long. HTC's leg needs a limit of its own:
  `leg_progress_timeout`, the seconds until the carrier says *anything* (ringing or progress). Proposed: 6. Too short, and a call HTC was about to connect is
  dropped and made again elsewhere. Measure it first, on ordinary calls, over a week.
- **When it may move on:** no answer at all, the gateway down, a 5xx, "no route". Never after ringing or progress: then the call is on its way to somebody.
- **The number and address must be right at Telnyx too.** A 911 call from a number Telnyx has no address for goes to a national call center that asks where
  you are, and costs about $100. So the backup is allowed only when the site's emergency number is **registered at Telnyx for 911, at the same address as at
  HTC**, checked at every publish and every day, as Telnyx's own numbers are (`_e911_reason`). Hickory has two such callback numbers, both HTC's.
- **It must not hide the failure.** A 911 call that went out the second way is told to Photon staff at once, besides the notice every 911 call makes.
- **What it does not help with:** the engine, its host, the building's internet or its power being down. Nothing on the engine can. For that: part 3, or
  a cellular line at the church (an adapter with a SIM that a desk phone or the elevator phone falls back to), which survives all four. Worth pricing for
  every customer, not only Hickory.
- **Proof before it carries anyone:** on staging with SIPp in both roles and the number 933's *stand-in* only; then 933 through each carrier separately with
  Connor there, once both carriers have confirmed 933. Never 911.

**Recommendation:** ask the questions below now. If Telnyx can register Hickory's two numbers for 911 only, build it. If it can't, don't: a 911 call with the
wrong address is worse than a fast failure that says "use a cell phone". Then ask HTC for a second address of theirs (question 4) and price the cellular line.

### Questions for HTC (they fit item 47's conversation)
1. Does your switch answer SIP OPTIONS from our trunk's address? May we send one every 30 seconds?
2. May we test with **933**, and does it read back the number and the address you have for it? If not, how do you want 911 records tested?
3. When a 911 call carries a privacy mark (`Privacy: id`, somebody dialed \*67 first), do you still send the number and address to the 911 center?
4. Is there a second address or switch we can send calls to when the first does not answer? For 911 alone too?
5. If your trunk to us is down, what happens to calls *to* Hickory's numbers? Can you forward the main number to a cell phone then, and who do we call?
6. The two callback numbers' 911 records: may the same numbers also be registered for 911 with another carrier, as a backup, at the same address?

### Questions for Telnyx
1. Can you register 911 (E911) for a number that is **not** on Telnyx (Hickory's two are HTC's), for 911 calls only? What does it cost, and what do you need
   from the owner of the numbers?
2. What happens to a 911 call from such a number *before* it is registered: is it refused, or sent to a call center, and what is the fee today?
3. Our balance is prepaid. Is a 911 call let through when the balance is zero or negative? And when the outbound profile's daily spend limit is reached?
4. Do your signaling addresses answer SIP OPTIONS? May we send one every 30 seconds?
5. For a call that arrives with `Privacy: id`, is the caller's number still used for 911?

## 3. Until then: the card at the church

Draft for Connor. Not legal wording, and nobody has approved it. One beside each phone people would reach for, and one in the elevator.

> **In an emergency, dial 911 from any phone here.**
> If the desk phone is silent, says "calling is not possible", or nothing happens within 10 seconds: **hang up and dial 911 from a cell phone.**
> Tell them the address: *(the building's street address, floor and room)*
> Then tell the office. Phone problems: *(Photon's number, reachable from a cell phone)*

With it, and more useful than any of the above on the day the engine dies: **HTC forwards Hickory's main number to a cell phone on request**, agreed now and
written down (question 5).
