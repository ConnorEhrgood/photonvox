# Call handling plan: voicemail, unanswered calls, ring time

Design only, 2026-12-17. No code changes. Written from three independent proposals (engine, screens, safety and takeover), the repo at
`origin/main` 8b6531b, and a read-only look at a scratch FusionPBX 5.5.12 / FreeSWITCH 1.11.1. **Nothing here was observed on a live call
yet.** Section 7 says what gets proven, and where, before anything ships. Production, including Hickory, was not read.

Note on sources: the screens proposal and the safety proposal reached this synthesis cut off in places. Where this plan states something as
the safety view, it comes from the facts and from the engine proposal, not from a full safety write-up.

## 1. What Connor asked

Connor's goal, as relayed to the design track (not a verbatim quote), for the demo next week while Hickory Church keeps running live:

1. Set, per user and per organization or site, **whether a user has voicemail at all**.
2. Set **where an unanswered call goes** (also busy, also phone offline), instead of or as well as voicemail: another extension, a shared
   or group voicemail box, a ring group, a menu, maybe an outside number.
3. Set **how long a phone rings before giving up**: an organization-wide default, per-user overrides, and ring-group member times.
4. "Other things like that": call forwarding (always, busy, no answer, not registered), do not disturb, ring a mobile at the same time,
   voicemail to email, per-user hours.

Constraints he set: PhotonVox stays declarative (edit the document in the app, publish; the compiler writes only this customer's rows).
**Nothing changes on Hickory until someone changes a setting, so the first publish after this ships writes zero rows for Hickory.** 911 and
933 are never affected. It must be seamless for church administrators and integrators (the Users page, where Add and Edit user publish by
themselves). Everything is proven on the scratch FusionPBX, never on production.

## 2. The model

### Where the proposals agreed, and where they did not

| Question | Engine proposal | Screens proposal | Chosen |
|---|---|---|---|
| Core idea | Optional `CallRules` at organization, site and user level, most specific wins | Two settings: "Ring for" and "If they don't answer"; same inheritance | **Both are the same idea.** Model is the engine's (small, all optional); the screens show the screens' two settings |
| Busy, Do Not Disturb, offline | Three separate outcomes (`no_answer`, `busy`, `unregistered`) | One destination covers all of them | **One destination in the screens; three fields in the model.** `busy` and `offline` default to "same as no answer", so a church sees one setting and an integrator can split them later under "More". Offline keeps the existing site setting as a fallback (see below) |
| Site layer | In the model from the start, built in phase 3 | Phase 2 | **Phase 3.** The demo needs organization plus user. The model gets the site field when the site screen is built (a Strict-schema change either way) |
| Hang up | Local outcome, not added to the global target list | "The call ends" in the picker | **Engine's.** It is only valid inside call rules, so no number, menu or group target changes |
| Outside numbers | Phase 4, gated | Phase 3, permission-gated | **Later than the demo, own gate** (section 6, decision 7) |
| Temporary personal state (Do Not Disturb, forward all, follow-me) | Stays on the engine, out of the document | Same | **Agreed.** Admin policy lives in the document; "I'm out today" stays the person's own (feature codes now, My phone page later) |

### Document fields

All new fields are optional and absent until someone sets them. Every class is `Strict`, so `model.py`, `contract/phone-system/schema.json`
and `web/src/api/types.ts` change together.

```
CallRules {
  ring_seconds?: int 5..120            # how long a phone rings
  no_answer?:    Outcome               # nobody picks up (also the default for busy and offline)
  busy?:         Outcome               # line busy or Do Not Disturb; absent = same as no_answer
  offline?:      Outcome               # phone not registered; absent = see resolution below
}
Outcome = ToUser | ToGroup | ToMenu | ToVoicemail | ToHangup{hangup: true}      # outside number: phase 4
PhoneSystem.call_rules?: CallRules     # organization default
User.call_rules?:        CallRules     # one person's own setting
Site.call_rules?:        CallRules     # phase 3
Box.number: int                        # stable shared-mailbox number (phase 0, see below)
User.voicemail: bool                   # unchanged: the box answers or is switched off
Site.unreachable                       # unchanged; stays the fallback for offline phones
```

### Inheritance, one rule everywhere

**Person, then site (phase 3), then organization, then built-in.** Built-in is what FusionPBX does today: ring 30 seconds, then the
person's own voicemail if their box is on; if it is off, the call ends. Resolved field by field. One function in the API, `effective_calls`,
does it. The compiler, the validator, the live sentences in the web app, `monitor/phone_level.py` and the pane all read it, so the words can
never disagree with the rows, and the web app never re-implements inheritance.

- `busy` = person's `busy`, else the resolved `no_answer`.
- `offline` = person's `offline`, else (if the site says `unreachable: none`, hang up), else the resolved `no_answer`. With nothing set,
  that is today's behavior exactly.
- An organization default `no_answer` applies to **everyone**, including people whose box is off, unless the person picks "Their own
  voicemail" (an explicit choice in the picker, which opts them out).
- Doors never take organization defaults. The Elevator and other safety users take them only if the integrator leaves them inheriting; see
  Hickory (section 5) for the keep-what-it-has button.

### A small example

```json
{
  "call_rules": {"ring_seconds": 25, "no_answer": {"voicemail": "general"}},
  "boxes": {"general": {"name": "General mailbox", "email": "office@example.org", "number": 9901}},
  "users": {
    "ana": {"name": "Ana Lopez", "site": "main", "extension": "102", "voicemail": false,
            "call_rules": {"no_answer": {"user": "pat"}}},
    "pat": {"name": "Pat Kim", "site": "main", "extension": "103",
            "call_rules": {"ring_seconds": 15, "no_answer": {"voicemail": "pat"}}},
    "sam": {"name": "Sam Ortiz", "site": "main", "extension": "104"}
  }
}
```

Sam inherits: rings 25 seconds, then the General mailbox. Pat rings 15 seconds, then Pat's own box. Ana rings 25 seconds, then Pat rings for
15 seconds, then Pat's box. Pat's box is on, so that is valid; if Ana's rule pointed at a switched-off box it would be refused.

## 3. What happens on the phones (FusionPBX realization)

No new dial plans in phases 1 to 3. Everything is columns PhotonVox's write role already has rights on (`v_extensions`), run by FusionPBX's
own global dial plans. Nothing is read at call time from a domain default, so the organization default is compiled into each extension row.

| Setting | Column written | How it works |
|---|---|---|
| Ring time | `v_extensions.call_timeout` (today a constant 30) | Directory exposes it; `user_exists` sets it; the dial string uses `leg_timeout=${call_timeout}` (also in the app dial string) |
| No answer | `forward_no_answer_enabled`, `forward_no_answer_destination` | `call-forward-no-answer` (895) and the failure handler transfer the call |
| Busy and Do Not Disturb | `forward_busy_*` | Do Not Disturb makes the directory answer USER_BUSY, so it takes the busy path |
| Offline | `forward_user_not_registered_*` (already managed) | Today only used for "hang up"; now any outcome |
| Voicemail off | `v_voicemails.voicemail_enabled` (already managed) | The box stays and keeps its messages; callers who reach it get a 480 after the ring time (a 486 passes through on busy); observed, cases `no-answer-box-off`, `busy-box-off`, `ring-time-10-box-off` and `elevator-no-answer` in `engine/scratch/callbehavior-baseline.json` |

Destination strings are built only from document keys, never free text: `*99<ext>` (a person's box), `*99<box number>` (a shared box),
`<ext>`, `group-<key>`, `menu-<key>`, `photonvox-hangup` (the existing hang-up plan). That is the structural guarantee that 911 and 933 can
never be a destination. Emergency calls never bridge to a local extension, so they never reach these handlers either.

Behavior to state plainly in the screens:

- **Forwards chain.** Ana's no answer rings Pat for Pat's own ring time, then Pat's rules apply. The caller waits the sum. Cycles are refused.
- **Ring groups ignore member rules.** FusionPBX's ring group script dials members itself with the group's own time; a member's forwards and
  voicemail do not run on a group call. Group ring time is the group's "Ring for" (already per group, 10 to 120 seconds, and the member time
  today). A per-member time is not planned; if wanted it is a small later addition.
- **A person's own forward all (`*72`) and Do Not Disturb (`*78`)** run before the admin's no-answer and win. Intended.
- **Shared mailboxes** are read by dialing `*98<number>` and the PIN, or by email. A phone shows a message light for one only if it points
  at it (not written today; later).
- **Voicemail to email** already works from the person's email address (`voicemail_mail_to`, attach). It needs the engine's outgoing mail
  (SMTP) confirmed; the 2026-11-13 inventory found no SMTP host on Hickory's engine. Phase 3 confirms it and adds a missed-call email.

Later phases, each its own decision: an outside number (toll fraud gate), per-user hours (a time condition as the destination, reusing
`hours-<key>`), ring a mobile at the same time (needs the follow-me tables and a database grant), self-service forwarding and Do Not Disturb
on My phone (`vox.self.manage`, writes only the user-state columns, never the document).

### Shared mailbox numbers must be stable first

A shared box's number today is its position in the sorted key list (9900 plus index). Adding a box can renumber the others and orphan their
messages, and forwards now embed that number. **Phase 0 adds a stored `Box.number`**, set on the next save to exactly today's value for
existing boxes and to "highest plus one" for new ones, so nothing changes for any document that exists today.

## 4. Screens and wording

One idea for church staff: "When someone calls this person, how long do we ring, and where does the call go if they don't pick up?"

**Users, Edit user** (main home; changes go to the phones at once like the rest of that dialog). New section "When someone calls":

- "Ring for [ ] seconds", placeholder showing what it inherits: "25 (same as everyone)".
- "If they don't answer: [Same as everyone (General mailbox) | Their voicemail | Another person | A ring group | A menu | A shared mailbox |
  The call ends]". One line under it: "This also covers a busy line, Do Not Disturb and a phone that is off." Reuses `TargetPicker`.
- A fold "More": "If their line is busy" and "If their phone is offline", both "Same as above".
- A live sentence under the section, from `effective_calls`: "Calls ring here for 20 seconds, then go to the General mailbox." Chained:
  "...then ring Pat for up to 15 seconds, then Pat's voicemail." No box and nothing set: "No voicemail. Calls end after 30 seconds."
- A note: "This applies when someone calls this person directly. Ring groups use their own time."

**Call flows**, a new top section "When nobody answers": the organization default (ring time and destination) and a line "3 people use
their own setting" linking to Users. **Sites, Setup** (phase 3): the same two beside "While a user's phones are offline", first choice "Same
as the whole organization".

**Add user:** no new required fields. The voicemail checkbox gets a one-line result: "Unanswered calls will go to the General mailbox."
**Users table:** a column "If no answer" appears only when someone or the organization has a non-default setting (the pattern the "Where
calls ring" column uses): Voicemail, General mailbox, Sam (ext 104), Ends; custom ring time as "20 s".

**Errors in plain words**, by path through `fieldWords`: "Ana's voicemail is switched off." "Pat sends calls to Ana, who sends them back
to Pat." "The call can't end here: this person's number is the emergency call-back number." **Publish summary** lists exactly which phones
change in words ("Ring time for the Elevator changes from 120 to 25 seconds"). An organization default is never a silent overwrite.

## 5. Hickory: adopting with no behavior change

Hickory's document is the importer's reading of a hand-built domain. Its extensions are adopted: while an extension's plan fragment hash
("meaning") equals what it was at adoption, the build emits exactly its live rows and a publish writes nothing. Rules:

1. **Add plan keys only when set.** The compiler adds `calls` to an extension's plan entry only when the resolved value differs from the
   built-in (the same pattern as `voicemail: False` and `ring`, `compile.py:106-107`). Hickory's document says none of it, so its plans are
   byte-identical, every meaning is equal and the first publish writes zero rows. Test: a golden plan file for a document without call rules,
   and the takeover fixture build equals the live rows with zero writes.
2. **Neutral is "no column", not 30 and not false.** An unset ring time writes nothing, so a hand-set 120 on the Elevator survives.
3. **An explicit value always writes**, even when it equals the adoption-day build. Today the merge skips a column that equals the
   adoption-day build, which is right for "unset" and wrong for "explicitly 30". The plan key marks the column as explicit.
4. **Clearing a setting puts the adoption-day value back.** The writer's manifest records, per row, the managed columns and what was
   written; next build, a managed column no longer named is emitted at its adoption-day value, only if the live value is still what
   PhotonVox wrote. A hand edit in between is left alone. `Adoption.rows` is set only by the takeover and the operator's `readopt` and
   import commands, so it is the adoption-day snapshot (confirmed in code in wave 1). *Correction from wave 1:* the plan feared that
   "set 45 then clear leaves 45", because it thought the adoption meaning emits the live row; it emits the adoption-day snapshot, so
   a column that is in an adopted row (the ring time, the offline forward) goes back by itself. The tracking is what is needed for the
   columns an adopted row leaves to phone users (`forward_busy_*`, `forward_no_answer_*`) and to leave a hand edit alone.
5. **`USER_STATE`:** `forward_busy_*` and `forward_no_answer_*` stop being treated as user state for a row whose plan names them. The
   `forward_all`, follow-me, Do Not Disturb and greeting entries stay, and a phone user's own setting is never touched.
6. **The Elevator** (live call timeout probably 120, not verified): the Edit dialog shows "The phone system has 120 s; not set here" and a
   button "Keep 120 seconds", which stores the value in the document. The row already equals it, so nothing is written, and an organization
   default can no longer move it.
7. **Voicemail-off people** (three on Hickory) get the first real use: today their callers ring and the call ends; a no-answer destination
   is the only way to reach anything.
8. Hickory's outbound routes are still hand-built, so outside-number forwards are out until protections. Call handling is independent of
   protections.

## 6. Safety

- **911 and 933:** the compiler can only name document keys as destinations, so an emergency number can never be one. Property test: every
  emitted forward destination is one of the six allowed shapes. Proven on the scratch: 911 and 933 from an extension with every rule set
  follow the unchanged emergency route.
- **A 911 call-back number:** a rule on a user the call-back number rings must not end in "The call ends" (same spirit as the existing
  "never app-only" rule). Applies to the new fields only.
- **Loops:** `_loops` grows one generic graph: user rules, group `then` and menu `timeout` to their targets. A cycle, or a forward to the
  user's own extension, is an error. A chain over 60 seconds in total gets a warning in the live sentence.
- **Voicemail switched off:** a new rule that sends callers to a switched-off box is a hard error (the web guard exists only in the Edit
  dialog today). The same situation on existing targets (a number, menu, group or door) is a **note, not an error**, so Hickory's next
  publish cannot be newly refused. Turning a box off keeps its messages; the screen says so.
- **Toll fraud:** outside numbers only in phase 4, behind `vox.forwarding.external` and the `widened()` list, audited and emailed, validated
  and subject to the person's call class; never emergency, premium or N11 numbers. Until then every destination is inside the
  organization.
- **Shared mailbox privacy:** anyone with the box number and PIN can listen at any phone, and the box email goes to one address. The Shared
  mailboxes screen shows who gets the email; the PIN is generated, never shown in lists.
- **Who may set what:** the organization default joins `ORG_WIDE` (a site-limited admin cannot change it); a person's rules ride with their
  site. Clone copies the organization rules only when their target is also cloned (box, group, menu, or hang up).
- **Rotation of the SIP password when a phone is removed** is a separate track and is unaffected: the extension's password is already a
  secret the builder names.

## 7. Phases, effort, and what is proven where

Agent-hours are working time for the build agents, including tests.

| Phase | What | Effort |
|---|---|---|
| 0 | Golden plan and zero-row fixtures; stable `Box.number`; scratch SIPp harness (no-answer and 486 scenarios, unique names); first scratch probes 1, 2, 3 and 12 below | 6 to 8 h |
| 1 (**demo slice**) | `CallRules` with `ring_seconds` and `no_answer`, organization and user levels; `effective_calls`; compiler key and builder columns; explicit-set, put-back and manifest in `adopt()`; cycle and switched-off-box validation; Edit user section with live sentence; Call flows "When nobody answers"; monitor and pane wording; plan summary in Publish | 28 to 36 h |
| 2 | `busy` and `offline` (same code path) and the "More" fold; importer reads call_timeout and forwards into rules for new takeovers; doors and safety exclusion; Users table column | 14 to 18 h |
| 3 | Site layer and Sites screen; `ORG_WIDE`; clone; voicemail-to-email SMTP confirmed; missed-call email | 14 to 18 h |
| 4 (each its own go) | Outside number (about 12 h with the gate; worked out in [MOVE-OVER.md, part 14](MOVE-OVER.md#14-build-plan-calls-to-an-outside-number-g1), 2026-12-24); per-user hours (about 10 h); ring a mobile at once (about 16 h, needs a grant and gate review); My phone forwarding and Do Not Disturb (about 12 h) | decide later |

The demo needs phases 0 and 1, about 35 to 45 agent-hours. Demo story on the `demo` org: set 15 seconds and "General mailbox" for one
person, call them, show it, show the live sentence. On Hickory, publish and show zero rows.

**Proven on the scratch FusionPBX** (own network, SIPp as caller and as the no-answer or 486 callee, read-only SQL afterward; unique names
for LXC 800):

1. Ring time 10, 20 and 45: measure INVITE to next leg; the app dial string keeps `leg_timeout`; takes effect after the directory cache entry
   is cleared.
2. No answer to each kind: another extension, a shared box (message lands in that box's row), a ring group, a menu, the call ends; the sum
   when chained.
3. Voicemail off, with and without a rule: the caller gets a 480 after the ring time (486 on busy), as in the baseline cases above.
4. Busy (486), Do Not Disturb set by hand, the double-hop guard, and `limit_max` with `!USER_BUSY`.
5. Offline phone: rule, box and hang up, against the site's "voicemail" (no row change).
6. A person's `*72` forward beats the admin's no-answer.
7. A loop on the scratch only, to see what FreeSWITCH does (compile refuses it).
8. 911 and 933 unchanged with every rule set.
9. Zero rows on the takeover fixture; golden plan byte-identical without call rules.
10. Set, publish, clear, publish: back to the adoption-day value; a hand edit in between survives; the next publish writes nothing.
11. Drift: a hand edit of a named column is detected and put back; an unnamed column is left alone.
12. Box numbers: add and remove a shared box; no existing number or message moves.

Not provable without Hickory's real data: its actual call timeouts and any forwards set by hand (decision 8).

**Wave 1 (2026-12-17, branch `callrules/w1`): built, and what the proofs showed.** The model (organization, site and person; the site layer turned out cheap), the one resolver (`effective_calls`), the compiler key, the rows,
the manifest tracking, the validator, the API and the monitor wording are built; all 12 proofs ran on a scratch engine with real publishes and calls, except two parts: `limit_max` with `!USER_BUSY` (it needs two calls at once) and the `*72` feature code itself (the proof wrote the columns it writes).
Results, row by row, are in `docs/ENGINE.md` ("Call handling, wave 1"). What changed in this plan because of them:
- Section 3, offline: `forward_user_not_registered_*` governs a phone that is **unregistered**. A phone that is unplugged but still registered fails at once and the failure handler takes it as *no answer*, so the `no_answer`
  rule applies to it until its registration expires. One setting for all three (decision 2) hides this; a separate `offline` setting would not.
- Section 3, destinations: a taken-over domain's own menu or ring group is dialed as the extension it has on the engine (Hickory's menu is 900), not `menu-<key>`; the builder reads it from the adoption.
- Section 5, point 4: see the correction there (the adoption snapshot, not the live row).
- Section 3, loops: FreeSWITCH has no guard that stops a loop of forwards soon (16 bridge attempts, a minute, then 503), so the compiler's refusal is the only protection.
- Voicemail to email and transcription: still decision 10's separate design; nothing here builds it.

## 8. Decisions for Connor

Answer yes or the letter. The recommendation is first.

1. **Organization default applies to everyone, including people whose own box is on, with "Their voicemail" as a per-person opt-out?**
   Recommend yes.
2. **One "if they don't answer" setting that also covers busy, Do Not Disturb and a phone that is off, with the split under "More"?**
   Recommend yes.
3. **Doors never take organization defaults; the Elevator keeps what it has through the "Keep 120 seconds" button?** Recommend yes.
4. **Can a rule on a user a 911 call-back number rings end with "The call ends"?** Recommend no (refuse).
5. **Existing targets pointing at a switched-off box: a note (A) or an error (B)?** Recommend A, so Hickory's next publish cannot be newly
   blocked. New rules are always an error.
6. **Demo scope: organization plus user (A) or also per-site (B)?** Recommend A; the site layer is phase 3.
7. **Outside numbers: wanted at all? If yes, owners and admins only, audited, within the person's call class, and only after the demo?**
   Recommend later, owner-approved per customer.
8. **Can someone run the takeover importer's read-only "different" report on Hickory** (call timeouts, forwards set by hand) so the
   put-back risk can be sized? I can't read production. Recommend yes, before phase 1 ships to Hickory.
9. **Stored shared-mailbox numbers (phase 0, changes the document shape, no behavior change)?** Recommend yes.
10. **Is the outgoing mail (SMTP) set up on the demo engine and Hickory's?** The 2026-11-13 inventory said none on Hickory; voicemail to
    email and missed-call email wait on the answer.

### Connor's answers (2026-12-17)

Recorded as given. The demo is Monday 2026-12-21.

1. **Yes.** The organization default applies to everyone, including people whose own box is on; "Their voicemail" is the per-person opt-out.
2. **Yes.** One "if they don't answer" setting also covers busy, Do Not Disturb and a phone that is off; the split is under "More" (a later phase).
3. **Yes.** Doors never take organization defaults; the Elevator (701, the safety phone) keeps what it has through the "Keep 120 seconds" button.
4. **Yes (refuse).** A rule on a user a 911 call-back number rings may not end with "The call ends".
5. **Yes (a note).** Existing targets that point at a switched-off box give a note, not an error, so Hickory's next publish cannot be newly blocked. New rules are always an error.
6. **Yes, unless easy now.** Demo scope is organization plus user. The site layer is added in the same wave only if the shared resolver makes it cheap (about 15% extra work or less); the wave's report says what was done.
7. **Yes (later).** Outside numbers as destinations are not in this work; owner-approved per customer, in a later phase.
8. **Yes.** A read-only report of Hickory's current non-default call timeouts and forwards is used when it exists (`~/vox-callrules/hickory-differences.json`, never committed); otherwise the zero-row design above stands on its own.
9. **Yes.** Stable stored shared-mailbox numbers (`Box.number`) go in phase 0, a document shape change with no behavior change.
10. **No, not yet.** Voicemail to email and transcription are a separate design (`docs/VOICEMAIL-EMAIL-PLAN.md`, to come). Is FusionPBX's own email the best bet? Transcribed voicemails are close to a must. Nothing in call handling builds email.
