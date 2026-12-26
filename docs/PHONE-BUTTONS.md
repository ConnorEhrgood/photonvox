# The buttons on desk phones

Written 2026-12-23. **Built on branch `feature/phone-buttons`, behind a setting that is off (`PHONE_BUTTONS`). Tested against the fake GDMS only: no real phone, engine or GDMS account has been
touched.** Section 7 is the list for the bench, and it comes before any customer.

A page where people say what the buttons on the desk phones do: a colleague's status, speed dials, parked calls, voicemail, transfer, paging. For everybody, for a site, for a phone model, or for one
person. It draws the real phone. **Saving changes no phone.** Somebody then puts the buttons on the phones, phone by phone, and the page follows each one.

| Where | What |
|---|---|
| `api/app/buttons/model.py` | what a button is, whatever the make |
| `api/app/buttons/shapes.py` | which buttons each phone model has, and where |
| `api/app/buttons/rules.py` | what may be on a button, which layout wins, what one phone gets (critical) |
| `api/app/buttons/grandstream.py` | a phone's buttons as a Grandstream takes them (critical) |
| `api/app/buttons/service.py` | versions, one person's yes for one phone, and the way there (critical) |
| `api/app/routes/buttons.py` | who may what (critical) |
| `web/src/pages/Buttons.tsx`, `web/src/components/{ButtonsEditor,PhonePicture,ButtonFields,PutOnPhones,MyButtons}.tsx` | the page, and My phone's part |

**Settings.** `PHONE_BUTTONS`: empty (nobody, the default), `all`, or organization ids. `PHONE_BUTTONS_ENGINE`: what Photon has added to every engine (`pickup`, `intercom`; section 4), empty until
then. A word that means nothing stops the start in production.

## 1. What the phones have, and how a button is set

Read 2026-12-23. **From Grandstream:** the [VPK guide](https://documentation.grandstream.com/knowledge-base/grp26xx-vpk-virtual-multi-purpose-keys-guide/) and its
[older one for the GRP260x](https://www.grandstream.com/hubfs/Product_Documentation/GRP260X_VPK_Guide.pdf), the administration guides
([GRP260x](https://documentation.grandstream.com/knowledge-base/grp260x-series-administration-guide/),
[GRP261x to 2670](https://documentation.grandstream.com/knowledge-base/grp261x-grp262x-grp263x-series-administration-guide/)), the
[comparison chart](https://www.grandstream.com/hubfs/PartnerConnect/Comparison%20Charts/GRP261x%20IP%20Phone%20Master%20Comparison%20Chart.pdf), the
[GDMS user guide](https://documentation.grandstream.com/knowledge-base/gdms-user-guide/) and [API reference](https://doc.grandstream.dev/GDMS-API/EN/), and the
[configuration templates](https://www.grandstream.com/support/tools) of 2026-12-15 (GRP260x 1.0.7.74, GRP26xx 1.0.15.23), which list every parameter.

### The keys

A GRP26xx has a few keys beside its screen and shows them on **four pages**: "Fixed VPKs are the hard line keys on each phone model; their default mode is 'Line' and support all other modes". "Dynamic VPK
are virtual keys that can be added by users" and "support all available modes [...] except LINE, Shared Line modes". Left column first, then the right one, then the next page.

| Model | Keys at once (left + right) | All pages | Of them a line | On its body | Side module |
|---|---|---|---|---|---|
| **GRP2602** (P, W, G) | 2 + 0 | **8** | 4 | | |
| GRP2603 | 3 + 0 | 12 | 6 | | |
| GRP2604 | 3 + 0 | 12 | 6 | 10, paper labels | |
| GRP2610 / GRP2611G | 2 + 0 / 3 + 0 | 8 / 12 | 2 / 3 | | |
| **GRP2612** (P, W, G) | 2 + 2 | **16** | 4 | | |
| GRP2613 | 3 + 3 | 24 | 6 | | |
| GRP2614 | 4 + 0 | 16 | 4 | 24 on a second screen (8 × 3 pages) | |
| GRP2615 | 5 + 5 | 40 | 5 | | GBX20, up to 4 |
| GRP2616 | 6 + 0 | 24 | 6 | 24 on a second screen (8 × 3 pages) | |
| GRP2624 | 4 + 4 | 32 | 4 | | GBX20, up to 4 |
| GRP2634 | 4 + 4 | 32 | 4 | 10, paper labels | |
| GRP2636 | 6 + 6 | 48 | 12 | 24, paper labels | |
| GRP2650 | 7 + 7 | 56 | 12 | | GBX20, up to 4 |
| GRP2670 (touch) | 6 + 6 | 48 | 12 | | GBX20, up to 4 |

- A **GBX20** has 20 keys on 2 pages: 40. Neither GDMS nor the engine says whether one is plugged in, so a layout says it by using its keys.
- Where the guide and the template disagree on how many keys can be a line (GRP2615, 2624, 2634, 2650), the smaller number is used.
- "GRP2602G", "GRP2612W" are the same phone here. GRP2601, the "Pro" and "Lite" models, cordless, adapters and speakers are not known: the page says so and sends them nothing.

### One key is four settings

Mode, account, label ("Description", 32 characters), value. The numbers are the same on every model: `contract/gdms/grandstream-keys.json` has all 240, taken from the templates by a script, and a test compares
the code with it.

| Button | Mode | Value | |
|---|---|---|---|
| the phone's line | 31 Line | | key 1 always |
| a colleague's status | 1 BLF | the extension | |
| speed dial, paging group | 0 Speed Dial | the extension, `1` and ten digits, or `011...` | |
| parked calls | 16 Monitored Call Park | `park+*5901` to `park+*5999` | not `*5901`: "If Value field has leading star code like *xx, the phone will not send SUBSCRIBE to the server", so no lamp |
| voicemail | 6 Voice Mail | `*97` | |
| transfer | 8 Transfer | as speed dial | "blind transfer [...] during the call" |
| intercom | 10 Intercom | the extension | not offered yet (section 4) |
| nothing | -1 None | | |

**Every key is written each time, also the empty ones:** "Even if a Dynamic VPK has mode set to None, it should be added in sequence. Skipping one will remove everything after that VPK." So the file
replaces all of a phone's buttons.

**Four settings go with them, and no other:**

| Setting | Why |
|---|---|
| `P8369` = 2, account mode | In line mode, which a GRP260x comes in, "the amount of VPKs will be the amount of lines you can have". A phone with one line key and seven lamps could then not start a second call, to 911 for one, while the first is on hold |
| `P6752` = 2, no pickup by BLF key (1 with `P1347` = `**` once the engine has pickup) | At the default a press on a **ringing** colleague dials `**101`, which our phone systems leave out on purpose |
| `P8374` = 1, hide the remote status | Otherwise "The VPK will flash between the Caller ID and the BLF account": the lamp would tell who the colleague is talking to |

### Through GDMS

- **What we use:** `POST device/config/xml`, one phone, `applyConfig` true: the call that was proven on a real speaker on 2026-12-21 (GDMS.md, section 10). Not used: model and group templates (made by hand in GDMS's web page;
  the API only pushes them), and a file for a whole site (it would reach phones nobody confirmed).
- **Without a restart? By Grandstream's documents yes, on a real phone not proven.** "Downloaded configuration files are applied immediately without reboot" ([provisioning guide](https://documentation.grandstream.com/knowledge-base/sip-device-provisioning-guide/)).
  A phone restarts for a file only when a setting in it needs that, or when the file says `P22421` = 1 ("Provision config force reboot", default 0; both administration guides), and then "if there is an active call, the phone will wait until it is finished".
  None of our settings is described as needing one. But GDMS's guide says "Certain tasks and device setting changes can cause a device to reboot", never which, and nobody has seen our file arrive. So until the bench has, the page says that a phone
  may restart, and PhotonVox waits while a phone is on a call (`device/account/status`, `callStatus`: Connecting, Calling, Ringing, Hold, InCall, Idle or Disconnecting; empty where GDMS doesn't know, and then PhotonVox doesn't wait).
  **The bench reads it off:** GDMS's `device/detail` gives `rebootTime`, and the phone's own page its "System Up Time".
- **"On the phone"** means that `isSynchronized` is 1 and `lastTime` changed. The API reference calls `lastTime` the "Last configuration time", and the user guide says that while changes are being pushed a device is "Synchronizing".
- **"Upload limit"** (50023) is one of this call's errors, with no number given anywhere. PhotonVox tries again later, up to eight times. One sign-in serves all phones of a turn; about four calls for each phone.
- **An offline phone:** PhotonVox waits and sends when it is back, for a week. It doesn't hand the file to GDMS meanwhile, so it can still be taken back.
- **Reading back: the API can't.** Its 64 calls have none that returns a phone's settings. GDMS's **web page** can: "Synchronize Device Local Configuration [...] will synchronize all the account configurations and parameters of the
  current device to the GDMS server". Somebody can look there, by hand, before a phone's buttons are replaced. Mind its next sentence: "If the device's parameter configuration conflicts with the server's
  configuration, the device's local configuration prevails."
- **People can change buttons on the phone itself** by holding a key ("Allow Programmable Key Configuration via LCD", on by default). PhotonVox never sees it, and the page says so.
  So no phone is ticked beforehand, not even one that has our buttons, and the dialog says that such a button is replaced too. Whether GDMS itself puts ours back at some later push isn't known (bench step 13).
- **A lock on the phone itself:** "User Protection" (`P9996`, off by default, on the phone's page under Maintenance): "P-values configured by the user are not changed by provisioning or provider updates". Where it is on, our buttons don't get past a key somebody set by hand, and the page says
  "On the phone" all the same. It is also the surest way to keep a phone's buttons as they are: switch it on there.
- **Looking before replacing:** the phone's own page lists every key (Status > Programmable Keys Status on a GRP261x and up). From firmware 1.0.13.21 GDMS opens that page from anywhere ("Remote Access to Web UI").

### Older firmware

Grandstream doesn't say what a phone does with a setting its firmware doesn't know. Most likely it ignores it, and GDMS says "synchronized" all the same: **the page would say "On the phone" and be wrong.** From the version histories in the administration guides:

| Phones | From | What |
|---|---|---|
| GRP2602, 2603, 2604 | 1.0.1.50 | keys beside the screen can be set at all |
| | 1.0.7.63 (beta), 1.0.7.64 | a lamp or a parked call on another page shows on the page one looks at: matters most on a GRP2602, which shows two keys at a time |
| GRP2610 to 2670 | the first | the history names none of our kinds or settings as added later |

Checked against the templates 1.0.7.74 (GRP260x), 1.0.13.127 and 1.0.15.23 (GRP26xx): the same numbers in all of them, for every key of every model. **Update a phone's firmware before its first buttons.**

## 2. The layouts

A layout is a list of places and what they do: `{"2": {"kind": "watch", "person": "u-ada"}, "3": {"kind": "park", "slot": 1}}`. `1`, `2`... are the keys beside the screen through all pages, `e1`... those on the body, `m1.1`...
those of a side module. It says nothing about any make.

**Which one wins:** everybody's, then the site's, then the phone model's, then the person's, **button by button**. A place a layout leaves out is "the same as everybody"; `none` is an empty button, which is something else.
A button names a person or a paging group by PhotonVox's key, never by an extension: after a new extension or name, the page shows that the phone has something else than it would get now, and sends nothing by itself. (The key is made from the name: somebody new with the name of somebody who left finds that person's buttons.)

**Versions.** Each save of a layout is a new row (`button_layout`): who, when, what. The API's database role can add versions and can't change or delete one. An earlier one can be used again. Two people at the same layout: the
second is told, and nothing is lost. The layouts are kept beside the phone system's document, not inside it: a button changes nothing on the engine, so it needs no publish, isn't held by a hold, and an older PhotonVox still reads every document.

**Who may:** everybody's and a model's layout, and the two choices below: whoever builds in the whole organization. A site's or a person's: whoever builds at that site. Putting them on a phone: `vox.phone.control` at the
phone's site. **A person's own:** only while the organization allows it (off by default), for a line an admin linked to them; under My phone.

## 3. The way to a phone

`service.approve` is the only one: a person's yes for one phone, on exactly what they were shown (a fingerprint goes along). What was confirmed is kept (`phone_buttons.keys`), and that is what is sent, whatever is saved or
published in the meantime.

| State | Means |
|---|---|
| none | PhotonVox never put buttons on it and **doesn't know what is on it**. Its tick says that what is there is replaced. A phone that is removed and added again, or a new one in its place, begins here |
| waiting | confirmed, not sent: the phone is offline, on a call, or GDMS doesn't answer or takes no more just now |
| sent | GDMS took them; the phone hasn't been seen to have them. After a quarter of an hour: "not confirmed, look at the phone" |
| done | GDMS says the phone is up to date and took settings after ours were sent. It can get the same ones again, for when somebody changed a key on the phone |
| failed, taken back | with the reason |

Refused, with a sentence: phones PhotonVox hasn't taken over yet, safety lines, phones without a user, being added or removed, or of an unknown model.

**An organization that never opens the page** has no rows, and nothing looks at its phones. With the setting off the worker doesn't even ask.

**Yealink (feature/yealink, docs/YEALINK.md section 5).** The same layouts and rules. Its phones fetch their settings, so nothing is sent. Tried on 2026-12-24 with that branch at b9ef154: a list of `Key` from here goes through its writer
(`yealink/buttons.py` `lines`) as it is, side modules too. When both are merged:
1. `buttons_of` in `phones/yealink.py` returns `service.keys_for(db, phone)`: what somebody confirmed for that phone, nothing newer. **Buttons never keep a phone from its file:** a key its writer has no form for would, and the phone would have no line and no 911. So such a yes isn't
   taken, and what can't be written later is left out, with the reason on the page.
2. A `Shape` for each model from its catalog. Until then the page says that it doesn't know the buttons of that phone, and nothing can be put on it. Steps 1 to 3 belong together: a Yealink with a shape and without step 3 would be "failed" after eight tries at GDMS while its file already holds the buttons.
3. `run_one` for such a phone: "waiting" until it has fetched its file since somebody confirmed, then "done". Never "sent", so it can be taken back until then. PHONE_BUTTONS off: what waits stays out of the file.
4. The page says for a Yealink that it fetches them at night or when it starts, and that a key somebody changed on the phone itself wins over ours until it is cleared there.

All four are written and tested on branch `trial/phone-buttons-yealink` (one commit after the merge).

## 4. The engine

Described here, changed nowhere. Read in FreeSWITCH 1.11.1's source (`sofia_presence.c`, `mod_valet_parking.c`) and FusionPBX 5.5.12's dial plans.

| What a button needs | On our engines |
|---|---|
| A colleague's status: the phone asks (`SUBSCRIBE`, event `dialog`) and is told each change (`NOTIFY`) | **Works**: `manage-presence` is on, and staging's regression run includes a busy lamp (ENGINE-CHAT-OFF.md). It must ask with its password (`auth-subscriptions`, on by default) |
| Parked calls with a lamp | **Should work**: FusionPBX's `park+*5901` to `*5999`; parking tells whoever watches `park+*59xx`. Not on a phone system taken over in place unless its standard features were added |
| Voicemail, paging groups, speed dial, transfer | **Work**: numbers the phone system has today |
| **Answering for a ringing colleague** | **Not there.** `**<extension>` was left out on purpose (Connor, 2026-12-12: no taking another's calls). To offer it: a dial plan of our own, `**` and an extension of the same phone system, ringing calls only, never one to or from the emergency route, and only while the organization has it on (`features.intercept` exists). Not FusionPBX's `intercept.lua`: it takes any call whose id a header names (ENGINE.md) |
| **Intercom to one phone** | **Not there.** `*8<extension>` asks for a PIN nobody has, and the phone's own intercom sends a header (`Alert-Info`) that FreeSWITCH doesn't pass on. To offer it: a dial plan of ours that calls the phone with auto-answer, muted at first |

**Privacy.**
- *Inside the organization:* a button can only name people of the same phone system. An admin can list people whose status nobody sees (`private_people`). That is a rule of the page: somebody with a phone's own web page could still ask the engine.
- *Who they talk to:* the engine tells the phone the other side's number and name; `P8374` only keeps the phone from showing it. To not send it at all: the channel variable `presence_privacy=true` in each phone system (then the far side is "Anonymous").
- ***Between organizations, to be checked on staging:*** by its source, FreeSWITCH checks the password of whoever asks, **not that they ask about their own organization**. A phone with a valid password could watch `102@another-domain` on the same engine. That is so
  today, without this page, which never writes such a button. Test: a SIPp phone of one staging domain subscribes to an extension of another. If it is told, it needs a fix of its own (a check in front of the engine, or in it).

**Load at 500 phones (worked out, not measured).** Each lamp is a subscription the phone renews every hour, asked twice because of the password.

| 500 phones | Subscriptions | Renewals | Messages about calls (4 calls per phone in the busy hour) |
|---|---|---|---|
| 10 lamps each | 5,000 | about 3 a second | about 20 a second, 100 at peaks |
| 40 lamps each | 20,000 | about 11 a second | about 90 a second, 400 at peaks |
| **everybody watches reception** | 500 for one person | | each of its calls: **3 bursts of 500 at once** |

FreeSWITCH does all of this in one thread, with a database query for each change, and drops events when its queue is full (`switch_queue_trypush`): lamps would then be late or wrong; calls would not. The last row is the one to watch, and one button for everybody makes it. After the
engine or its SIP profile restarts, lamps can stay dark until each phone's next renewal, up to an hour. **Before an organization over about 100 phones:** SIPp on staging, 500 phones with 10 and with 40 lamps, one of them watched by all, calls at 1 a second, and look at the lamps' delay
and the engine's processor. If restarts matter, `force-subscription-expires` 600 (six times the renewals).

## 5. 911

- **No button dials 911**, 933, 988, 112 or any N11 number, in any form (`9911`, `*67911`, `1911`): refused while one types, when a layout is saved, when a phone's keys are worked out, and once more on what is about to be sent (`rules.guard`). A speed dial
  is a whole outside number or a colleague by name; star codes can't be typed at all. Why refuse: a button is pressed by mistake; it would skip the app's and the keypad's care; and nobody should learn to look for it.
- **No label says 911 or 988** either: in an emergency somebody would press it and reach the wrong place.
- **An extension 112** can exist, but isn't put on a button: many phones treat 112 as an emergency number.
- **The keypad is untouched.** The file can hold only the keys' settings and the four above (`grandstream.ALLOWED`); a test names what must never be there: dial plan, account, emergency numbers, keypad keys. Key 1 is always the phone's line, and account mode keeps a second call possible.
- **A restart is a minute without 911.** The page says it before anybody confirms, asks for a few phones at a time, and PhotonVox doesn't send during a call.
- **Not to be seen from here:** a colleague who forwarded their own extension to 911, with `*72` or on their phone. Any call to them would go there then, from the keypad as from a button. PhotonVox's own call rules can't do it (they know no outside numbers); whether the engine's `*72` refuses 911
  is to be looked up in its script and closed there, for every call, not on this page.

## 6. What is on phones today

Hickory Church's phones have buttons somebody set by hand. PhotonVox can't read them, so it says "PhotonVox doesn't know what is on this phone's buttons", offers no "all phones" tick for them, and replaces nothing without that phone's own tick. Phones not taken over yet get none at all. Before the first time: look
at each phone or in GDMS's web page (section 1), build the same buttons here, compare with Preview, then one phone.

## 7. On the bench, before any customer

About two and a half hours, one person at the phones. **Never dial 911, 933, 988, 112 or an N11 number.** Staging only: the staging phone system, GDMS organization "PhotonVox staging".

**Before**
1. A GRP2602 and a GRP2612, new or factory reset, on one switch with a laptop. Update both in GDMS (Device > VoIP Device > Upgrade firmware) to the newest version and write it down (the GRP2602 at least 1.0.7.64).
2. Staging's `.env`: `PHONE_BUTTONS=<id of the test organization>`, then restart API and worker. In PhotonVox add the GRP2602 for "Bench One" (extension 101) and the GRP2612 for "Bench Two" (102); a third phone or the browser softphone is
   "Bench Three" (103). Add a paging group "Bench" (150) with 101 and 102. Publish. Wait until both phones show their line.
3. On the laptop open each phone's own page (`https://<its address>`, admin password from GDMS). Leave two tabs open for each: Status > System Info ("System Up Time") and Status > Programmable Keys Status (GRP2612), or Settings > Programmable Keys (GRP2602).
4. Start `ping <address>` for both phones in two windows, with a time stamp (`ping -D`).

**A. Does it restart, and does the page hear of it? (GRP2602)**
1. Write down its System Up Time. On the phone, hold key 2 and make it a speed dial to 103, labeled "By hand".
2. PhotonVox, Phones > Phone buttons > Everybody, shown on a GRP2602: button 2 = Bench Two's status, 3 = parked calls 1, 4 = voicemail, 5 = speed dial to 103, 6 = page "Bench", 7 = transfer to 103, 8 = Bench Three's status with the label `R&D <é>` (the page must refuse
   `<` and `>`; then `R&D é`). Save. **Expect:** nothing changes on either phone, for two minutes.
3. Tick Bench One, read the dialog aloud: it must say that what is there is replaced. "Put them on the phone". Note the second. Watch the phone's screen, not the page.
4. **Write down:** seconds until the keys change; whether the screen went dark or showed the start picture; pings lost; System Up Time again (smaller than before = it restarted).
5. **Write down** what the page says after 1, 5 and 16 minutes: "On the phone", or "Not confirmed". If "Not confirmed": in GDMS look at the device's "Synchronizing" mark and last configuration time, and note both.
6. Again with Bench One **on a call to 103** (change button 5 first and save): **expect** "Waiting: the phone is on a call" within seconds and no change on the phone. Hang up. **Expect** the buttons within two minutes. If it was sent during the call: does the call survive? Note what
   GDMS shows as the call's state meanwhile, and how late.

**B. The keys (GRP2602)**
7. Page 1 shows the line and "Bench Two"; page 2 "Park 1" and "Voicemail"; page 3 "Bench Three" (103) and "Bench"; page 4 the transfer and "R&D é". Write down where a label is cut. "By hand" is gone.
8. Bench Two calls 103, talks, hangs up, is called by 103. **Expect** lamp red, green, blinking red. **The screen must not show whom Bench Two talks to.** Do it again while the GRP2602 shows page 2: does page 1's lamp show?
9. While Bench Two rings, press its lamp. **Expect** a call to 102 (busy or a second call). It must not dial `**` or `**101`.
10. Talk to 103, press Park 1. **Expect** 103 hears music and the lamp is red. Press it on the GRP2612 (section D) or again here: the call is back, the lamp green. If it doesn't park, set the key to CallPark (9) on the phone's page, try once more, and write down which works.
11. During a call press the transfer key: 103 gets the caller at once. Press "Bench": both phones speak. Press "Voicemail": the greeting of 101's box.
12. **Two calls with one line key:** talk to 103, put the call on hold, lift and dial 102 on the keypad: it must ring. Then, during a call, let 102 call 101: it must show. (This is what a second call to 911 needs. It must never be tried with 911.)

**C. By hand, and back (GRP2602)**
13. Hold key 2, make it a speed dial again. In PhotonVox change only this phone's name (Users, "Bench One B", publish) and wait 10 minutes. **Write down:** does key 2 change back by itself? (If it does, GDMS sends our buttons along with other things.)
14. PhotonVox still says "On the phone": that is the known gap. Tick the phone and put the same buttons on again. **Expect** the dialog's sentence about buttons changed on the phone, then our key 2.
15. Settings on the phone's page: Maintenance > Upgrade and Provisioning > User Protection on. Change key 2 by hand, put the buttons on again. **Expect** key 2 stays by hand (and the page wrongly says "On the phone"). Switch it off again.
16. Clear everything but button 2 (Everybody), save, put on. **Expect** keys 3 to 8 empty, no label left over.
17. Unplug the phone, change button 3, put on: "Phone is offline". Take it back. Plug in: nothing changes. Put on again unplugged, plug in after 10 minutes: it comes within 10 minutes.

**D. GRP2612**
18. One phone model > GRP2612: buttons 2 to 16 are speed dials to 103 with the labels "2" to "16". Save, put on (note the restart as in A3 to A4).
19. **Write down** the picture of all four pages: is 2 below the line, 3 at the top right, 4 below it, 5 at the top left of page 2? If not, the order in `api/app/buttons/shapes.py` is wrong.
20. Clear that layout, put on. Repeat 8, 10 and 12 on this phone. It comes in account mode already, so 12 must work before and after.
21. Take the phone away (Remove), add it again. **Expect** "Not known", no tick, and the question about replacing.

**E. Only when there is one:** GRP2650 with a GBX20: a button on module 1 page 2, then none on it: it must be empty again.

**After:** write the answers here, in `shapes.py` and in the fake GDMS (`_configure`, `config_reaches`, `call_status`). If no phone restarted in A, D and 14: take the sentence about a restart out of the page (`RESTART_WORDS`). If one did: keep it, and send in the evening (section 9) before any
customer gets this.

## 8. Deploying, and the way back

Migration 0034: three new tables, nothing else. It follows 0031 here; merged after 0032 (feature/911-backup) and 0033 (feature/yealink), its `down_revision` becomes `0033`. **Order:** migration, API and worker, web; the setting last, for one test organization. Older code beside it never looks at the tables. An older web app doesn't show the page. **Back:** empty `PHONE_BUTTONS`: nothing more is sent, what waits stays
waiting, the phones keep their buttons. `downgrade 0031` drops the layouts. No button on a phone goes back by itself: put an earlier version on it.

## 9. Not built

Reading a phone's buttons; answering for a colleague and intercom (the engine); templates and cloning of layouts between customers; transfer straight to somebody's voicemail; locking keys on the phone; choosing a time ("tonight") for the sending; a warning when very many phones watch one person.
