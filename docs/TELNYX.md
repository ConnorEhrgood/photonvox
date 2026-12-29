# PhotonVox and Telnyx: numbers, 911 and outside calls (backend, written 2026-12-21)

Telnyx is a second carrier beside Hickory (HTC). It has an API, so PhotonVox orders numbers, registers their 911 address and reads them back itself.
Hickory's way is unchanged: an email, confirmed by hand. **Live since 2026-12-20/21 for one phone system, Photon's own office** ([LIVE-A.md](LIVE-A.md)); "Going live" is the steps for the next one.

## What is where
- **Key and connection:** `carrier_connection` (migration 0024), one row, the API key sealed, platform-only (the API's database role has no privilege on it).
  Set with `manage carrier-set telnyx < key` (stdin only; proved by reading the balance first). No route takes the key.
- **Telnyx's side** (connection `photonvox-live-a`, outbound profile, the engine's IP) is made by `engine/telnyx/telnyx_setup.py`; PhotonVox only finds them by name.
- **Numbers:** `held_number` gains the carrier's id, an order state (ordering, active, failed, releasing), the price paid and the 911 state (none, provisioning,
  registered, failed; "stale" is computed). A platform administrator orders in Platform, Number stock (`POST /platform/numbers/order`: at the price quoted, never twice).
- **911:** `POST /platform/numbers/{n}/e911 {location_id}` makes Telnyx's address record from a validated emergency location, turns emergency on, and waits for
  Telnyx to say `active` with that address. Registered means exactly that; a number whose site's address changed afterward reads "stale".
- **A phone system on Telnyx:** `phone_system_carrier` (its own table, keyed by the ORGANIZATION so it survives the phone system being removed and built again;
  the API role reads, never writes). `manage set-routing <org> telnyx`; `clear` goes back. The instance's own routes are untouched, so Hickory's phone systems
  (HUEPC) cannot change. Each version keeps the override it was published under (`phone_system_version.carrier`): the drift check and the put-back after a
  failed publish rebuild the RUNNING version from that, never from an override set since and not yet published.
- **The gate:** `compile_plan` refuses a Telnyx phone system until every caller ID is one of its Telnyx numbers, no international calling is on, the engine has the
  gateway, and each site's 911 number is registered at the site's address. Every route that checks a draft or publishes reports it, in the words the publish refusal shows.
  The gate is for what is about to be published only (never the drift check, never the put-back). The other way round: a phone system WITHOUT the override
  may not use a Telnyx number as a caller ID, 911 number or direct number (`caller_id_other_carrier`).
- **The worker** (`app/carrier/sweep.py`, every minute) finishes orders and registrations left waiting, reads each registered number once an hour (a lost
  registration is audited `number.e911_lost`, and only when two reads in a row say so), reads a number marked failed once an hour so it heals (audited; for a day also an order it
  gave up on, since Telnyx may finish and bill it later), and fails what waited 30 minutes. Giving a failed order back asks the account first, and gives the
  number back at Telnyx too when it is there. It never orders, releases or registers; it may set the connection of a number whose order completed. Its client asks each call once
  (no retry inside a pass, 8 s a call) and starts no call after the pass's 45 seconds. A pass stops at the first answer that says Telnyx is down or the key
  refused; after "not answering" the next passes do nothing for 5 minutes. While the connection holds the refused-key sentence the pass makes one call at most
  every 5 minutes, a `GET /balance` with the key itself: when Telnyx accepts it the sentence is cleared and the pass goes on (`carrier-set` or Check clears it too).
  Only a 401 or Telnyx's code 10009 says the key is refused; a 403 is that one call's refusal. A row that fails in a way of its own is logged by the exception's
  type only, rolled back and skipped; a refusal about one row (a 4xx) still ages it (a waiting order or registration is failed after 30 minutes) and marks it read.
  A refused key and a lost 911 registration also reach Photon staff by email (next item); the audit log (`number.e911_lost`) and the Upstreams card still show them.
- **The balance** (`app/carrier/balance.py`; December audit OPS-10): Telnyx refills it by itself (10 dollars when it falls below 20; set up at Telnyx on
  2026-12-23, PhotonVox never pays anything). The sweep reads it once an hour, after the numbers, and every 5 minutes while it is under `CARRIER_LOW_BALANCE`
  (15 dollars; 0 switches the reading and the alert off). Under that at two reads means that the refill failed, and staff are told (next item). Keep the
  setting under the point where Telnyx refills, or every refill is an alarm.
- **Staff alerts** (`app/monitor/outbox.py` `_carrier`, migration 0026): through the alerts' own problem rows and outbox, the way a rejected 911 address is,
  not a system of their own. Every minute the monitor's sweep opens, keeps and clears three staff problems; `app/alerts.py` decides who is told and when (the
  one-problem-per-subject index, the start and recovery notices and the hold before an announcement is repeated are the existing ones), and the outbox
  sends to `OPS_ALERT_EMAIL` (`MONITOR_ALERTS` off or the shadow week apply as for every alert). Each is one plain sentence naming the organization and the
  number; never the key or the street.
  - `carrier_key_refused` (subject `carrier:telnyx`): the connection holds the refused-key sentence. One email when it starts; it clears when the worker's
    sweep clears the sentence (Telnyx accepts the key again, or `carrier-set`), and one "back to normal" follows once it has stayed clear for 5 minutes.
    An email is not repeated inside the hour after a recovery (`alerts.REANNOUNCE_AFTER`).
  - `carrier_balance_low` (subject `balance:telnyx`, migration 0031): the balance was under `CARRIER_LOW_BALANCE` at two reads. One email, and one when it is
    refilled. Look at the payment method and the refill setting in Telnyx's portal. When the balance is used up, calls over Telnyx can stop, 911 included.
  - `e911_lost` (subject `number:<number>`): a Telnyx number that a published phone system uses for 911 (a site's 911 number, or a user's caller ID) is not
    `registered`: Telnyx lost or refused it, its site's address changed after it was registered (`stale`), or Telnyx no longer has the number. Like 911
    itself it has no hold or ceiling. A number being registered again (`provisioning`) is no new problem, but keeps one that is open until Telnyx says
    `active`. The email shows the full number (staff only; a customer's alert shows the last four digits).

- **Moving numbers in from another provider** has a document of its own (docs/PORTING.md): such a number is in the number stock as `porting` until it is on this account, and the sweep reads the open transfers last, after the numbers and the balance.

## Rules
- **Ordering a number, giving one back to Telnyx, and removing a 911 registration are only for the directory's platform administrators** (December audit
  VOX-A-12): the other members of partner Photon get 403 `platform_administrators_only`, and the page's buttons are off with the reason. They may still search,
  assign, register an address and read a number again. The operator's commands on the host (`manage`) are not limited by this.
- Orders spend Photon's money: the price re-checked, `ordering` committed before Telnyx is asked, the number is the primary key.
- An order for a number the account already has is refused (`already_on_account`) unless `adopt: true` is sent; a number whose last order failed is refused
  (`held_failed`: give it back, then order again).
- Adopting a number the account already has (`adopt: true`, or `carrier-number-adopt`) never moves a live number: one with no connection is put on ours, one on
  another connection is refused (`on_other_connection`). A demo organization is never given an ordered number (`demo_never_ordered`), and a phone system taken
  over in place never takes a number held through Telnyx.
- Giving a Telnyx number back (`DELETE /platform/numbers/{n}`) and turning its 911 off (`DELETE /platform/numbers/{n}/e911`) need `?confirm=<the number>`
  (URL-encoded: `%2B1724...`); without it, 422 `confirm_required`. Hickory's numbers are unchanged. A number is "in use" (no 911 removal, no unassigning) when the
  draft or the published version names it as an inbound number, a site's 911 number or caller ID, or a user's caller ID or direct number.
- A registration at a new address is stored as `provisioning` and committed before Telnyx is asked to turn 911 on there, so a stored address and hash never
  name a registration Telnyx does not hold while the row says `registered` (the gate refuses until Telnyx says `active` at that address). The organization's
  emergency page (the `emergency_number` mirror) follows every move, and a read that finds the address stale.
- A POST to Telnyx is never repeated by the client; an unknown outcome is read back, never re-sent.
- **Telnyx's own sentence.** When Telnyx refuses a call with a 4xx that is not about the key, staff read what Telnyx said: its error's `detail` when it has one
  (one line, cut to 200 characters; any long word such as a key or an id and any long number is left out; the key is removed if Telnyx echoes it), else its
  `title`, else "no reason given". Example: `Telnyx refused it: You must accept the Emergency Terms of Service before you can enable emergency services for a
  phone number.` The special cases keep their own sentences: 401 or code 10009 (the key), 85009 (by hand), 404, 429 and 5xx (not answering).
- **A dead address record.** An address record is reused (this number's own, or another number's at the same address). If it was deleted in Telnyx's portal,
  `enable_emergency` is refused with a 4xx. PhotonVox then drops the reference from the number (audited `number.e911_address_dropped`, with Telnyx's sentence),
  makes a new record from the location (validated, then created, as the first time) and asks once more (audited `number.e911_requested` again). Never a third
  time, and never for a record made in the same request: a second refusal is stored as the number's failure sentence. A refused key or a busy Telnyx never
  drops a record. Other numbers that shared the dead record keep the reference until they are registered again, which then does the same.
- **A Telnyx number can be a site's second way out for 911** (docs/911-SECOND-WAY-OUT.md, part 2): registered like any other, assigned to the organization, used for nothing
  else, chosen on Platform, 911. Hickory's phone system can have one too, though its own numbers stay with HTC. While a second way names a number it is in use: not given back, not unassigned,
  its 911 not turned off; and an engine's own Telnyx gateway can't be taken out while a phone system there needs it (`manage set-own-gateway ... remove` is refused).
- 911 is never test-dialed. Telnyx's 933 is the test number. A demo organization or a simulated engine never registers a real address.
- The key is in no log, error, audit row or response. Tests inject `tests/fake_telnyx.py`; a conftest guard fails any test that would reach the network.

## Going live (the lead, with Connor's go; none of it is run by the build; DONE for the Photon office on 2026-12-21, docs/LIVE-A.md)
Define these once in the shell on the runner (`VOX` is the one docs/DEPLOY.md uses); `manage <command>` below is short for
`ssh prod "$VOX exec -T api python -m app.manage <command>"`:

```bash
VOX='cd /opt/photon/vox && docker compose -f docker-compose.yml -f docker-compose.prod.yml'
HUEPC=<Hickory Church organization id>      # the organization that must not change
OFFICE=<Photon office organization id>      # the first, and only, phone system that goes on Telnyx until the proof below passes
```

Hickory's phone systems never use the override, so nothing below changes them; the checks prove it. Run the two before and after every step marked (check):
`ssh prod "$VOX exec -T api python -m app.manage drift $HUEPC"` shows `changed`, `missing`, `extra`, `hand_built_changed` and `standard_changed` all `[]`, and
`ssh prod "$VOX exec -T api python -m app.manage show $HUEPC"` shows state `ready`. Anything else: stop and look before going on.

1. **Deploy** (check before and after): `scripts/deploy.sh` from a committed tree. Migration 0024 is applied by the one-shot `migrate` service the deploy starts
   before the API (there is no separate `alembic upgrade` to run). Verify: `ssh prod "$VOX run --rm migrate alembic current"` shows `0024 (head)`. Nothing is on
   Telnyx yet: no connection, no override, no number.
2. **Connect** (check): `ssh prod "$VOX exec -T api python -m app.manage carrier-set telnyx --engine 192.234.34.66:5080" < ~/keys/telnyx.key`. The key comes from
   the file, outside the quotes, so it is on no command line and in no history. It prints the balance and the ids, never the key. `manage carrier-show` then reads
   the status (no call to Telnyx).
3. **The engine's gateway:** `manage set-own-gateway live-a telnyx` (reads the engine once; the gateway itself is made by `engine/live/telnyx-gateway.sh`, on
   the engine, by hand: `check`, then `apply --target <hostname>`; `undo` keeps a copy first and refuses while a dial plan sends calls through it, 911 among them). Never
   set a ping on it: an unanswered ping makes FreeSWITCH refuse every call through it (docs/911-SECOND-WAY-OUT.md).
4. **Adopt the number:** `manage carrier-number-adopt telnyx +17243504845` (no order, nothing spent; refused when the number is on another Telnyx connection).
5. **Register 911, and wait** (Platform > Number stock, staff): assign the number to the Photon office organization, then "Register 911 address" at 57 East
   Chestnut Street. Go on only when the row reads **Registered**: that is Telnyx saying `active` with that address (Check again every few minutes while it reads
   "In progress"; "Failed" says why). If the page does not show the button, the operator's command makes the same registration:
   `manage carrier-register-911 telnyx +17243504845 <911 location id>`. A number that is not Registered stops every later publish, by design.
6. **Prove it, by hand, with Connor there** (no script or tool ever dials 911 or 933): first one call out through the engine's `telnyx` gateway with a SIP capture
   (`From` and `P-Asserted-Identity` show +17243504845); then **933**, Telnyx's test number, which reads back the number and the registered address. Do not go
   on while either is wrong.
7. **Route the Photon office through Telnyx, and publish it:** `manage set-routing $OFFICE telnyx --dry-run` (the problems it prints are what still stops a
   publish; none may remain), then `manage set-routing $OFFICE telnyx`, then `manage publish $OFFICE "Telnyx"`. Only the Photon office organization is
   switched. **Nobody publishes the organization between `set-routing` and the proof that follows** (the worker publishes queued versions too: queue nothing
   else for it), and no customer organization gets `set-routing` until the proof passes.
8. **Prove 911's forms on the published routes** (a phone of the Photon office, with Connor): **933**, **9933** and **\*67933** each reach Telnyx's test
   recording (the `\*67` form re-enters the 911 route through FusionPBX's `call_privacy`, docs/ENGINE.md). Capture the SIP: see "Open proof items". If any is
   wrong, `manage set-routing $OFFICE clear` and publish again puts the instance's routes back.
9. (check) the Hickory checks again, and `manage show-routing $OFFICE` shows the override and no problems.

## Open proof items
- **Caller-ID privacy on 911 (found 2026-12-21, fixed, deployed and proved the same day, by our notes: a capture of `*67933` showed `Privacy: none` and the number in
  `P-Asserted-Identity`). The other emergency routes, Hickory's too, get
  the same with the December audit's VOX-B-6, once that is deployed and published; repeat the capture there when HTC has confirmed 933.** A caller dialing `*67933` (also `*67911`, `9933`
  with the prefix) goes through FusionPBX's `call_privacy` (`^\*67(\d+)$`: `privacy(full)`, `set(sip_h_Privacy=id)`, `set(privacy=yes)`, then a transfer to the
  digits) and re-enters the emergency route. A SIP capture on the live engine on 2026-12-21 showed the Telnyx INVITE with `Privacy: id` and
  `Remote-Party-ID: "101" <sip:+17243504845@...>;party=calling;screen=yes;privacy=full`: the caller ID hidden from the carrier on a 911/933 call.
  The fix was first on the carrier override's emergency route only; since the December audit (VOX-B-6) every phone system's emergency route has it, HTC's
  included (docs/ENGINE.md, "911 at every site"); no other route does. Before the bridge, right after `sip_cid_type=pid`, it runs `unset sip_h_Privacy`, `unset origination_privacy`,
  `set privacy=no` and the application `privacy no` (mod_dptools: `no` is `switch_false`, which clears the hide-name and hide-number flags that
  `privacy(full)` set on the caller profile; read in the FreeSWITCH 1.10 source). **To repeat after deploy:** from a phone of the Photon office dial `*67933`
  (and `9933`; never `*67911`, a real 911 call) with a capture on CT 600: `tcpdump -i eth0 -s0 -w /tmp/p.pcap
  'udp port 5080 and host <telnyx signaling>'`. The INVITE to Telnyx must have no `Privacy:` header and no `privacy=full` in `Remote-Party-ID`, and
  `P-Asserted-Identity` must carry the number. If it still does, the fix is not enough on that FreeSWITCH build and stays open.

## Starting a customer's phone system over
`manage reset-phone-system <org> <domain>` (docs/DEPLOY.md, "Starting over") removes the organization's phone system but keeps everything Telnyx-related: its
held numbers and their 911 registrations (`held_number`), the carrier override (`phone_system_carrier`, keyed by the organization) and the connection. Only the
per-number mirror rows (`emergency_number`, carrier telnyx) go, since every publish makes them again from the registration. The next Start and publish go
out through Telnyx with no `set-routing` and no new 911 registration (an address changed meanwhile still reads "stale").
