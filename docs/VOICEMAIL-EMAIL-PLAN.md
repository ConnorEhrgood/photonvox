# Voicemail by email, with transcripts: plan

Design only, 2026-12-17. No code changes. Written from three independent proposals (native-first, PhotonVox-managed, and the facts sheet
below), the repo at `origin/main` 8b6531b, and a read-only look at a scratch FusionPBX 5.5.12 / FreeSWITCH 1.11.1 (name `ve-facts`, removed
after). **Production, including Hickory, was not read.** The PhotonVox-managed proposal reached this synthesis cut off after its data-flow
step 8, so its failure handling and phase sections are not in front of the author; where this plan uses that option it is argued from the
parts that did arrive. Provider prices and data terms are as read by the research track on 2026-12-17 from the provider pages; this plan
did not re-fetch them, and facts marked "(memory)" are from memory.

How to read the evidence labels: **run** = executed on the scratch engine; **read** = code reading only; **staging** = proven on staging
CT 610 with Mailpit (BUILD-LOG 2026-11-13, `engine/staging/prove-publish.sh`); **unverified** = nobody has looked.

## 1. The question and the short answer

Connor asked (2026-12-17, item 10 of the call-handling answers): *voicemail to email is not decided yet; make a plan. Is just using the
built-in FusionPBX email system the best bet? Transcribed voicemails are basically a must.* Demo: **Monday 2026-12-21**.

**Short answer: yes for delivery, yes for transcription with one addition.**

- **Delivery: use the built-in FusionPBX email.** The engine already stores the message, queues the mail, and sends it with the recording
  attached to the address PhotonVox writes for each person. The queue-to-SMTP half was run; the call-to-inbox path was proven on staging.
  PhotonVox already writes the address and the eight SMTP settings. Nothing to build for delivery except settings, the one transcript switch
  and a health check.
- **Transcription: use the built-in transcribe feature, but point it at a small Photon-owned relay instead of straight at a vendor.** The
  built-in feature works (run, against a stand-in server) through its OpenAI-shaped class, which has three weak spots: it fails silently
  into an empty or "0" transcript, it needs the vendor's key as plain text on every engine, and it only understands one response shape. A
  relay behind its `api_url` setting fixes all three, keeps audio off our disks, and lets us change vendor (or self-host) without touching an
  engine. For **Monday** skip the relay and point the staging engine straight at OpenAI.
- **Not recommended now: PhotonVox receiving the engine's mail and doing everything itself** ("PhotonVox-managed"). It is the most
  controllable design and the most work, and it makes Photon store customers' voicemail audio. Most of its benefit comes from the relay at a
  quarter of the effort. Revisit it when voicemail comes into the app (R2).

## 2. Options compared

| | A. Native (engine sends, engine calls a vendor) | B. PhotonVox-managed (engine mails to a Photon receiver; Photon transcribes and sends) | **C. Hybrid (recommended): native delivery, transcription through a Photon relay** | D. Self-hosted transcription (a variant of A or C) |
|---|---|---|---|---|
| **Who sends the mail** | Engine, PHPMailer, Postmark SMTP | Photon, Postmark API | Engine, PHPMailer, Postmark SMTP | same as A or C |
| **Who transcribes** | Engine posts audio to the vendor | Photon cloud | Engine posts audio to the relay; relay forwards to the vendor in memory | A Photon host running faster-whisper |
| **Privacy** | Audio goes to the vendor (OpenAI: no abuse-log retention on that endpoint, ZDR on request; docs 2026-12-17) and to Postmark; Postmark keeps content for a window (45 days default, memory) | Same parties plus Photon stores each audio file until sent (encrypted, deleted after); Photon becomes a processor of church voicemail | Same as A; Photon sees audio in transit only, nothing stored or logged; the vendor key stays off the engines | Best: audio never leaves Photon's network. Postmark and the recipient's inbox still hold the recording |
| **Cost per customer** | OpenAI whisper-1 $0.006/min: a church with 300 messages a month of 45 s is about **$1.35/month**; Hickory is cents. Postmark free at this volume (100/month free, $15/month for 10,000) | Same vendor cost; plus a host and storage | Same as A | $0 per minute; costs a host that is not CT 600, patching and monitoring |
| **Effort (agent-hours, estimates)** | 6 to 10 to set up and rehearse; 14 to 20 for the settings and writer | 55 to 75 (SMTP receiver, new dependency, mgmtnet grant, dedupe, MIME parsing, queue, templates, tests) | A plus 10 to 14 for the relay | 8 to 12 on top of C, plus a host |
| **Fit for Hickory** | Settings set by hand once (the live role cannot write settings); nothing else changes | Same hand settings, and the engine must reach a new Photon receiver | Same as A, with the relay later | After a Connor decision |
| **Fit for hosted customers** | Works per engine; key and Postmark token as plain text in each engine's settings; no per-customer usage view | Best control: one place for wording, retries, metering, audit | Good: one key, per-engine tokens, per-engine usage, vendor swap in one place | Good once there is a second customer who asks |
| **Failure modes** | No ffprobe: email says "Transcription 0" (run). Vendor down: email sent with an empty Transcription section, no retry (run). A hung vendor delays the mail up to the 4500 s curl timeout (read). Nobody is told | Photon down: the engine's mail is rejected and retried up to 5 times, then fails; message stays on the engine. Photon must be as reliable as the phone path for mail | Relay always answers within a hard cap (suggest 25 s) with the text or "Transcript unavailable", so mail is never stuck behind a vendor; relay down is the same as A's vendor down | Host down is the same as relay down; mishearing of names and scripture is worse on small models (memory) |

Three disagreements between the proposals, and how this plan resolves them:

1. **Engine or Photon transcribes.** The managed proposal is right that the native path is brittle. The native proposal is right that Photon
   should not hold church audio. The relay takes the first without the second: it does the vendor call, the timeout, the silence check and
   the failure text, and keeps nothing.
2. **Whether to widen the live write role to settings.** No. A one-time hand job on one engine does not justify losing the safety property
   that `photonvox_rw` cannot touch domains, gateways, users or settings (`engine/live/gate-rw.sh`). New Photon-built engines get their
   settings from Apply.
3. **Model choice (OpenAI `whisper-1` or newer models).** The native class needs `verbose_json` with a `segments` array, which `whisper-1`
   returns and the newer `gpt-4o-*transcribe` models do not (memory). Behind the relay any model works, because the relay builds the segment
   itself. Start with `whisper-1` (same price as `gpt-4o-transcribe`, $0.006/min) and run a short accuracy test on real phone speech before
   choosing a default; this plan has no accuracy figure (the speed tests used synthetic prompt audio only).

## 3. The recommendation and the data flow

**One sentence:** keep FusionPBX's own email queue as the sender, turn on its own transcribe feature per box, and route its vendor call
through a small Photon relay; PhotonVox writes the settings and checks that it works.

```
caller leaves a message
  -> engine stores msg_<uuid>.wav and queues one mail (v_email_queue + the wav as attachment)        [run: queue half; staging: full path]
  -> email_queue service starts email_send.php
       -> if transcribe is on AND this box's flag is on AND ffmpeg/ffprobe exist:
            posts the wav to api_url (demo: OpenAI; product: the Photon relay over the mgmtnet overlay)   [run, against a stand-in server]
            relay: size/rate/token check, silence check, vendor call (in memory), 25 s cap, answers
                   {text, segments:[...]} or a "Transcript unavailable" segment                       [design; not built]
       -> inserts the text into the template, saves it to v_voicemail_messages.message_transcription
       -> sends with PHPMailer to smtp.postmarkapp.com:587 (STARTTLS), wav attached                    [run against a sink; Postmark never run]
  -> Postmark delivers to the person's inbox
engine keeps the message (voicemail_local_after_email = true), so the phone's voicemail button still works
```

**Where the audio goes, and how long it is kept**

| Place | What | Kept |
|---|---|---|
| Engine disk | the wav, the transcript row | until the user deletes it (today's behavior; keep it) |
| Relay (Photon) | the wav in memory during one request | not stored, not logged; logs hold engine id, seconds, vendor, status only |
| Vendor (OpenAI to start) | the wav | per OpenAI's data page (2026-12-17) the transcriptions endpoint has abuse-monitoring retention "None", is not used for training, and is ZDR-eligible with approval. A signed data agreement is memory, not re-read |
| Postmark | the full mail: recording and transcript | a retention window (45 days by default, memory). Whether it can be shortened on our plan is unverified |
| The recipient's mailbox | the recording and transcript | the biggest exposure, and outside our control: who reads the box, forwarding rules, phones |

For a church (counseling, health, children's names) the inbox matters more than the transcription vendor, because the email already carries
the full recording. That is why the admin screen says in plain words that a speech service writes the transcript and the email holds the
recording, and why the transcript can be switched off while the audio stays.

**Graceful degradation (the rule):** no transcript never means no email. Ordered by what is proven: vendor down gives audio with an empty
section (run); relay down is the same; a missing ffprobe gives "Transcription 0" (run, a bug-like failure the health check exists to
catch); an unconfigured SMTP means nothing is sent and the message stays on the phone. With the relay, a failed or silent message says
"Transcript unavailable" or "No speech detected" (design; whether the class prints a placeholder `segments` entry as text is unverified and
is the first proof in phase 2).

**Why a relay and not the vendor directly** (all after Monday): the vendor key is one secret in Photon's hands, not plain text in every
engine's settings; each engine gets its own revocable token; usage is counted per engine; Whisper's habit of inventing words on silence or
noise (memory) is cut with a cheap silence check and a "No speech detected" line; any vendor or a self-hosted model can sit behind it; and
a vendor that returns only plain text still works. The relay is a separate small container (like `monitor`), reachable over mgmtnet only,
which needs a grant from the engine to the Vultr host (Connor's change, like the grants today in the other direction). Not part of Monday.

## 4. Settings and screens

### Where the settings live

| Level | Who sets it | What |
|---|---|---|
| **Platform**, per engine | Photon staff only (never a church admin screen) | SMTP host, user, sealed password, sender address and name (exists: the instance email screen and Apply write the eight `smtp_*` rows); transcribe on or off, `api_url`, key or token, model (new: extra rows beside the eight) |
| **Organization** | church administrator | "Send voicemail to email": on or off. "Include a written transcript": on or off. The recording is always attached (link mode is not offered: it needs the engine reachable from the internet) |
| **Person** | administrator (the Users page) | Email address (exists, `User.email`); "Send my voicemail by email" and "Include a written transcript": *same as organization* / on / off |
| **Shared box** | administrator | Address (exists, `Box.email`); the same two toggles |

New document fields, all optional, all absent until someone sets them: `PhoneSystem.voicemail_mail`, `User.voicemail_mail` and `Box.voicemail_mail`,
each `{send?: bool, transcript?: bool}`. Resolved person, then organization, then built-in. **Built-in is today's behavior: mail is sent when
an address exists; the transcript switch is not touched.** Every class is `Strict`, so `model.py`, `contract/phone-system/schema.json` and
`web/src/api/types.ts` change together. The call-handling plan's `effective_calls` pattern applies: one function resolves it, and the
compiler, validator and screen sentences all read it.

**"On for everyone" without changing Hickory:** new organizations start from a template whose document says `voicemail_mail: {transcript: true}`
(Connor's "transcripts are basically a must"). Hickory's document says nothing, so nothing is written for it. A value is written to the
engine only when the resolved value is set. Compiler plan gains `transcription`; the writer sets `voicemail_transcription_enabled` only when
it is not None, so a hand-set value survives (the writer writes only the columns a row names, `engine/fusionpbx.py:481-484`, and an adopted
domain must never have a column overwritten by an absent one, D11).

### What church staff see

- **Settings, Voicemail:** "Email each person their voicemail: On." "Include a written transcript: On." One line under it: *Transcripts are
  written automatically by a speech service and can contain mistakes. The recording is always attached.* A **Send a test** button for staff
  (phase 2) that queues a canned message to an address and shows the result in words.
- **Add or Edit user:** the existing Email field; below it, "Voicemail by email: same as organization (on)" and "Transcript: same as
  organization (on)". A user with no address: "No email address, so this person's voicemail stays on the phone. Add one to get it by email."
  Result sentence on Edit: "Pat's voicemail goes to pat@example.org with a transcript."
- **Shared mailboxes:** the address and who it goes to, in the same words. Several recipients are unverified (below).
- Errors in plain words, as in the call-handling plan: "Pat's email address does not look right." Nothing technical (no "SMTP").

### What the email looks like (proposed wording; the templates are FusionPBX's `v_email_templates`, changeable per domain without code)

```
Subject:  Voicemail from Maria Lopez <4125550142> 0:38           (stock subject; keeps the caller and length)
From:     Voicemail <voicemail@<verified Photon sender domain>>

New voicemail for Pat Kim
From:     Maria Lopez, 412 555 0142
Left:     Monday, December 21, 2:14 PM  (38 seconds)

Transcript (automatic, may contain mistakes):
"Hi Pastor Pat, this is Maria. I wanted to ask about Sunday..."

The recording is attached. Do not reply to this message.
```

Native fields available: caller name and number, date, duration, box description (PhotonVox writes the person's name there), domain, the
transcript. The sender name is engine-wide, so one shared sender name for now; a per-church name is a later nicety (whether a domain
setting overrides the engine's `smtp_from_name` is unverified). Reply-To is the sender address, which nobody reads; the template says so.
Whether `photonvox_rw` may write `v_email_templates` is unverified, so Hickory's wording stays stock or is set by hand; Photon-built
engines get templates from Apply.

### Unverified settings questions (each is a read-only check on a scratch engine)

1. Can `voicemail_mail_to` hold several comma-separated addresses (PHPMailer 5.2.28, `address_type=add_address`)? If yes, the address check
   (which refuses `%<>` and quotes) must accept a list; if no, a shared box uses one address the church turns into a list on its side.
2. Does a domain-level setting override the engine-level SMTP and transcribe rows (matters when one engine hosts several churches)?
3. What happens to a message when delete-after-mailing is chosen and the send fails (only needed if a customer asks to delete after mailing;
   the default stays "keep").

## 5. Hickory: adopting with no behavior change until switched on

Facts: ARCHITECTURE §17a (inventory 2026-11-13) found no SMTP host on Hickory's engine and voicemail to email not in use; nothing newer is
documented. The live write role may not write `v_default_settings`; the live read role cannot read `v_voicemail_messages`
(`engine/live/coverage.py`). So PhotonVox can neither set nor see Hickory's mail settings. That is accepted (decision 9 below).

Why nothing changes when this ships: the new fields are absent from Hickory's document, so a publish writes zero rows. **A test is part of
phase 1: a Hickory-shaped document compiles to zero new column writes.**

Order of the switch-on (after the demo, Connor's call on every step; production changes go through him):

0. **One read-only look at CT 600** by Connor or a session he approves: is `email_queue.service` active; is `ffmpeg`/`ffprobe` installed; is the
   transcribe app present; the `email` and `transcribe` default settings; what the local mail listener is; and a count of boxes that already
   have `voicemail_mail_to` set (box and address, not messages). **This must come before step 1:** the moment SMTP exists, any box that
   already has an address starts sending. Blank those on purpose, or accept them knowingly.
1. **Engine settings by hand** (Connor, in FusionPBX Default Settings): install ffmpeg with `--no-install-recommends` (a plain apt install
   once pulled in a kernel image; CT 600 has 4 GB and runs the live phones), the eight `email` rows, the `transcribe` rows, the sender
   domain verified at Postmark. **Still no behavior change:** with no box addresses and no box transcription flags, nothing sends.
2. **Connor's own box first:** add his address on the Users page, publish, leave a real message, read the mail, check the spam folder.
3. **Transcript on for that box:** the flag by hand (FusionPBX voicemail screen) until phase 1 ships the writer column, then from the app.
4. **Everyone else, one person or one organization setting at a time,** with a plain note to the church about the transcript service.

**Rollback:** blank the address on the Users page and publish (stops mail for that person), or turn `transcribe/enabled` off in Default
Settings (stops transcripts engine-wide, mail continues).

## 6. Phased build, with Monday's slice

Hours are agent-hours, my estimates, not measured; Connor's part is listed separately.

### Phase 0: Monday's demo on staging (no code), 6 to 10 agent-hours plus Connor's accounts

Staging is CT 610, never Hickory. The message: *someone leaves a real voicemail on a demo extension; seconds later an email arrives in a real
inbox with the recording attached and the typed-out text in the body.*

Connor, **by Friday 12/18** (DNS and accounts take time): a Postmark server for voicemail and its token; a sender domain or subdomain
verified (DKIM, Return-Path; whether `vox@photonind.com` is already verified at Postmark is unverified, and a separate subdomain keeps this
mail's reputation apart); an OpenAI project key with a spend cap, for staging only; whose inbox receives the mail; who speaks the message,
from what phone.

Agent work: set the staging engine's eight `email` rows (the instance email screen writes them, as proven on staging), install ffmpeg with
`--no-install-recommends`, set `transcribe` enabled, engine `openai`, the key, and the flag on the demo box (by hand in FusionPBX; the app
writer column comes in phase 1). Confirm the transcribe app is on staging (unverified there; it is in the scratch image). Check the staging
engine can reach Postmark and OpenAI (unverified; staging has used Mailpit). **Rehearse Sunday**: a real 15 to 30 second spoken message on
a real phone, no long silence at either end; read the mail, check spam at the chosen inbox, check the text.

| Piece | Proven where |
|---|---|
| Call to mail with recording and caller in the subject | staging, with Mailpit (2026-11-13) |
| Queue to SMTP with a wav attached (96 KB for 6 s) | run on the scratch engine, against a sink |
| Transcript into the mail and the message row | run, against a stand-in server; **real speech and a real vendor: not yet** |
| Postmark SMTP | **never run** |
| Hickory's mail path | **not read** |

So Monday rests on Sunday's rehearsal. **Do not promise it before that passes.** Fallbacks, in order of preference: (1) Postmark and OpenAI;
(2) Mailpit on screen and OpenAI (honest: the mail appears in the Mailpit page, no domain needed); (3) Mailpit and a faster-whisper server on
LXC 800 (measured there: `small.en` about 5x real time on 2 CPUs; needs a throwaway server that returns `verbose_json` segments, not yet
tested with the class); (4) mail with audio only, which shows the "no transcript still sends" behavior but not transcription. The church
admin screen with the two toggles is a mock on Monday (say so); the real settings arrive in phase 1.

What cannot be done by Monday: the app settings (phase 1), the relay and health check (phase 2), anything on Hickory. Phase 1's writer
column is the smallest piece (4 to 6 hours of the 14 to 20) if there is spare capacity, but it competes with the call-handling demo slice
(28 to 36 hours) and is not needed for the demo.

### Phase 1: settings in the document, 14 to 20 agent-hours

`voicemail_mail` at organization, person and shared box; resolver; compiler plan `transcription`; writer sets
`voicemail_transcription_enabled` only when set; `compare.py` reports it; the Hickory zero-write test; the two toggles and the result
sentence on the Settings and Users screens; the new-organization template with transcript on; the address check extended if a list is
allowed; schema and types together. Proof: scratch engine, a publish writes the column and a Hickory-shaped document writes nothing.

### Phase 2: relay, Apply and health, 18 to 26 agent-hours

- **Relay** (10 to 14): OpenAI-shaped endpoint, per-engine token (sealed in the instance record, like `email_password_sealed`), size and rate
  limits, silence check, vendor adapter (OpenAI first), 25 s cap, "Transcript unavailable" answer, no content in logs, per-engine usage count.
  First proof on the scratch engine: the class accepts the placeholder answer and prints it; a stand-in vendor timing out leaves the mail on
  time.
- **Apply** (3 to 4): writes the `transcribe` rows beside the eight `smtp_*` rows; ffmpeg and ffprobe in the engine image or bootstrap; the
  email templates.
- **Health operation** (5 to 8): a counts-only vox-agent operation (email_queue service active, ffmpeg and ffprobe present, queue rows by
  status for 24 hours, count of empty or `0` transcripts) and a monitor rule, because the engine fails silently and PhotonVox cannot read the
  engine's settings on Hickory. A staff **Send a test** button reuses it. Needs a new operation and a read grant on `v_email_queue`
  (Connor's gate, like the other `photonvox_ro` grants).

### Phase 3: Hickory switch-on, 3 to 5 agent-hours plus Connor about an hour

Section 5, after the demo and after Connor says go. The read-only look is first.

### Phase 4: later, each its own decision

Self-hosted transcription behind the relay (8 to 12 hours plus a host that is not CT 600); missed-call email (native `missed_call_app` and
`missed_call_data`, 4 to 6 hours, replaces the "phase 3 missed-call email" item in the call-handling plan); several recipients for shared
boxes (3 to 5 hours if the check in section 4 passes); messages and transcripts inside the app (R2, ARCHITECTURE: vox-agent copies to B2, the
engine already keeps the transcript in `message_transcription`); a managed receiver (option B) only if the app needs Photon to hold the audio
anyway. This plan replaces the call-handling plan's "voicemail-to-email SMTP confirmed" item (its phase 3, question 10).

## 7. Risks

1. **Silent failure** is the biggest. No ffprobe gives "Transcription 0"; an unreachable vendor gives an empty section with no retry; a hung
   vendor delays the mail (read: curl timeout 4500 s). Nobody is told. Mitigation: the relay's hard cap, the health operation, the test button.
2. **PhotonVox cannot see Hickory's mail state** (no read of `v_default_settings`, no write). The screen can say "on" while nothing is sent.
   Mitigation: health operation (counts only), rollout checklist, and the screen's wording that it describes the setting, not delivery.
3. **Turning SMTP on makes existing addresses start sending.** The inventory said no box had one; the importer reads addresses back, so the
   read-only count in section 5 step 0 decides.
4. **Hickory unknowns** (unverified): email_queue running, ffmpeg installed, transcribe app present, what the local mail listener is.
5. **Secrets in plain text per engine:** the Postmark token and the vendor key sit in `v_default_settings`. A Postmark server token can send
   as our verified domain. Mitigation: a Postmark server and an OpenAI project of their own with spend caps; the relay later so the engine
   holds only a revocable token; rotate through the sealed fields.
6. **Multi-customer limits of native:** SMTP and keys are per engine, not per customer; one shared sender domain shares reputation;
   per-customer cost is by engine unless the relay can attribute (the multipart filename may carry the box; unverified); Postmark's activity
   shows subject lines (caller number and name) to anyone on our Postmark account.
7. **Deliverability:** audio attachments up to about 6 MB (base64) from a new sender domain can land in spam at church Microsoft or Google
   mail. Verified domain with DKIM and Return-Path; test to Gmail and Microsoft 365 before Monday; Postmark's message limit (10 MB, memory).
8. **Privacy:** counseling, health and children's content reaches a third-party transcriber and an inbox. Disclosure in the admin screen and
   terms; transcript switchable per organization and person; relay keeps nothing; self-hosted path ready. Whisper invents text on silence or
   noise (memory), so the transcript is labeled automatic and the audio is always attached. Messages under 2 seconds give an empty transcript (run).
9. **Accuracy on 8 kHz phone audio, names, scripture and jargon is unmeasured.** Run a real-speech test before choosing the default model.
10. **Do not use the native Google, Azure or Watson classes.** Google's never parses its reply (always returns `"false"`) and the v2 branch
    needs the gcloud CLI on the engine; Azure and Watson are legacy-looking and untested. Other vendors (Deepgram, AssemblyAI, Google STT,
    AWS) can sit behind the relay; AWS Transcribe's default of using content to improve its services (docs 2026-12-17) is the worst for this
    content; Groq's speech data terms were not confirmed.
11. **Writer drift:** `voicemail_file` is NULL when no address is set; the new column must write nothing when unset, or the next publish
    changes Hickory quietly. Covered by the phase 1 test.
12. **The plan rests on reading and on the scratch runs.** None of the proofs in section 6 that say "not yet" has been run; staging has not
    sent to Postmark or called a real vendor.

## 8. Decisions for Connor (about five minutes)

My recommendation is yes on each unless noted.

1. **Approach:** native delivery, native transcribe feature, a Photon relay in front of the vendor (phase 2). Not the managed receiver.
2. **Monday:** staging only, Postmark and OpenAI straight, hand-set. If the Friday items are not in place, show Mailpit with OpenAI (fallback 2) and say so.
3. **Friday 12/18, from you:** a Postmark server for voicemail and its token; a verified sender domain (recommend a new subdomain, your pick of
   name); an OpenAI project key with a spend cap for staging; whose inbox gets the demo mail; who speaks the demo message and from which phone.
4. **Vendor for real church voicemail:** OpenAI `whisper-1` behind the relay with a plain disclosure to the church, request zero data
   retention; self-hosted later for any customer who wants nothing to leave Photon. Or tell me Hickory must start self-hosted (then Hickory
   waits for phase 4). Demo messages are made-up.
5. **Default for new churches:** transcript on (through the new-organization template). Hickory stays as it is until you change it.
6. **Keep the message on the engine after emailing** (the phone's voicemail button keeps working). Delete-after-mailing is offered only on request.
7. **Hickory:** one read-only look at CT 600 (section 5 step 0), then you hand-set the engine settings after the demo, your own box first.
8. **Shared boxes:** one address now; several recipients only after the scratch check passes.
9. **Keep `photonvox_rw` unable to write settings.** Hickory's settings are a one-time hand job; Photon-built engines get them from Apply.
