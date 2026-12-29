# 911 when the carrier's trunk is dead: what we know, and a second way out

Written 2026-12-22 for the December audit, VOX-B-2 (High). **Status: part 1 is built; vox-agent 0.7.0 is on staging and the probe was tried there on 2026-12-23
(beside a stand-in trunk, taken away again); part 2 is built, deployed on 2026-12-27 (per the deploy record) and off everywhere until staff set it for a site; part 3 is a draft, not decided.** Nothing here has been run
on the live engine, and part 2 not on staging either. Never dial 911 to test any of it.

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

## 2. The second way out (built 2026-12-23; off until staff set it for a site)

A 911 call tries the first carrier; when that carrier does not take it, the same call goes out through a second one. **Each carrier is shown a number of its own**,
registered with it for 911 at the site's address. So no carrier has to accept another's number, the 911 center sees the right address either way, and its call
back comes in over the carrier that worked. Any two carriers, in either order. Without a second way out nothing changes: the same rows, byte for byte.

**Setting it up** (Photon staff; nobody else can):
1. Order a number from the second carrier and assign it to the organization (Platform, Number stock). It is used for nothing else.
2. Register it for 911 at the site's 911 address, and wait for "911 ready" (same page).
3. Platform, 911, "Second way out for 911": choose it for the site. A line with a 911 number of its own (an elevator) gets one of its own.
4. Publish. The page then says "Two ways out", and the organization's Sites page shows both.

The number rings what the site's own 911 number rings, at the same hours, by itself: when the office changes one, the other follows. A customer's own changes, a
template or an undo never touch any of it (`app/document/policy.py` `keep_backups`).

**What a publish proves, every time** (`backup_problems` in `app/compiler/compile.py`, `_backup_problems` in `app/document/validate.py`): another carrier than the first; one with an
adapter, and with no reason against it (`no_backup` in `app/carrier/__init__.py`); the number is the organization's, in service, registered, **at the address the site has now**;
it rings the same place as the first; the engine has the gateway. A publish that can't prove it is refused in words. What already runs stays. Between publishes
the worker asks the carrier about each registered number every hour, and staff are told at once when one is lost (`e911_lost`).

### What the call does

The phones that show the number get a route of their own, `photonvox.emergency-<number>` (order 99), right before `photonvox.emergency` (100), which stays as it is and still
takes their calls should the new one not match.

| The first carrier | The call |
|---|---|
| says nothing for 6 seconds (6 to 7 in practice; `EMERGENCY_BACKUP_AFTER_S`). "100 Trying" is nothing: it says only that the request arrived | goes on |
| ends its attempt before anybody was heard, whatever it says: an error (5xx), no route (404), refused (403, 603), blocked (607, 608), busy (486, 600), a redirect (302), a reason of its own, answered in a way we can't hear | goes on at once |
| its gateway is down, missing, or its profile stopped | goes on at once |
| rings (180, 182, "progress"), however long | stays there: up to 5 minutes, then the second carrier is tried |
| rings, and then ends its attempt itself | goes on at once: the ringing has stopped, so nobody is left behind |
| has sent sound (183), and then says that the network failed, refused or was busy | goes on at once |
| has sent sound, and then hangs up (480, 487, "normal clearing") | ends: some 911 trunks never say "answered", so the caller may have talked with the center |
| answered | stays there, whatever comes later |

**The rule behind it:** the call never leaves a center that rings or talks, and never ends with nobody while a carrier is left that has not been asked. The second carrier may say nothing for a minute and
ring for 5; nothing comes after it. The number is never hidden from either. In `app/engine/fusionpbx.py`: `AFTER_SOUND`, `HEARD`, `RING_S`; how it works inside FreeSWITCH: docs/ENGINE.md.

**What is said.** Staff get an email at once: which carrier did not take the call, through which it went, and how it ended; and one more should neither take it
(OPERATIONS.md §14). The customer's 911 alert, the Dashboard and the pane say it without the carriers' names. When the first carrier's gateway is down, only the
phones that have no way left are told that 911 will not go through.

**What it does not help with:** the engine, its host, the building's internet or its power. For that: part 3, or a cellular line at the building (an adapter with a
SIM that a desk phone or the elevator phone falls back to), which survives all four. Worth pricing for every customer.

**Known limits**
- **A recording that "answers":** a carrier that answers the call with a recording ("your account...") has answered it, as far as anybody can tell. The caller hears it and must dial again, and the next call takes the same way.
  Only the test with 933 finds that. Turn the order around when it happens.
- **Two centers:** the second is called only once the first attempt is over or given up. A center that was just picking up at that moment sees a call that hung up, and calls the first number back while the caller talks
  with the second. Nothing on the engine can prevent that moment; the 6 seconds make it rare.
- **A second carrier that is broken makes a slow first one worse:** when the first needs longer than 6 seconds and the second then refuses, the call ends, where with one way it would have got through. So a second way is
  only worth having while its carrier works: its trunk, account and registration are watched, and staff are told.
- A first carrier that is slow but alive ("100 Trying", then nothing for 7 seconds) is given up on, and the call is made again elsewhere. Should it have reached a 911
  center in that moment, the center sees a call that hung up and calls the first number back, which rings the site.
- A first carrier that said nothing at all can't be told to stop (SIP allows CANCEL only after an answer): the engine may send it the same request again for up to 32 seconds.
  If it wakes up in that time it gets the call and, with its first answer, the CANCEL.

### What a carrier's adapter must offer

One entry in `CARRIERS` (`app/carrier/__init__.py`) says what the rest of PhotonVox may know of a carrier; everything else stays in its adapter. To carry 911, first or second:

| | What | Telnyx, as the example |
|---|---|---|
| **911 reach** | takes `911` as dialed, from anywhere in the country, to the center of the *registered address*. In writing: which areas, and that no balance, spend limit or block stops a 911 call | nationwide; the balance question is open |
| **Address registration** | through an API: check an address (and suggest the right spelling), store it, put it on a number, take it off | `validate_address`, `create_address`, `enable_emergency` |
| **Status** | read back per number: is 911 on, *at which address*, still working on it, or failed, with a reason. Reading is free and can be done every hour. Only "active, at exactly this address" counts as registered | `emergency_state`, `is_registered` |
| **A test** | 933, or another number that reads back the number and the address it has, without reaching a person | 933 |
| **Caller ID** | which header it reads (`cid_type`: P-Asserted-Identity, or none for From), that a number of its own is enough, what it does with a number it does not know (refuse, or a call center and a fee), and with `Privacy: id` | `pid`; about $100 for an unregistered one |
| **Numbers** | order, find, hold, give back; each number's state; port in and out with a date | `order`, `find_number`, `release` |
| **The trunk** | signs in by address, from **two** engines; a ringing or an error within a few seconds; calls to a number go to the engine that is up | an IP connection |
| **Its account** | key refused, balance low: readable, so staff hear of it before a call does | `balance` |

What is still Telnyx's alone and has to be opened for a second one: the rules `provider in ('telnyx')` in the database (0024), `app/carrier/service.py` and `sweep.py` (they name one provider), and the
Number stock and Upstreams pages. The compiler, the route, the monitor and the 911 pages already take any carrier in the list.

**Hickory Telephone is in the list as nobody's second way** (`no_backup`): a local telephone company hands 911 to the center of its own area. For a site elsewhere that is the wrong
center. It stays so until HTC has said in writing which areas its 911 reaches. As the *first* way for Hickory's own building it is what it always was.

### Two engines (main and standby)

- **One document, one route.** The route names carriers, never an engine: each engine has gateways of its own under the same keys, and the rows differ only in those ids
  (`test_the_same_plan_on_a_second_engine_...`). A standby that lacks one of the two gateways is refused at the publish, not found out on the day.
- **Registration belongs to the number, not to the engine.** Nothing is registered again when the standby takes over.
- **Both carriers must know both engines' addresses** beforehand, and send a call to either number to the engine that has the phones. A 911 center's call back is such a call.
- **The two failures are different.** A second carrier does not help while the phones still look for the main engine: that is the phones' own failover (how fast they register with
  the standby). Test each alone, then both: main engine off *and* first carrier off.
- Put the two carriers' trunks on different SIP profiles (as on the live engine). Then the monitor sees at once which way a call went; on one profile it learns it from the call
  record, up to a minute after the call.
- PhotonVox publishes to one engine per phone system today. A standby needs its own copy of what was published and its own checks. Not built.

### When a number moves from one carrier to the other

A port has one bad moment: the old carrier may drop the number's 911 record hours before or after the new one has it. **So no 911 call may depend on that number
while it moves.** The site already has a second number at the new carrier; for those days it goes first:

1. **Weeks before:** second way out set and published, as above (old carrier first, new carrier second).
2. **The day before the port:** Platform, 911, "Change", **the new carrier first**, publish, test (933). From now on 911 shows the second way's number, registered at the same address.
   The port may happen at any minute.
3. **The number has moved:** calls to it arrive over the new carrier (check with a call). Record the number as the new carrier's, register it for 911 there, wait for "ready".
4. **Then the phone system itself moves** (`set-routing`). The publish is refused while 911's second way is the same carrier as the first, and says so: choose a number of another
   carrier, or take the second way out. Publish, test (933).
5. Keep the old second number for a month: a 911 center may still call it back. It rings the site as long as it is on the Numbers page.

**After step 4 there is one way out again.** The first way is then Telnyx, and Hickory Telephone can't be the second: PhotonVox can't read whether a number is still registered there. A second way after the move needs a
third carrier with an adapter, or a decision that Hickory Telephone may be it for a building in its own area, on its word. That belongs into the decision to move the numbers.

**Missing for step 3:** Number stock says that a number's carrier never changes. "This number was ported" has to be built before Hickory's numbers move.
**Without step 2,** from the moment of the port until step 4, 911 goes out through the old carrier with a number it no longer has. It may refuse the call (then the second way takes it), or
send it to a center with no address.

### The staging plan (stand-ins only)

**The calls (step 4) passed on staging on 2026-12-24:** 21 of 21 cases, with FreeSWITCH 1.11.5, FusionPBX's own dial plans and directory, and the route as the builder writes it (`--route`), called by extension 201 of a1.vox.test.
Besides them: `*67` before the number (neither carrier told to hide it), an 8 or a 9 before it, and the phone's own call transferred to it: both carriers, each with its own number. The call records name the carrier tried
last and how the call ended, as the monitor reads them. Staging was as before afterward, row for row. **Still to do there:** the rows as a publish writes them, the emails, the app (steps 1 to 3 and 5 to 7).

SIPp plays the phone and both carriers. 911, 933 and the N11 numbers are never dialed, not even there: `engine/staging/second_way.py` calls a copy of the published route in which 75501 stands
where 911 stood, and refuses to start when any 911 number is left in it.

1. LXC 800 with at least 5 GB free; `scripts/sipp.sh build` is not needed. Staging as `docs/ENGINE.md` says, vox-agent 0.7.0. Run `engine/staging/dashboard-grants.sql` (two more columns of the
   call records).
2. The dev stack from this branch. In its database, by hand: a Telnyx number for the test organization, `active` and `registered` with the hash of the test site's address
   (no Telnyx connection there, so nobody asks Telnyx anything), and `manage set-own-gateway <staging> telnyx <the id of a gateway other than the first>`: the `sipp-upstream` on port 5070.
3. Platform, 911: set it, publish. Expect: every check ok, `manage drift` empty, `manage check-911` empty.
4. `engine/staging/second_way.py staging a1.vox.test 101`: 21 cases (answers, rings 9 and 70 seconds, silent, "100 Trying" only, 503, 500, 404, 480, 488, busy, declined, forbidden, 503 with a reason of its own, a
   redirect, rang then 503 or 480, progress then 503, sound then 503, sound then hung up, both fail). It makes two gateways of its own for them on ports 5085 and 5086 (on 5071 the demo's carrier answers all day) and calls from the demo's phone network. It checks which carrier got the call, after how many seconds, with which number, and takes its route away again.
5. By hand: the first gateway stopped (`sofia profile external killgw <id>`), then case `answers` with the roles seen the other way around; the PhotonVox app as the caller; a transfer
   to 75501; `*67` before it.
6. A call record with the second gateway written as a row (never a call) for extension 101: staff's email within a minute, the Dashboard, the pane.
7. The order turned around, published, cases `answers` and `503` again. Then the second way taken out, published: `manage drift` empty, the route gone.

**Done already, without a network:** first 16 cases against FreeSWITCH 1.11.5 (the pinned build), then, in the review of 2026-12-24, more than 50 against 1.11.1 (the live engine's version), in a container that
has nothing but its loopback, with the published route's own text and both carriers played by SIPp. The review changed the rule above: with a list of causes that move on, 15 ways of refusing a call ended it with nobody.
Seen there besides:
- A carrier that says nothing is given up on after 6.3 seconds; "100 Trying" makes no difference. A 503 moves the call on within 0.04 seconds.
- Ringing after 5.6 seconds and an answer 3 seconds later: the call stays with the first carrier.
- The caller hangs up while the first carrier is silent: it gets a CANCEL, and the second hears nothing of the call.
- `*67` first: neither carrier is told to hide the number.
- The first gateway deleted, or its whole SIP profile stopped: straight out the second way.
- A carrier that was silent and wakes up later gets the call once more and, right after its first answer, the CANCEL.

What the runner can't show, and staging must: FusionPBX's own dial plans and directory around the route, the rows as `publish` writes them, the call records and the emails.

### The evening at Hickory (with Connor; each step needs his go)

**Before:** staging done; the 911 evening of the December release done (DEPLOY.md), so the first route is the new one; HTC and Telnyx have each confirmed 933; a Telnyx number ordered (it costs
money, so it needs the owner's go), assigned to Hickory, registered at the church's address, "911 ready"; a second one for the elevator. Somebody at the church with a cell phone. How long HTC takes to say anything
is measured from a week of ordinary calls.

1. Read only: `manage drift $HUEPC` empty, `manage check-911 $HUEPC` empty, `gateway-probe.sh check` for both trunks.
2. **Each carrier alone, before anything is set, each from the engine with a capture:** a call to **933** through HTC showing the church's number, and one through Telnyx showing the Telnyx number. Connor
   listens: the right number, the church's address. If one is wrong, stop here; nothing has changed.
3. A call from Connor's cell phone to the Telnyx number: before the publish nobody answers it.
4. Platform, 911: set both lines. `manage protect $HUEPC 101` (dry run): it adds two routes, their details, two inbound numbers, and changes nothing else.
5. Publish (`-e PUBLISH_HOLD=` while the hold stands). `ready`, every check ok, drift empty.
6. The cell phone calls both Telnyx numbers: the main one rings what the church's main number rings, the other rings the elevator phone.
7. **933 from a desk phone:** HTC reads back the church's number and address. The emergency pane shows it.
8. **The order turned around, published, 933 again:** Telnyx reads back the Telnyx number and the same address. This is the second way itself, without breaking anything. Turned back, published.
   Then 933 once from the elevator phone.
9. Only if Connor wants to see the change-over itself: the HTC gateway stopped for one 933 call (the church has no outside calls for that minute, 911 goes through Telnyx), then started again
   and an ordinary call each way. The email to staff must arrive.
10. `manage drift` empty. Never 911.

**Way back at any step:** take the second way out on Platform, 911, and publish. That removes the two routes; the first was never touched.

### Questions for HTC (they fit item 47's conversation)
1. Does your switch answer SIP OPTIONS from our trunk's address? May we send one every 30 seconds?
2. May we test with **933**, and does it read back the number and the address you have for it? If not, how do you want 911 records tested?
3. When a 911 call carries a privacy mark (`Privacy: id`, somebody dialed \*67 first), do you still send the number and address to the 911 center?
4. Is there a second address or switch we can send calls to when the first does not answer? For 911 alone too?
5. If your trunk to us is down, what happens to calls *to* Hickory's numbers? Can you forward the main number to a cell phone then, and who do we call?
6. How long does your switch take, at worst, until it says "ringing" or "progress" on a 911 call? What does it answer when it can't place one?
7. When a number leaves you by a port: until when do you still take calls that show it, 911 above all, and when is its 911 record removed?

### Questions for Telnyx
1. Our balance is prepaid. Is a 911 call let through when the balance is zero or negative? And when the outbound profile's daily spend limit is reached?
2. Do your signaling addresses answer SIP OPTIONS? May we send one every 30 seconds?
3. For a call that arrives with `Privacy: id`, is the caller's number still used for 911?
4. How long, at worst, until you answer a 911 call with "ringing" or "progress"? Do you ever answer one with 403, and why?
5. For a number being ported to you: can its 911 address be registered before the port completes?

## 3. Until then: the card at the church

Draft for Connor. Not legal wording, and nobody has approved it. One beside each phone people would reach for, and one in the elevator.

> **In an emergency, dial 911 from any phone here.**
> If the desk phone is silent, says "calling is not possible", or nothing happens within 10 seconds: **hang up and dial 911 from a cell phone.**
> Tell them the address: *(the building's street address, floor and room)*
> Then tell the office. Phone problems: *(Photon's number, reachable from a cell phone)*

With it, and more useful than any of the above on the day the engine dies: **HTC forwards Hickory's main number to a cell phone on request**, agreed now and
written down (question 5).
