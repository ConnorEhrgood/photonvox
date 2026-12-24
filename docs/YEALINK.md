# PhotonVox and Yealink phones

Written 2026-12-23, reviewed 2026-12-24. **Built on branch `feature/yealink`, behind a setting that is off (`YEALINK_PHONES`). No real phone and no Yealink account has been used
yet**: section 9 is the list for the bench, and nothing here goes to a customer before it is done.

**In short.** PhotonVox writes a Yealink phone's settings itself and serves them over HTTPS from an address only that phone has. Yealink's cloud is used for
one thing: a phone that is new, or was reset, asks Yealink where to go, and is sent to PhotonVox. A phone that is on somebody's desk already needs neither a
reset nor a visit: the provider it comes from changes three settings, and the phone comes over by itself.

| | Grandstream | Yealink |
|---|---|---|
| Who holds the phone's settings | Grandstream's GDMS; PhotonVox tells it by API | PhotonVox. Written when the phone asks, kept nowhere |
| Who else has the SIP password | GDMS | nobody |
| A new phone finds them by | GDMS, by MAC address and serial | Yealink's redirect service (RPS), by MAC address and serial |
| A phone from another provider | that provider releases it in GDMS, then a reset | that provider points it here (section 7) |
| A change reaches the phone | when GDMS pushes it | at night, or when the phone is restarted |
| Reset, restart from PhotonVox | yes | no (section 6.7) |
| Extension, 911, password on removal, monitoring | the same rules and the same code | the same rules and the same code |

## 1. Why our own files, and not Yealink's cloud

Three ways were possible.

| Way | For | Against |
|---|---|---|
| **Our own files, RPS only to send new phones here** (built) | No SIP password leaves us. Works for phones that are on the desk already, whoever's cloud they are in. Free. A name, extension or password that changes is right at the phone's next look, with nothing to push. Works for every model with the same file | Nothing can be done to a phone at once: no restart or reset from here, and "is it plugged in" is only the engine's word |
| Yealink's management cloud (YMCS) as we use GDMS | Restart, reset, firmware and "online" by API | It would hold the SIP passwords. The phone has to be reset or told about YMCS first, so it doesn't help a phone that is on a desk. Free up to 1,000 devices "for 3 years", then $9.90 a device a year |
| FusionPBX's own provisioning | It exists | Its files are found by MAC address alone, on the engine, which is on the internet only for calls (ARCHITECTURE §15) |

The second can be added to the first later, for restart and reset: YMCS runs beside a provisioning server of one's own, with five lines in the same file
([Yealink, "Connect SIP, Wi-Fi, DECT, 4G and Conference Phones"](https://support.yealink.com/document-detail/9a0a6940555142af8933079bf6cf410f)).

**The same "phone", two providers.** `phone.vendor` says whose a phone is, and `app/phones/provider.py` is what both providers fit: add, remove, and what it
knows of a phone. GDMS is one (`app/phones/enroll.py`), our files the other (`app/phones/yealink.py`). The 911 rule, who may add a phone where, the password that
dies when a phone is removed and the engine's "registered" are the same code for both.

## 2. What Yealink's documents say (read 2026-12-23)

### 2.1 How a phone fetches its settings

- **Order:** `<mac>.boot` (the MAC in lower case); without one, `y000000000000.boot`; without that, `y0000000000NN.cfg` (one per model) and then `<mac>.cfg`
  ([Auto Provisioning Guide V1.3](https://support.yealink.com/forward2filesystem/attachment/upload/attachment/2021-5-26/3/4f5307bc-1b1d-4cb9-aadf-b6981b76d9f7/Yealink+SIP+IP+Phones+Auto+Provisioning+Guide+V1.3.pdf)).
  We give each phone a `<mac>.boot` that names `<mac>.cfg`, so nothing else is asked for.
- **When:** at power-on (on by default), repeatedly, weekly on chosen days at a random time in a window, or on the SIP message `NOTIFY` with `Event: check-sync`. The phone waits until no
  call is going.
- **Which address wins:** "Zero Touch > PnP Server > DHCP Options > Phone Flash". So a router's DHCP option 66 comes before the address in the phone, unless the phone is told to ignore
  it, which our file does.
- **Server away:** "it will use the configurations stored in the flash memory".
- **Name and password:** settings of 32 characters at most. "RFC 2617—Http Authentication: Basic and Digest". "Escape characters are not supported" in the address, so ours has letters and
  digits only.
- **What the file changes:** with `overwrite_mode = 1` in the boot file, "if the value of a parameter in configuration files is left blank, or if a non-static parameter in configuration
  files is deleted … the factory default value takes effect". With 0, "the pre-configured value is kept"
  ([administrator guide V85.1, "Boot File Attributes"](https://assets.vonage.com/sfdc/vbs/CertifiedPhonesUG/Yealink+SIP-T2+Series+T4+Series+T5+Series+CP920+IP+Phones+Administrator+Guide+V85.1.pdf)).
- **The server's certificate** is checked by default, but **not its name** (`static.security.cn_validation`, default 0): our file switches that on. The phones know Let's Encrypt's root
  (ISRG Root X1), but not the newer X2. TLS 1.2 at least.
- **The phone's own certificate.** Each phone has one from the factory, "unique to an IP phone (based on the MAC address) and issued by the Yealink Certificate Authority", and shows it when a
  server asks. A server checks it against Yealink's root and compares the MAC address in it with the file that is asked for. Yealink warns that a phone without one "may send a generic
  certificate", so one without a matching MAC proves nothing. The exact names in it are not in any document we found: they are to be read off a real phone (section 9). Not used yet
  (section 3.5).

### 2.2 The redirect service (RPS) and its API

- **Free**: "Request Yealink's free Remote Provisioning Service" ([Yealink](https://www.yealink.com/en/onepage/yealink-free-remote-provisioning-service)). It is a part of YMCS now.
- **When a phone asks it:** "only … upon initial startup or until you initiate it during a factory reset, and it will be turned off by default once the deployment is successful"
  ([setup FAQ](https://support.yealink.com/docs/faq/setup/6cc156e5900a4b1a9f8e61414b594c27)).
- **The API** we use is YMCS's V4X ([reference, 2026-12-04](https://support.yealink.com/docs/yealink-management-cloud-service-ymcs/open-api-for-yealink-management-cloud-service-v4x-device-management/c0966bbacb51405397c55290c2925f65)):
  `https://us-api.ymcs.yealink.com/v2/`, a client id and secret for a token of 24 hours, then `rps/devices` (add), `rps/listDevices`, `rps/delDevices`. A phone is added with its MAC
  address **and serial number**, and with an address, name and password of its own. 50 requests a second. The code is `app/yealink/rps.py`, the samples `contract/yealink/`. Two older APIs
  (HMAC-signed JSON of 2021, XML of 2018) still answer; we don't use them.
- **Two limits of the API:** it can't ask whether somebody else holds a phone, and it has no call to release one.
- **A phone somebody else holds.** On Yealink's page, a phone added with its right serial number "will automatically be removed from other companies", 20 a day
  ([Manage RPS Devices](https://support.yealink.com/document-detail/96d8bcd22ec4405aa64d9d511819b301)). Yealink asks nobody for consent. **We do**: PhotonVox enters no phone there before the
  person adding it confirms that it is new, or that its owner and the provider it comes from agree. Whether the API takes a phone over as the page does is not written anywhere.

### 2.3 Firmware, and how long the phones will be supported

**Yealink switched the old redirect server off on 2025-10-01** ([statement](https://support.yealink.com/docs/yealink-management-cloud-service-ymcs/rps-statement-on-rps-service-adjustment/52b9f04f16914239b75807c72b60a3e2)).
A phone with older firmware works on, but **after a factory reset it finds nobody**. **Some older phones ask for an "RPS PIN" on their screen**
([RPS PIN Guide](https://support.yealink.com/docs/yealink-management-cloud-service-ymcs/rps-pin-guide/5ca67711c54f4264a962b8b823a6c056)): on the recommended firmware once, on a version between the two below
every time the phone asks the service; after five wrong ones it goes on without. The PIN is in the device list on Yealink's own page, and **the API doesn't give it**, so PhotonVox can't show it: Photon's staff have to
read it out. Whether a T4 S asks is for the bench (13).

| Phone | RPS answers from | Yealink recommends | Last firmware we found | Sold until | Fixes at the latest until (our sum, see below) |
|---|---|---|---|---|---|
| T41S, T42S, T46S, T48S | 66.84.0.121 | 66.86.0.165 | 66.86.0.180 (2025-10) | 2022-03-31 | 2027-03-31 |
| EXP40 | | | | 2021-12-31 | 2026-12-31 |
| CP960 | 73.84.0.37 | 73.86.0.165 | | 2022-06-30 | 2027-06-30 |
| CP920 | 78.84.0.121 | 78.86.0.165 | | 2022-06-30 | 2027-06-30 |
| T42G, T46G, T48G | not any more | | | 2020-04-01 | 2025-04-01, passed |
| T5 | 96.84.0.12 | 96.86.0.50 | | sold | |
| T4 U, T3, CP925, CP965 | no limit published | | | sold | |

**How long the T4 S phones are supported** (read again 2026-12-24):
- Yealink's [policy](https://www.yealink.com/en/onepage/end-of-life-policy): the first year after the end of sale full support; from the second to the fifth year it "will attempt to provide SW bug fixes"; "after no more than 5 years" the
  end-of-life notice, and no support of any kind after it. So the full support of the T42S, T46S and T48S ended on 2023-03-31, and **2027-03-31 is the latest the rest can last, not a date Yealink gives**.
- Yealink's pages don't agree on whether it is over already: the [T42S](https://www.yealink.com/en/product-detail/ip-phone-t42s), [T46S](https://www.yealink.com/en/product-detail/ip-phone-t46s) and
  [T48S](https://www.yealink.com/en/product-detail/ip-phone-t48s) pages say "discontinued since Mar 31 2022" and the company's [end-of-life list](https://www.yealink.com/en/product-list/eol-products) doesn't have them (it has the T42G, T46G
  and T48G), but its [support site](https://support.yealink.com/categories/eol-product/01988389e88078e59c7854a447ba51d3) files the T4 S, the EXP40, the CP920 and the CP960 under "EOL Product", without a date. **So: ask the distributor for the date in
  writing, plan with spring 2027 at the latest, and tell a customer before their phones are moved.** The phones go on working after it; they get no more security fixes.
- Below 66.84.0.121 they have known security holes, mended from 66.86.0.83 on ([CISA ICSA-25-219-08](https://www.cisa.gov/news-events/ics-advisories/icsa-25-219-08)). One of them: the last five digits of a serial number could be found by trying, so a serial
  number proves less than Yealink's redirect service takes it for.

Sources of the versions: the statement above. Not in our table and no longer answered in any version: T19P, T20P, T22P, T26P, T27P, T28P, T32G, T38G, T41P, T49G, T52S, T54S, CP860.

`app/yealink/catalog.py` holds the firmware limits, and a phone's page warns when a reset would lose it.

## 3. Who can get at a phone's settings

The file holds the line's SIP password. Whoever has that can make calls on the customer's account.

1. **An address of its own for every phone**, that nobody can guess: `https://<files' name>/provision/yealink/v1/<40 random letters and digits>/`. Nothing is listed, and an unknown address
   says only "not found", whatever is wrong with it.
2. **A user name and password of its own** besides, because an address ends up in logs. PhotonVox's own log keeps the first four characters of it.
3. **One phone, one file.** At its address a phone gets the file with its own MAC address in the name and no other; one that calls itself by another MAC address gets none.
4. **It ends with the phone.** Remove closes the address before the password is changed. From then on it gives only the file that clears the phone, once, for 30 days at most. A phone that is added again gets a new address, and
   the old one doesn't lead there by itself: **removing a phone and adding it again shuts out whoever knew its address.** Only when the person adding it says that it may come over by itself (a box that is there for a phone that was
   removed lately; right for a phone that goes to somebody else) does the old address name the new one, once, to one place, and only at the same site.
5. **At rest** the address is found by a hash; what the phone has to be told again (the address, its password, its admin password) is sealed with `SECRETS_KEY`, in tables the API's own
   database login can't read. The SIP password isn't copied at all: it is read from where it always was when the phone asks.
6. **What is written down** of a fetch: the time, the address it came from (for staff only), the model and firmware the phone says it has. The audit log, which the customer's owner reads, gets:
   the phone's first fetch, one from another address than before, a refusal (once an hour for a phone), a hand-over, and **every time a person looks at a phone's address**. No password is
   ever in either.

**Who can see an address:** people who may add phones at that site. With it, they can read the phone's SIP password. They could already put a phone of their own on any line there, so it gives
them nothing new; but it can be passed on, which is why each look is recorded.

**Not protected against, and known:**
- somebody who opens the phone's own web page with its admin password (random, 16 characters, a different one for every phone) can read the address there;
- a person who may add phones can read the SIP password of anybody at that site this way (a made-up MAC address, "Show the address", fetch the file). GDMS never showed one. Each step is in the audit log, and
  removing that phone ends the password only when nobody else's phone is on the extension;
- the **move address** (section 7) is shared by a site's phones, and it can get out: the old provider's own files, which hold it, are often readable by anybody who knows a MAC address. So it answers **only the site's
  own internet address**: the one (or several) the person opening it names, or else the one the first phone comes from. Past that point somebody elsewhere gets nothing. What is left: when no address is named, somebody
  who asks before the very first phone does; and somebody inside the building. Both show: the real phone is refused, stays with its old provider and works on, the audit log says so, and the page names the internet
  address the move answers. **Then: close the address, remove that phone and add it again** (its password and its address are new).
- MAC addresses are easily counted through, so past 1,000 wrong ones an hour from one place the move address answers that place nothing.

### 3.5 Later: the phone's own certificate

With mutual TLS the phone proves its MAC address, and what is left of the last gap above closes. It needs a name of its own at the proxy that asks for a certificate, Yealink's root (from a phone or from
Yealink), and a check here that the certificate's MAC address is the file's. It isn't built, because nothing about the certificate could be checked without a phone. Bench step 8 gets what is
needed.

**Encrypting the files** (Yealink's AES tool) adds nothing to this: the phone would have to be sent the key over the same connection.

## 4. The files

1. `<mac>.boot`: names one file, and says `overwrite_mode = 1`.
2. `<mac>.cfg`, of three kinds (`app/yealink/files.py`; whole examples per model in `api/tests/golden/yealink/`):
   - **settings**: where to look, the line, 911, the time, the buttons, and off with everything a previous provider left;
   - **cleared**, for a removed phone: no line, no address, factory passwords. The phone then belongs to whoever has it;
   - **handover**, at a move address: only where the phone's own files are. With `overwrite_mode = 0`, so the phone works on with its old provider until it has loaded ours.

**What a person changes on the phone.** With `overwrite_mode = 1` the phone keeps what somebody changes on the phone itself (a ring tone, a button), and that wins over our file. The line can't
be changed there without the admin password.

**A phone the old provider set up by hand** (its account typed into the web page) may keep that account for the same reason. Then it has to be reset (bench step 6).

## 5. Buttons and key modules, as Yealink writes them

*The layout itself (which buttons a phone has, who changes them, the page) is the brand-neutral one of feature/phone-buttons. This is only what a Yealink phone can
hold and how it's written.* The writer is one function: `app/yealink/buttons.py`, `lines(model, buttons)`: a list of buttons in, the settings out, in order. Its `Button`
is a small provisional type with the names of that branch's worked-out key (`kind`, `value`, `label`, `n`, `module`), so its keys can be handed over as they are. A phone's buttons
are asked for in one place, `app/phones/yealink.py` `buttons_of`: today none but its own line.

### What each model has

A model's own line is always on key 1, so one fewer than the keys below is free. Pages: a phone shows some of its keys at a time, on both sides of the screen; the lowest key on the right
turns the page (not on the T33 and T34, which have a key of its own for that). So "3 of 5" on a T42S is three on the left and two on the right.

| Model | Its keys | As pages (left + right) | Key module | Modules | Keys on a module |
|---|---|---|---|---|---|
| **T42S**, T41S, T42U, T42G | 15 | 3 of 5 (3 + 2) | none fits | | |
| **T46S**, T46G | 27 | 3 of 9 (5 + 4) | EXP40 | up to 6 | 40 (2 pages of 20) |
| **T48S**, T48G | 29 | one touch screen | EXP40 | up to 6 | 40 (2 pages of 20) |
| T43U, T44U, T44W | 21 | 3 of 7 (4 + 3) | EXP43 | up to 3 | 60 (3 pages of 20) |
| T46U | 27 | 3 of 9 (5 + 4) | EXP43 | up to 3 | 60 (3 pages of 20) |
| T48U | 29 | one touch screen | EXP43 | up to 3 | 60 (3 pages of 20) |
| T53, T53W | 21 | 3 of 7 (4 + 3) | EXP50 | up to 3 | 60 (3 pages of 20) |
| T54W | 27 | 3 of 9 (5 + 4) | EXP50 | up to 3 | 60 (3 pages of 20) |
| T57W | 29 | one touch screen | EXP50 | up to 3 | 60 (3 pages of 20) |
| T33G, T33P, T34W | 12 | 3 of 4 (2 + 2) | none | | |
| T40G | 3 | one | none | | |
| T31, T31G, T31P, T31W | 2 | one | none | | |
| T30, T30P | 0 | | none | | |
| CP920, CP925, CP960, CP965 | 0 | | none | | |

In code: `app/yealink/catalog.py` (`Model.keys`, `.page`, `.module`, `.modules`; `MODULE_KEYS`), `buttons.places(model, module)` for the key numbers and
`buttons.capacity(model)` for how many buttons fit. An EXP40 doesn't fit a T4 U phone, nor an EXP43 a T4 S one. From the third EXP40 on, the modules need a power
supply of their own.

### How a button is written

One key is five settings. On the phone: `linekey.<key>.…`. On a key module: `expansion_module.<module>.key.<key>.…`, the modules counted from 1 beginning at the phone,
the keys from 1 through all of a module's pages (key 21 of an EXP40 is the first on its second page).

```
linekey.2.type = 16
linekey.2.line = 1
linekey.2.value = 101
linekey.2.label = Ada Front
linekey.2.extension =
expansion_module.1.key.21.type = 13
expansion_module.1.key.21.line = 1
expansion_module.1.key.21.value = 7245550100
expansion_module.1.key.21.label = Main supplier
expansion_module.1.key.21.extension =
```

| Button (`Button.kind`) | `type` | `value` | On our phone systems |
|---|---|---|---|
| `line` (the phone's own) | 15 | | always key 1 |
| `watch` (a colleague's lamp; press to call) | 16 | the extension | works: the engine says who is on a call. **No pickup code**: PhotonVox leaves out FusionPBX's `**` and `*8` pickup on purpose (nobody takes another's call, `app/engine/defaults.py` EXCLUDED), so `.extension` stays empty (`lines(…, pickup=…)` for a phone system that has a code) |
| `dial` (speed dial) | 13 | the number, or a star code | 911, 933, 988 and 112 are refused: a button is pressed by mistake |
| `page` (a paging group) | 13 | the group's extension | whether the phones answer by themselves: section 6.9 |
| `park` (a parking place) | 16 | `park+*5901` … `park+*5999` | the lamp shows a parked call; a press parks or takes it back. To be proven on the bench |
| `voicemail` | 12 | `*97` | the person's own box |
| `transfer` | 3 | whom to, or empty for the phone's own transfer key | works |
| `hold`, `conference`, `directory` | 4, 1, 61 | | on the phone alone |
| `dnd`, `forward` | 5, 2 | | on the phone alone: PhotonVox doesn't know of it, so callers are treated as if the phone refused. Better not offered |
| `none` | 0 | | every key left over is written so, because a phone taken over still has the old provider's buttons |

- A label is up to 99 characters, a value up to 99. A blank label shows the value (on key 1, the phone's own label).
- **The phone keeps what a person changes on it.** Our files are fetched in "overwrite" mode (section 4.2), and then a key a person set on the phone itself wins over
  ours, until it is cleared there. The button page should say so.
- **No intercom button.** The engine's `*8<extension>` asks for a PIN nobody has (found by feature/phone-buttons).
- Up to firmware V84 the pickup code was called `linekey.X.pickup_value`; from V85 on it's `linekey.X.extension`. We need neither.

Sources: Yealink's administrator guide V85.1, "Line Key Configuration", "Ext Keys Configuration" (key numbers, types, lengths; the module tables) and "Page Tips"
([copy hosted by Vonage](https://assets.vonage.com/sfdc/vbs/CertifiedPhonesUG/Yealink+SIP-T2+Series+T4+Series+T5+Series+CP920+IP+Phones+Administrator+Guide+V85.1.pdf));
[Yealink's table of which module fits which phone](https://support.yealink.com/docs/exp55/expansion-module/3c415eefdff144d194dced4d5137d2ea). T44U, T44W, T31W, T33P and T34W
came after that guide: their numbers are from product pages, as are the two sides of every model.

## 6. Day to day

1. **Our server is away:** phones work on with what they have, for as long as it takes, and try again the next night or start. Only a phone that is being set up or moved has to wait. The
   same is true when the engine that holds a hand-built extension's password doesn't answer: the phone is told "later" and changes nothing.
2. **A change** (a name, an extension, a user removed): the phone has it after its next look: each night at a random time between 2 and 4, or when it's restarted. Nobody has to push it.
3. **Time zone:** the site's. For the US zones the phone changes its clock by itself in spring and fall; for a zone it has no name for it gets the day's offset each night.
4. **Voicemail:** `*97`, the caller's own box; the message lamp is the engine's word. **Transfer:** the phone's own key; a button pressed during a call hands the call over at once.
5. **911:** exactly as from a Grandstream. The phone sends 911 and 933 out on its line like any other number, and the engine's locked emergency route takes it from there, with the site's address. So
   the phone's own emergency routing is off, a previous provider's dial rules are emptied by name (ten of each kind, besides what `overwrite_mode` does), the phone can't be locked, and 911 can't
   be put on a button. The address is confirmed when a phone is added, for a list as for one phone, and somebody whose 911 calls show another address has to be added alone.
6. **Audio and encryption:** G.722, then G.711 µ-law, then A-law: what the engine offers its desk phones, in its order. How a phone reaches the engine is the engine's `sip_access`, as for
   GDMS: UDP on live-a today. When that says TLS, the phone uses TLS, checks the name in the certificate, and offers encrypted audio.
7. **Not possible from here:** restarting or resetting a phone, or making it look for settings at once. The engine could send the phone `check-sync` (FreeSWITCH can); vox-agent has no such
   operation. It would be the next thing worth building: a change would then be on the phone in seconds.
8. **Firmware:** never by itself. Staff choose a version for a family (`manage yealink firmware 66.86.0.165 https://…/T46S-66.86.0.165.rom`), and each phone that has an older one is told to load it, only
   between 1 and 5 at night where the phone is, because it is out of order for some minutes, 911 included. Try a version on one phone first: this is for all of a family.
9. **Paging** may need a change on the engine, for Yealink only. FusionPBX's `page.lua` asks for an automatic answer with `Call-Info: …;answer-after=0`, which Grandstream takes, and sends
   `Alert-Info: 'Ring Answer'`. Yealink documents `Alert-Info: Auto Answer` (administrator guide, "Auto Answer") and says nothing of `Call-Info`. If bench step 5 shows that a page rings instead,
   the page's dial plan has to set `alert_info=auto_answer`, one line in `app/engine/fusionpbx.py` `page`, which still sends the header Grandstream takes. Not done here, because it changes
   every phone system's page.
10. **Monitoring:** an extension with a Yealink is watched as any other: registered, answering pings, offline, the alerts. Beside it the page says when the phone last fetched its settings.
    "Not seen for days" means that it's unplugged or gets its settings somewhere else.
11. **What people type** (a name, a button's label) goes into a phone's file on one line, without characters nobody sees and without what the phone or the engine would read as more than text
    (`shown` in `app/yealink/buttons.py`, on top of `app/document/names.py`). It never keeps a phone from its file.
12. **Two phones on one extension** can't be told apart by the engine when both are Yealinks: both then read as registered when one is.
13. **Cordless bases** (W60B, W70B, W80, W90) are refused. One base holds several people's handsets, and a phone in PhotonVox has one person. The file is the same kind with an account per
    handset; what is missing is a phone with several users, in the model and on the pages.

## 7. Phones that are on the desks already

**What can hold a phone back**, and who can undo it. We never go around a lock: every way below is something the phone's owner or its provider does.

| What | Undone by |
|---|---|
| The old provider's address in the phone, fetched again at every start | that provider, by putting ours there |
| The phone is that provider's in Yealink's redirect service: after a reset it goes back there | that provider releases it, or Yealink does on proof (MAC address, serial, often a photo of the label) |
| The admin password was changed | not needed for the way below. For the web page: that provider says it |
| Resetting on the phone was switched off (`features.reset_by_long_press_enable`, `features.factory_pwd_enable`) | that provider, by its own settings |
| The phone takes encrypted files only (`static.auto_provision.update_file_mode = 1`) | that provider sets it to 0 together with our address |
| Firmware made for one provider (the third number of the version isn't 0, 1 or 193) | that provider or Yealink |
| A router that sends phones to the old provider (DHCP option 66) | the customer's network person; or our file, once the phone has it |
| 802.1X, a VPN or a VLAN set in the phone | leave as it is; a reset would lose it, and the phone its network |

**The way with no visit:**
1. **Agree in writing** with the provider and the customer, also about who owns the phones: many providers lease them, and a leased phone is not the customer's to move. Ask who runs the server the phones fetch their
   settings from (for a provider on Metaswitch it may be another company).
2. **Get the list** from the provider: MAC address, serial number, model, firmware, whose phone (extension). While the phones are still theirs, have them load newer firmware (66.86.0.165).
3. **Build the phone system** and the people in PhotonVox, with the site's 911 address checked.
4. **Add the phones** from the list (Add phones, Yealink), each for its person. Nothing happens to them yet. **A phone added for nobody stays where it is** until it has a person: our file has no line for it, and it
   would lose the one it has, with 911.
5. **Open the site's address**, with the site's own internet address when you know it (the provider sees it, or a "what is my IP" page at the site says it; both, when the site has two lines). Send its three values to
   the provider, by a way that isn't plain email if there is one. They put them into the phones' configuration
   (`static.auto_provision.server.url`, `.username`, `.password`, and `static.auto_provision.update_file_mode = 0` if they encrypt), for one phone first: its internet address is then the
   only one the move address answers, when none was named.
6. Each phone fetches that at its next look, is told its own address, restarts once and comes up with our settings. The page shows who is here and who isn't.
7. **The way back** for one phone, until its number is ported: the provider keeps its side as it was; type its address into the phone's web page again (our admin password for the phone is under "How it
   gets its settings"), or reset the phone while the provider still has it in the redirect service.
8. When all are here: close the address, the provider **releases the phones** at Yealink, and "Enter it at the redirect service" makes them ours there. Without this, a phone that is reset a year
   from now goes back to the old provider.

If the provider won't change its settings: it releases the phones at Yealink, we enter them, and somebody at the site holds OK for ten seconds on each phone. If a phone is locked and its provider
doesn't help, it is that provider's phone to unlock or the customer's to replace.

**A phone that goes to somebody else** at the same site: remove it, add it again for the new person, and tick that it may come over by itself. It does so at its next look (at night, or when it is restarted). **A phone that moves to
another site:** remove it, add it at the new site, whose 911 address you confirm then, carry it there, and there reset it (hold OK, when it is in the redirect service) or type in its address. It never comes over by itself: that would
happen before anybody carried it, and a 911 call from the old desk would send the new site's address.

**Phones that come with an order** from a distributor: paste the MAC addresses and serial numbers of the order into the same box before the phones arrive, for nobody yet or for people at once, and confirm that
they are new. Each is entered at the redirect service, so it can go straight to the customer and finds its settings when it is plugged in. A phone that was added for nobody gets its person later
("How it gets its settings").

## 8. Switching it on

**The account to ask for** (words for the distributor):

> We are a hosted phone provider and need **one Yealink Management Cloud Service (YMCS) account at the enterprise level, in the US region**, in the name of Photon. Please switch on two things in it:
> the **RPS** (redirection) module, and **Open API access (V4X)**, so that we get a Client ID and Client Secret. We don't need a reseller or channel account: its API was discontinued. We don't need device
> management licenses now; we use YMCS only to redirect phones to our own provisioning server. We expect fewer than 1,000 phones in the first year. We add phones with MAC address and serial
> number, so please send us both for every order, as a spreadsheet, before the phones ship. If you enter phones for us at Yealink yourselves, please don't: two entries for one phone are in each other's way.

Cost: RPS is free. YMCS device management, if we ever want it, is free up to 1,000 devices ("free for 3 years"), then $9.90 a device a year, list price
([Yealink's price list, 2026-10-30](https://support.yealink.com/docs/faq/ymcs-and-ydmp-price-list/6d3eba07fdc14c5ba2fcf57659492404)). One enterprise account has one pair of API keys, so it is Photon's, for all
customers; a staging system would need an account of its own. Accounts come "from your phone provider or distributor", or by a ticket at ticket.yealink.com
([Yealink](https://support.yealink.com/docs/faq/how-to-apply-rps-or-ymcs-account/dc55b7481b4f44a99a1680e22b6faeb6)). That channel accounts have lost their API is
[Yealink's "For Channel" page](https://support.yealink.com/document-detail/a43ff17226a34aff9cf4b7f4ea7991b1).

**The setting** (`.env`): `YEALINK_PHONES=on` and `YEALINK_FILES_URL=https://<name>`. In production the API refuses to start with the first and without a proper `https://` address.

**The name.** One of its own, for example `phones.vox.photonind.com`, never the API's: phones keep it for years, it may move, and it serves only this path. At the proxy, with an IPv4 address only (no AAAA record: a move address that knows
the site by its IPv4 address would refuse a phone that comes over IPv6), an RSA certificate whose chain ends at
ISRG Root X1 (the phones don't know the newer root, and we don't know how they take an elliptic-curve certificate), and without an access log, or with one that leaves the path out:

```
phones.vox.photonind.com {
	tls {
		key_type rsa2048
	}
	@files path /provision/yealink/*
	handle @files {
		reverse_proxy vox-api:8000
	}
	handle {
		respond 404
	}
	log_skip
}
```

**The chain matters** ([Let's Encrypt](https://letsencrypt.org/certificates/), read 2026-12-24): its RSA certificates now go over "Root YR" to ISRG Root X1, which the phones know, as long as the server sends all of the chain; its
elliptic-curve ones, Caddy's own default, end at X2, which they don't. Look at what is served before the first phone (`openssl s_client -showcerts`), and once more whenever Let's Encrypt changes its roots: a phone that doesn't trust
the server any more keeps its settings and gets no new ones.

**The account:** `manage yealink set < key-file` with `YEALINK_API_HOST` (`us-api.ymcs.yealink.com`), `YEALINK_CLIENT_ID` and `YEALINK_CLIENT_SECRET`. It makes one read-only call, then seals the secret.
Phones work without it; they only have to be told their address in another way. `yealink check`, `yealink off`; `GET /platform/yealink` for staff.

**The way back.** `YEALINK_PHONES=off` stops the files and takes the pages away. Phones that are set up go on working, and can still be removed. Going back to a version before migration 0033 deletes
the Yealink phones' rows (the extensions and people stay); so remove those phones first, or their passwords live on.

## 9. Not proven, and how to prove it

Everything above is built from documents and tested against fakes. Before a customer's phone:

**On the bench, with a T46S** (and once more with a T42S, a T48S, a CP960 and an EXP40), on staging, with a name the phone can reach and a real certificate. It takes about two hours.
1. Note the firmware (Menu, Status). Reset the phone: hold OK for ten seconds.
2. Add it in PhotonVox (staging) by MAC address, for a test user. Open "How it gets its settings", show the address, type the three values into the phone's web page (Settings, Auto Provision), press
   Auto Provision Now. **Expect** in the log a 401, then `<mac>.boot` 200 and `<mac>.cfg` 200; the page says "Set up". *Proves:* the path with a token, Basic sign-in, the certificate. Write down the exact
   User-Agent.
3. **Expect** the line registered, the name on key 1, the right time. Call out, call in, hold, transfer both ways, leave a voicemail and see the lamp, listen to it with the Messages key. Check with staff on the engine
   that the audio is G.722 between two phones.
4. Ask staff to run the engine's reading of 911 for this extension, as for any phone. **Nobody dials 911, 933 or 988 for this.**
5. Page the phone (through a paging group). **Expect** it to answer by itself. If it rings: section 6.9.
6. **Take a phone over.** Reset it and set it up by hand against another test server of ours with somebody else's account, two dial rules, a forward and five buttons in a file, as an old provider would
   have. Then change only the three `server` values in that file to a move address. **Expect** the phone to restart once and to have nothing of the old account, rules and buttons left (look at the web page, and
   export its configuration). Then do it again with the account typed in by hand on the web page. This one is likely to need a reset.
   While the first is under way, look at the page: "It answers phones at … only" has to name the bench's own internet address. If it names the proxy's, `FORWARDED_ALLOW_IPS` is wrong, and the move address can't tell one place from another.
7. Remove the phone. **Expect** the line to be refused at once, and the phone to be blank after a restart, with the password `admin` again.
8. Its certificate: open an `openssl s_server -Verify 1` on the bench network, point the phone at it, and keep the certificate chain it shows. *Gives:* what section 3.5 needs.
9. The web page over HTTPS with the admin password from the dialog; a reset by holding OK without a password.
10. Leave it for a night. **Expect** a fetch between 2 and 4.
11. Buttons: a colleague's lamp, a parking place, a speed dial; with an EXP40, one on its second page.
12. Pull the network of the file server for an hour with a restart of the phone in between. **Expect** it to work on.

**With an account at Yealink**, and a phone that is ours:
13. `yealink set`, `yealink check`. Enter the phone from its dialog; look at Yealink's page, also for a PIN beside it. Reset the phone. **Expect** it to come up by itself; note whether it asks for the PIN, and
    again with the oldest firmware that works (66.84.0.121).
14. With a phone somebody else holds and has agreed to release: does the API refuse it (`800004`), or take it over? Our code is right for both.

**Not known from any document:** how a phone writes a name with quotation marks into a call (ours has none), and whether every firmware reads a password with `#` in it; whether the phone fetches from a new address at once or only at its next look; whether it takes a `Retry-After`; what an elliptic-curve certificate does; how T44U, T44W, T31W, T33P and T34W differ;
whether `include:config` is taken as we write it by firmware older than V84.
