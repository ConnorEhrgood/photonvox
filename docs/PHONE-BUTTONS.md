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
- **Without a restart?** **Not documented.** GDMS's guide says "Certain tasks and device setting changes can cause a device to reboot", never which. So the page says that a phone may restart, and PhotonVox waits while a phone is on
  a call (`device/account/status`, `callStatus`). The bench answers it.
- **An offline phone:** PhotonVox waits and sends when it is back, for a week. It doesn't hand the file to GDMS meanwhile, so it can still be taken back.
- **Reading back: the API can't.** Its 64 calls have none that returns a phone's settings. GDMS's **web page** can: "Synchronize Device Local Configuration [...] will synchronize all the account configurations and parameters of the
  current device to the GDMS server". Somebody can look there, by hand, before a phone's buttons are replaced. Mind its next sentence: "If the device's parameter configuration conflicts with the server's
  configuration, the device's local configuration prevails."
- **People can change buttons on the phone itself** by holding a key ("Allow Programmable Key Configuration via LCD", on by default). PhotonVox never sees it, and the page says so.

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
| none | PhotonVox never put buttons on it and **doesn't know what is on it**. It isn't ticked beforehand, and its tick says that what is there is replaced |
| waiting | confirmed, not sent: the phone is offline, on a call, or GDMS doesn't answer |
| sent | GDMS took them; the phone hasn't been seen to have them. After a quarter of an hour: "not confirmed, look at the phone" |
| done | GDMS says the phone is up to date and took settings after ours were sent |
| failed, taken back | with the reason |

Refused, with a sentence: phones PhotonVox hasn't taken over yet, safety lines, phones without a user, being added or removed, or of an unknown model.

**An organization that never opens the page** has no rows, and nothing looks at its phones. With the setting off the worker doesn't even ask.

**Yealink (feature/yealink, docs/YEALINK.md section 5).** The same layouts and rules. Its phones fetch their settings, so nothing is sent. Tried on 2026-12-24 with that branch at b9ef154: a list of `Key` from here goes through its writer
(`yealink/buttons.py` `lines`) as it is, side modules too. When both are merged:
1. `buttons_of(db, phone)` in `phones/yealink.py` returns `service.keys_for(db, phone)`: what somebody confirmed for that phone, nothing newer. The provisional `Button` goes. A phone nobody confirmed anything for gets its own line, as now.
2. A `Shape` for each model from its catalog (T46S: `Block(5, 4, 3)` and `Block(10, 10, 2)` for an EXP40; T42S: `Block(3, 2, 3)`). Until then the page says that it doesn't know the buttons of that phone, and nothing can be put on it.
3. `run_one` for such a phone: no writer; "sent" when it is confirmed, "done" when the phone has fetched its file since.
4. The page says for a Yealink that a key somebody changed on the phone itself wins over ours until it is cleared there. Its writer leaves out the label of the line on key 1.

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
- **A restart is a minute without 911.** The page says it before anybody confirms, and PhotonVox doesn't send during a call.

## 6. What is on phones today

Hickory Church's phones have buttons somebody set by hand. PhotonVox can't read them, so it says "PhotonVox doesn't know what is on this phone's buttons", offers no "all phones" tick for them, and replaces nothing without that phone's own tick. Phones not taken over yet get none at all. Before the first time: look
at each phone or in GDMS's web page (section 1), build the same buttons here, compare with Preview, then one phone.

## 7. On the bench, before any customer

A GRP2602 and a GRP2612 on the staging phone system, GDMS organization "PhotonVox staging", somebody beside them. `PHONE_BUTTONS=<that organization>`. Never dial 911; 933 only where docs/911-SECOND-WAY-OUT.md allows it.

| # | Do | Look for |
|---|---|---|
| 1 | GRP2602: everybody's layout with 2 = a colleague's status, 3 = Park 1, 4 = voicemail, 5 = speed dial. Put on | How long until the phone has it. **Does it restart?** Does the page reach "On the phone" (does `isSynchronized` go to 1 and `lastTime` change?), or stay "not confirmed" |
| 2 | The keys | Key 1 the line, 2 beside it, 3 and 4 on page 2? Labels cut where? |
| 3 | GRP2612: 1 to 16 with labels "1".."16" (speed dials) | Is 3 the top right one, 5 the first of page 2? If not, `shapes.py` |
| 4 | The colleague calls somebody, hangs up, is called | Lamp red, green, blinking. **Does the phone show who they talk to?** (it must not) |
| 5 | Press the lamp while they ring | It calls them. It must not say "480" or try `**` |
| 6 | During a call press Park 1; on the other phone press it | Parked, lamp red on both, taken back, lamp green. Then the same with CallPark (mode 9) if it fails |
| 7 | Transfer during a call; page a group; voicemail | Each does what it says |
| 8 | **On a call, a second call in and a second call out** (key 1 only) | Both possible on each model (account mode). Then put the call on hold and dial 933's stand-in from the keypad |
| 9 | Change a key by holding it on the phone. Then put the same layout on again | What the page can't see; the key is ours again |
| 10 | Take keys away: put a layout with 2 only | 3 to 8 are empty, not left over |
| 11 | Unplug the phone, put buttons on, plug it in after 10 minutes | "Phone is offline", then sent |
| 12 | Put buttons on during a call | It waits; sent within a minute or two after the call |
| 13 | `&`, `<`, `é` in a label | Shown right |
| 14 | A GRP2650 with a GBX20 when there is one | Module keys, and emptied again |

Write the answers here and in `shapes.py`, and the fake GDMS (`_configure`, `config_reaches`) as the real one behaves.

## 8. Deploying, and the way back

Migration 0034: three new tables, nothing else. It follows 0031 here; merged after 0032 (feature/911-backup) and 0033 (feature/yealink), its `down_revision` becomes `0033`. **Order:** migration, API and worker, web; the setting last, for one test organization. Older code beside it never looks at the tables. An older web app doesn't show the page. **Back:** empty `PHONE_BUTTONS`: nothing more is sent, what waits stays
waiting, the phones keep their buttons. `downgrade 0031` drops the layouts. No button on a phone goes back by itself: put an earlier version on it.

## 9. Not built

Reading a phone's buttons; answering for a colleague and intercom (the engine); templates and cloning of layouts between customers; transfer straight to somebody's voicemail; locking keys on the phone; choosing a time ("tonight") for the sending; a warning when very many phones watch one person.
