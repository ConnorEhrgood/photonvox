# Moving a customer over from another provider

Written 2026-12-23, reviewed 2026-12-24. **Status: a plan, and one piece of it built.** The spreadsheet importer (part 9) is built and tested, and off. Nothing here has moved a
customer, no provider has agreed to anything, and no provider's system was looked at: everything about Metaswitch comes from public documents (part 13).

The first case in mind is **a provider on Metaswitch**. The steps are the same for any provider; only part 2 and the mapping in part 10 change.

| Part | |
|---|---|
| 1 | [What is missing](#1-what-is-missing): read this first |
| 2 | [What can be read out of a Metaswitch system](#2-what-can-be-read-out-of-a-metaswitch-system) |
| 3 | [One customer, step by step](#3-one-customer-step-by-step) |
| 4 | [911](#4-911) |
| 5 | [Calls during the change, the numbers, and the way back](#5-calls-during-the-change-the-numbers-and-the-way-back) |
| 6 | [The phones: keep or replace](#6-the-phones-keep-or-replace) |
| 7 | [5, 50 and 500 customers](#7-5-50-and-500-customers) |
| 8 | [Permission, letters and notices](#8-permission-letters-and-notices) |
| 9 | [The spreadsheet](#9-the-spreadsheet) |
| 10 | [Every feature, side by side](#10-every-feature-side-by-side) |
| 11 | [Time: what is known and what to measure](#11-time-what-is-known-and-what-to-measure) |
| 12 | [Questions](#12-questions) |
| 13 | [Sources](#13-sources) |
| 14 | [Build plan: calls to an outside number (G1)](#14-build-plan-calls-to-an-outside-number-g1) |
| 15 | [Build plan: recorded greetings (G2)](#15-build-plan-recorded-greetings-g2) |

---

## 1. What is missing

What a business phone customer on Metaswitch may use today and PhotonVox can't do, worst first. "Stops" means: a customer who uses it can't move until it is
built or they agree to live without it. How many customers use each one is the first thing to count (part 12).

| # | Gap | Stops? | What happens without it | Recommendation |
|---|---|---|---|---|
| G1 | **A call can't go to an outside number**: no menu key, number, group or "nobody answers" can lead to a cell phone or an answering service. Only a person can forward their own phone (`*72`) | **Yes**, for anyone with an answering service, an on-call phone or a "press 9 for emergencies" | The call has nowhere to go after hours | **Build first**: part 14 is the plan (phase 4 of `CALL-HANDLING-PLAN.md`, worked out). It is also the way back after the numbers have moved (part 5) |
| G2 | **No recorded greetings.** A menu speaks typed text; a recording can only be one that was already on an engine we took over | **Often.** Most attendants have a recording somebody paid for | The greeting is typed and spoken by a synthetic voice | **Build**: upload a recording for a menu: part 15 is the plan. Attendant recordings can be downloaded from Metaswitch one by one (part 2) |
| G3 | **Yealink phones can't be set up.** PhotonVox sets up Grandstream phones only | **Yes** if the customer keeps their phones | Every phone is replaced | Replace, don't wait: the T42S and T46S have been off sale since 2022-03-31 and the maker's fixes run out in 2027 at the latest (part 6). Built and reviewed on the branch `feature/yealink`, off; no real phone was tried |
| G4 | **No keys on phones**: who is busy, a colleague's extension, park. PhotonVox sets up line 1 and nothing else, on any phone | **Often**: reception lives by these keys | Reception works blind | Built for Grandstream on the branch `feature/phone-buttons`, off: **merge it and try it on a bench phone.** Not for Yealink yet |
| G19 | **911 beyond Hickory's own area.** A local telephone company hands 911 to the 911 center of its own area. Which areas Hickory's 911 reaches isn't known in writing | **Yes** for every site elsewhere | A 911 call would reach the wrong center | **Ask Hickory first, for each address** (part 4). A site elsewhere waits for a carrier whose 911 goes by the registered address: PhotonVox can do Telnyx for a whole phone system (`TELNYX.md`) |
| G5 | **No second way out, for 911 above all, and no standby engine.** One engine, and 911 leaves it by one trunk to one carrier. Nothing keeps a line free for 911 when the trunk is full | **Yes, for many customers at once** | One failure takes every moved customer's calls and 911 with it | Not before the first few customers, but **before the first group**. The second way for 911 is built and reviewed (`review/911-backup`), off; it needs a second carrier's number for each site. The DC10 standby (ARCHITECTURE decision 19) isn't built |
| G6 | **No pickup** of a phone that rings on another desk, for a group or one extension. Left out on purpose: FusionPBX's version also lets a phone take answered calls (ENGINE.md, "Never added") | **Depends** | People walk to the phone, or everybody's phone rings | Build a safe one of our own: ringing calls only, inside one group |
| G7 | **No waiting line** (queue): calls held in order with music, people signing in and out, calls shared out in turn, reports | **Yes**, for a customer with a service desk | A ring group: callers hear ringing | Planned for R2. Leave customers with real queues for last |
| G8 | **Menus are simpler**: open and closed only (Metaswitch has up to ten periods), no dialing an extension or spelling a name from the menu, no key that repeats it (it plays three times by itself), no `*` or `#`, no message that plays and comes back | **Depends** | Callers who know an extension can't use it | Build "dial an extension at any time" and "repeat"; look at the rest when a customer needs it |
| G9 | **No closing days of the customer's own.** US federal holidays or none | **Depends** | Somebody changes the numbers by hand on the day before Christmas | Build: a list of dates with the hours. Small |
| G10 | **A group or a menu has no extension** people can dial | **Depends** | "Dial 200 for sales" stops working inside | Build: an optional extension on each. Small |
| G11 | **Extensions are 2 to 5 digits and start with 1 to 8.** Metaswitch allows 1 to 7 digits and any first digit | **Depends** | People with 0xx or 9xx get another extension | Leave it. Say so before the customer agrees |
| G12 | **Fax**: nothing receives one | **Yes** for medical, legal and insurance offices | The fax number moves to somebody else, or stays | Don't build. A fax service by email from another company, for the number alone; or leave that number where it is |
| G13 | **One 911 address for each site.** Metaswitch lets each person set their own | **Yes** for people who work at home with a desk phone | 911 would send help to the office | A home with a desk phone is a site of its own. Floors and suites of one building: `[attorney]` whether one address is enough, then build "address by phone" |
| G14 | **Numbers that are on their way have no place.** No state "moving", no date, no list of what is waiting where | No, by hand it works for a few | Somebody keeps a spreadsheet | Build before the first group: a page for each customer with every number, its date and who has the next step |
| G15 | **The app**: the browser's is built and not switched on in production, the Android one is a test, there is none for iPhone, Windows or Mac. No texting, chat or meetings | **Yes** for people who live in the MaX UC app | They have a desk phone only | Don't promise it. Ask in the first talk who uses the app, and for texting |
| G16 | **Voicemail messages and greetings can't be brought over** | No | Boxes start empty with a new PIN | Leave it. People save what they need and record their greeting again (part 3, step 6) |
| G17 | Call recording, account codes, short codes, music on hold of the customer's own, call blocking and special treatment by caller, ringing a cell phone at the same time | **Depends** on each | See part 10 | Count first. Short codes to outside numbers and the customer's own music are the likely ones |
| G18 | **PBX lines and SIP trunks** the provider sells to customers with a phone system of their own | **Yes** for those customers | They can't come | Not part of this. PhotonVox Trunking is a product of its own |

**The short of it:** a customer in Hickory's area with desk phones, a simple menu and ring groups can move today, on new Grandstream phones and with a spoken
greeting. G1, G2 and G4 decide how many others can. G5 decides how many may be on it at once, G19 where they may be.

**Two settings must be right before the first one**, and neither is by default: alert email (`MONITOR_ALERTS`: without it nobody at the customer is told of a 911 call, part 4), and the
engine's outgoing mail (Platform, the engine's settings): without it voicemail by email doesn't arrive. Leave a message in a box and see the email come.

### The worst six, checked in the code (2026-12-24, production is 8fa15f3)

| | Really missing? | Where |
|---|---|---|
| G1 | **Yes.** A call can go to a person, a group, a menu or a voicemail box, nothing else. The right to do more (`vox.forwarding.external`) is in the roles and used by nothing. **There may be a makeshift:** a spare extension on a phone of its own, forwarded with `*72` to the outside number; a number or menu key that rings that extension should follow it (a ring group doesn't). Read in FusionPBX's own scripts, never tried with an outside number: on staging first, and Photon staff look after it | `Target` in `api/app/document/model.py`; `FORWARD` in `api/app/engine/fusionpbx.py` |
| G2 | **The upload is.** Playing a file isn't: a greeting `recording:<file>` plays one that lies in the customer's recordings on the engine, as Hickory Church's menu does. So for a first customer staff can put the file there by hand and type that in. PhotonVox keeps no copy (the engine's backup does), and nobody but staff can do it | `RECORDING` in `model.py`; `menu()` in `fusionpbx.py` |
| G3 | **Yes** in production; the branch is off until its bench test | `is_grandstream` in `api/app/phones/rules.py` |
| G4 | **Yes** in production; the same | nothing writes a key: `api/app/gdms/` |
| G5 | **Yes**, all of it: one emergency route with one gateway | `emergency_gateway` in `api/app/compiler/compile.py` |
| G6 | **Yes.** FusionPBX's own pickup codes (`**`, `*8`) are left out of every new phone system on purpose. The switch "intercept" in the document only matters where an old one still has them | `EXCLUDED` in `api/app/engine/defaults.py` |

---

## 2. What can be read out of a Metaswitch system

From public guides for the customer's own administrator (called a Business Group administrator, in a web page called CommPortal) and the maker's product
sheets. Each provider switches parts of it on or off, and versions differ, so **the first step with any provider is to look at one real customer together**.
The numbers in brackets are the sources in part 13.

### What the customer's administrator can download

| What | How | What is in it |
|---|---|---|
| **The lines** | *Download all Lines*, a CSV | "the name, DN and department of each line, ordered by the department" [1], [2]. With an option the provider sets, also the service level. **Not** the extension, the email or the kind of line |
| **Short codes** | *Export All*, a CSV; root administrators only | "all the short codes and short code ranges" [2]; "from V9.5.30" and only with one dial plan setting [1] |
| **Key layout of a phone profile** | *Export* in the phone configurator, for each profile | "a text file in XML format", without the line's own settings [2] |
| **Attendant recordings** | *Download* beside each announcement | "Existing announcements can subsequently be downloaded for re-use or back-up" [1], one at a time |
| **Voicemail greetings** | Each person, in their own settings | "record or upload a new greeting, or download an existing greeting" [1], one at a time |
| **Voicemail messages** | Each person: forward as email | A WAV attachment; "8 kHz 8 bit mono WAV" [3] |
| **Faxes** | Each person | PDF or TIFF [4] |
| **Contacts** | Each person: *Export All* | A CSV, at most 1,000 [4], [5] |
| **Call logs** | *Download Logs*, a CSV | "up to a month at a time" [1]. Good for finding the busiest hour and numbers nobody calls |

Spoiled by Excel: "any leading zeros will be removed, large numbers converted to scientific notation" [1]. So files are passed on as they were downloaded, never
opened and saved in Excel first.

### What the administrator can see and not download

Copied by hand, or read from the screen together: **extensions** and which line has each; **hunt groups** with their members, order and settings; **groups
that ring at once**; **pickup groups**; **attendants**: the schedule, special days, every menu's keys, the timeout and what happens when it is off; **departments**
and their operator; **the phones** and whose they are; **account codes**; the number blocks and the limit on calls at once; who is told of a 911 call; music on
hold [1], [2], [6]. A line's own forwarding is seen by opening that line's settings.

No public guide describes a download for these. A company that moves customers off Metaswitch says it reads "locations, numbers, users, devices, hunt groups
and auto attendants" from the system and that greetings are "identified for extraction or recreation" [7]: so it can be done with the provider's help, and
part of it is still made again by hand.

### What the provider itself can read

Everything above, for every customer. The maker's sheet for the provider's tool names "a Java/Python-based real-time scripting interface" for bulk work [8]. A
consultant describes a spreadsheet that **imports** "your business group, MLHG and business group line configuration" and says a tool that uses the APIs could "pull
all the configuration you built" [9]. **No public document shows a ready-made export of a customer, or its columns.** So the question to the provider is not
"send us the export" but "what can you write out for one customer, and may we see it?" (part 12).

### 911 addresses

The person's own page has "set their emergency location so that if they need to make a 911 call it can be routed to an emergency operator near the subscriber" [1]. The
address the 911 center really gets is in the provider's record with its 911 company, which no guide for customers shows. **Ask the provider for that
record, number by number, and still ask the customer where every phone stands.** The two are often different, and only the customer knows the building.

### What nobody should send

Passwords, PINs and the phones' SIP passwords. PhotonVox makes its own. A file with any of these is deleted, not read.

---

## 3. One customer, step by step

**Who:** *Photon* (one person leads each move), the *customer* (one person who knows the office, and one who may sign), *the old provider* (its number
desk and its phone team), the *installer* on site (Photon's or the partner's), *Hickory* (the carrier that takes the numbers; HTC in the other documents).

**The rule for the order:** everything on PhotonVox works, 911 too, before anything at the old provider changes. The numbers move last.

| Step | What | Who | Done when |
|---|---|---|---|
| **1. The talk** | What they use, with the list in part 1 in hand: menus, after hours, who answers, the app, fax, queues, home workers, elevator, alarm, gate, card reader. **Who sells them the internet**: if it is the old provider, it must stay (step 13). What they will lose is said now | Photon, customer | The gaps they have are written down and they said yes to each. A gap that stops them ends it here, politely |
| **1a. Can Hickory?** | Two questions, for each address and each number: does Hickory's 911 reach the right center for **this address** (G19), and can Hickory take over **this number** (a carrier can take numbers only where it is present)? | Photon, Hickory | Yes in writing to both. A no to either ends it here, before anybody signs |
| **2. Permission** | The letters of part 8 are signed. The last bill is copied: it has the exact name and address the number transfer needs. The customer has any "freeze" on their lines lifted: only they can | Customer | Photon may ask the old provider, and may move these numbers. The date of the letter is written down: it is good for 60 days (part 8) |
| **3. The list** | The old provider sends what it can; the customer's administrator downloads the lines, short codes and recordings. Somebody **walks through the building** and writes down every phone, line and box on a wall, what hangs on it and where it stands, and at each desk: **is there a second network socket, and does the socket give power?** Everything goes in the spreadsheet (part 9) | Photon, customer, old provider | Every number on the bill and every device in the building is on the list, each with a decision: moves, stays, or is given up |
| **4. 911** | Each site's address is checked by Photon staff. Hickory gives a **911 number** for each site and registers it at that address, under the customer's name (part 4), and the **temporary numbers** the forwarding needs: one for each number that rings something of its own (part 5) | Photon, Hickory | `confirm-911` is recorded for every site's 911 number. **Nothing after this starts without it** |
| **5. Build** | The spreadsheet is checked and read into the draft. A person goes through the draft page by page, then publishes. The numbers that are still at the old provider wait. Each temporary number rings what the number it stands in for will ring; the 911 number rings phones, never the menu | Photon | Published, the check passed, and the customer heard their menu by calling the main number's temporary number |
| **6. Tell people** | A one-page note to everyone: the date, their new phone, a new voicemail PIN, how to forward, transfer and park, and **"save the voicemail you need and record your greeting again"** | Photon writes, customer sends | Sent a week before |
| **7. The phones** | New phones go on the desks **beside the old ones** and are added in PhotonVox. Each one is tried: an inside call, an outside call, a call to its extension, voicemail. The old phones stay plugged in and still take the customer's calls; until step 8 people use the old one for everything | Installer | Every phone on the list is registered, tried and ticked off, and stands where the list says |
| **8. The change** | On one morning the old provider's numbers are **forwarded**, each to its own temporary number. From then on people use the new phones. **That evening the old ones are unplugged** and put in a box in the building, each with its desk on it (part 4 says why not later), and people sign out of the old provider's app | Customer or old provider sets it, Photon calls every number from a cell phone | Every number was called from outside and reached the right place, open and closed. No old phone is plugged in |
| **9. A few days like this** | Everything runs on PhotonVox; the way back is a switch and a box of phones. Everyone listens to the **old voicemail box** once more: what was left there before step 8 lights no lamp on the new phone | Everyone | Three working days without a problem that would make somebody go back |
| **10. The count** | The old phones are counted against the list, and somebody walks the building again. A forgotten one is a phone whose 911 stops working at the next step | Installer | Every old phone is in the box. The elevator, alarm and door lines have their own answer |
| **11. The numbers move** | On the agreed day, before the agreed hour: Photon assigns the numbers to the customer, reads the same spreadsheet again (what waited goes in), looks and publishes. Then the carriers move the numbers. **What goes in must be numbers only**: a person in that list left the company or got another name since (part 9). If the carriers put it off, undo this publish: the forwarding goes on as before | Photon, Hickory, old provider | Every number was called from a cell phone **of another company** and rang here without the forwarding |
| **12. What people see** | Outside calls show the customer's own number again (the publish of step 11 does it, so do both within the hour). 911 stays on the site's 911 number (part 4) | Photon | A call to a cell phone shows the main number |
| **13. The end** | The old **phone** service is canceled, **in writing, by the customer, after step 11 and not before**: canceling first can lose the numbers. If the old provider also sells them the internet, the letter names what stays: without it every phone is dead, 911 too. Ask before step 11 whether the main number's transfer ends the internet by itself. The last bill is checked. The files with people's names are deleted; the letters of part 8 are kept | Customer, Photon | Two weeks after, one call to ask how it is |

**What the customer notices, when all goes well:** two phones on the desk for some days, another voice in the menu (until G2), a new voicemail PIN, an empty
voicemail box, outside calls that show a number they don't know between steps 8 and 12, and perhaps a short gap on the day the numbers move (part 11 measures it).

**One socket at the desk** is the usual case, and the old phone sits between the wall and the computer. Put the **new** phone in the wall socket (it takes its power there), the old one behind it on
a power supply of its own, the computer last. The other way round, unplugging the old phone in step 8 takes the new one off the network. Where the switch gives no power, every new phone needs a power
supply. If the office's router still sends phones to the old provider's settings server (DHCP option 66), a new phone may ask there first: look before the first phone.

**Where somebody loses something, and for how long**, when it is done in this order: nobody loses 911. A caller loses nothing in steps 1 to 7. In step 8 a number is wrong for the minutes between setting its
forwarding and calling it: change them one at a time, in the quiet hour. Voicemail left before step 8 is found only by whoever looks (step 9). In step 11 the gap is the carriers': minutes, when both are on the
phone, and nobody has measured it here.

**About that unknown number.** PhotonVox shows only numbers Photon holds (ARCHITECTURE §8 and §10), so until step 12 calls out show the site's 911 number. Whoever calls it back reaches the phones it rings, not
the menu, today and in a year: this number stays.
Keep it short: the day of step 11 is agreed before step 8 begins. People who call customers all day are told which number shows.

**What we need from the old provider**, once for each customer: the list (part 2) and the 911 record of each number; its exact account name, address and
account number, and the PIN if there is one; which numbers may not be split off; the day and hour of the transfer and a person to call on it; forwarding set for
step 8, with enough calls at once; the release of phones that stay (part 6); no change to anything from step 3 on without telling us; and the service kept running
until the customer cancels.

---

## 4. 911

**The rule: every person can reach 911 with the right address at every moment of the move. Nobody ever dials 911 to test it**, not from a new phone, not from an old one, not
"just once and hang up". It is proved by reading and by ordinary calls.

### How it stays right the whole time

The trick is that **911 never depends on a number that is moving.** Each site has a number of its own for 911 from the first day, Photon's own, with the site's
address on record at the carrier. The customer's numbers can wait, move or be refused: 911 doesn't notice.

| Moment | The phone | What a 911 call from it shows | The address | A dispatcher who calls back reaches |
|---|---|---|---|---|
| Before | old | what the old provider shows | the old provider's record | the old phones, as always |
| New phones on the desks (step 7) | old | the same | the same | the same |
| | new | the site's 911 number | the site's, checked by Photon and confirmed by the carrier: PhotonVox adds no phone at a site and publishes no 911 number before that | the phones that number rings, here |
| Forwarded, until that evening (step 8) | new | the site's 911 number | the same | the same: this number rings here directly and never passes the old provider |
| | **old, still plugged in** | what the old provider shows | the old provider's record | **not that phone.** The number is forwarded, so whatever its temporary number rings: the menu, or a voicemail box after hours |
| Old phones unplugged (steps 9, 10) | new | the site's 911 number | the site's | the phones that number rings |
| The numbers are on their way and move (step 11) | new | the same: this number isn't one of them | the same | the same |
| After | new | the same | the same | the same |

**So the old phones are unplugged the evening of step 8, not days later.** Until then one line of this table is wrong, and nothing can put it right: whoever dials 911 on an old phone during that day can't
be called back on it. For that day:
- Say it at step 6: **from the morning of step 8, everybody calls from the new phone, 911 above all.** Better still, unplug each old phone as soon as its numbers were tried.
- Ask the old provider which number its 911 calls show for this site (often the main number for every phone). Until the evening, that number's temporary number rings phones, not the menu.

**Who a call back reaches.** The number belongs to the site, not to the phone that called. So the 911 number rings a group that is heard everywhere in the building and at any hour somebody is in it: every
phone, if in doubt. Never a menu, never a voicemail box after hours; the spreadsheet refuses a voicemail box and says the others. PhotonVox doesn't tell the group which phone dialed 911, but the alert
email does (if alerts are on).

The customer's own numbers get a 911 record too, each at its site's address: the publish of step 11 asks Hickory for it by itself (ARCHITECTURE §11a; by hand while
`HTC_E911_EMAIL` is empty), on the day the old provider gives its record up and not before. No 911 call shows them. Photon staff see in Platform, 911 when Hickory has confirmed each one.

**The dangerous phone is the old one after step 11.** When a number moves, the old provider marks its 911 record as given up, and the new one takes it over with a
record of its own: "the unlock (U) function code transaction record be sent by the donor SP and the migrate (M) function code transaction record be sent by the
recipient SP" [10]. If the second never comes, the record goes away [10]. So an old phone that is still plugged in may dial 911 and show nothing, or not dial at all. That
is why step 10 comes before step 11 and counts phones instead of asking whether they are gone.

**So the order can't be turned around.** Not "first the numbers, then the phones as we find time".

### Before the first phone, for each site

0. **Hickory's 911 reaches the center of this address**, in writing (G19). Hickory is a local telephone company: it hands 911 to the center of its own area. If the answer is no or isn't there, the site
   doesn't move onto Hickory's trunk.
1. The street address, with suite, floor or room, comes from the **customer**, who is asked to walk there. The old provider's record is compared with it. A
   difference is cleared up, not averaged.
2. Photon staff check it and record it. The spreadsheet can't do this: it only proposes an address, and one that differs from PhotonVox's is an error on its line.
3. The 911 number is registered at that address with the carrier, **under the customer's name** and not Photon's: the dispatcher reads it. The carrier's answer is recorded (`manage confirm-911`).
4. It rings phones in the building, all day and at night. A dispatcher calls it back.
5. Who is told when somebody dials 911 is set, with two people at least, **and alert email is switched on**: with `MONITOR_ALERTS=off`, today's default, nobody is emailed
   (ARCHITECTURE §11).
6. The customer is told, in plain words, when 911 may not work on an internet phone, and says that they understood, **before the service starts**. The rule is 47 CFR 9.11(b)(5) [11]. It names:
   a phone that was moved, a number from another area, no internet, no power, and the time until a new address is in the 911 records. The answer is **kept on record**, and stickers go to the
   customer or another notice nobody can overlook. **The words: `[attorney]`.**

### How it is proved without a call

- Each publish reads the 911 route out of the engine and refuses, or tells staff, when it isn't PhotonVox's (OPERATIONS.md §13). Reading isn't dialing.
- Each phone makes an **ordinary** outside call in step 7: the phone works, it reaches the carrier, and the other side sees the site's number.
- Somebody calls the site's 911 number from a cell phone: it rings where a dispatcher needs it to.
- The installer reads each phone's place from the list aloud while standing in front of it. A phone at the wrong site is moved in PhotonVox before it is used.
- 933 (a carrier's recording that reads the address back) isn't part of this: whether Hickory answers it is still open (ARCHITECTURE, question 23). Nobody dials it either.

### Afterward

**Leave each site's 911 number as it is, for good.** The alternative, moving 911 to the customer's main number once its new address record is confirmed, gains only
a familiar number on the dispatcher's screen and adds a day on which it can go wrong. It costs one number for each site.

### The ones people forget

Elevator phones, alarm panels, fire panels, gate and door phones, blue-light phones, a cordless phone in the workshop, the phone in the server room, fax machines
with a handset, credit card machines, and the provider's app on somebody's cell phone or laptop (it dials 911 by the old provider as long as it is signed in). Each is on the list with its own answer **before step 7**. An elevator
or alarm line never moves in a batch: Photon staff plan it alone, with the company that services it. If in doubt it stays with the old provider, paid and working,
until somebody signed off its replacement.

### Rules this touches

Direct dialing without a 9, telling somebody on site, and an address a responder can find are the operator's and installer's duty under 47 CFR 9.16 [12]. PhotonVox
does the first, and the second once alert email is switched on and goes "where someone is likely to see or hear it" (9.16(b)(2)). For the third, "dispatchable location" in a building with floors: `[attorney]` (G13). **Who is responsible for 911 while a number is
forwarded, and on the day it moves: `[attorney]`.**

---

## 5. Calls during the change, the numbers, and the way back

### Forwarding (step 8)

Metaswitch has what is needed: a line can forward everything, and can forward when its phone is unplugged ("Unavailable Call Forwarding" [13]). **An attendant
is the easiest:** "When Easy Attendant is turned off, you can either forward callers to another telephone number or play a message" [1]. So the main number is
moved by turning the attendant off with the temporary number set, and back by turning it on again.

**One temporary number for each number that rings something of its own.** A forwarded call arrives here as a call to the temporary number, and nothing in PhotonVox can see which number was dialed. With one
for the whole office, every direct number would end in the menu. So an office with a main number and twenty direct numbers needs twenty-one, and the 911 number besides; they go back to Hickory after
step 12. If Hickory can't lend so many: the main number and the groups are forwarded, and the direct numbers too, to the main one, so for those days their callers reach reception. Say it to the customer.

Set and try **before** the day, on one number: how many calls at once does a forwarded number take? Does the caller's own number come through, or the customer's? Who
pays for the forwarded minutes? A group whose first line forwards may still ring the others: forward the group's own number, not its members.

### Better, if the old provider agrees: point the numbers at us

On Metaswitch the provider can send a number to a trunk instead of a phone (the guides show "Trunking Destinations" with lines assigned to them [1]). A trunk from
its switch to PhotonVox would let **each number be switched over in a moment and back in a moment**, with the caller's number intact and no forwarded
minutes. The transfer between carriers then follows as paperwork, whenever it suits. For a few customers forwarding is enough. **For fifty or more this is the
way**, and it is the most important technical question to the provider. On our side it is one more upstream, which the platform already knows how to add; its limits,
its security and the fraud rules need a small plan of their own. 911 never goes over it.

### The transfer (step 11)

**First: can Hickory take these numbers at all?** A carrier can take over a number only where it is present, and Hickory is a local company. Ask with the list of numbers in step 1a, before anybody signs.

A transfer of several lines is not a "simple" one. The old carrier must do its part "within four business days unless a longer period is requested" (47 CFR
52.35(d), [14]). What the whole takes is longer: Telnyx tells its customers 15 business days or more [15], Bandwidth three to four weeks [16]. Hickory's own time isn't
known (ARCHITECTURE, question 5).

Most delays are a name or an address that differs from the old provider's record [15], [16]. So ask for the customer's record first and copy it letter by letter.
A toll-free number moves by another process and is asked about separately. Ask for all of a site's numbers on one day, a Tuesday to Thursday, in the morning, with
both carriers' people on the phone.

**So the calendar runs backward from the carriers' day.** The phones are on the desks and tried (step 7); then the request goes out; the carriers name the day, some weeks ahead; step 8 is three to five working days before it. The
letter is signed late enough that its 60 days cover all this (part 8). If the day moves, step 8 moves with it: nobody lives on forwarded numbers for weeks because a form came back.

### The way back

| Until | What goes back | How fast | What is needed |
|---|---|---|---|
| step 8 | nothing has changed | at once | nothing |
| step 8, until the evening | the forwarding off; people use the old phones | as long as switching it off takes: try it once on purpose | the old service still paid |
| that evening to step 11 | the same, and the old phones out of their box and plugged in | that, and a few minutes a phone | the box is in the building until step 11, each phone with its desk on it |
| after step 11 | the numbers, by another transfer | **a transfer's time again: days or weeks** | both carriers; the old service not yet canceled |

**On the day of step 11** the carriers may put the transfer off at the last moment. Then undo the publish of that morning (outside calls would show a number that isn't here yet): the forwarding still runs, and
nobody outside notices.

**After step 11 there is no quick way back.** That is why steps 8 to 10 exist and why nobody skips them to save a week. What helps after it: Hickory can send a number
somewhere else if the engine is down (ask: `911-SECOND-WAY-OUT.md`, question 5), and G1.

**Who decides, and when:** the person at Photon who leads the move, by two o'clock on the day of step 8 and step 11 (a proposal, like the numbers in this paragraph and the days in part 3;
the first five will say if they are right). Any of these means back: a number that reaches
nobody; more than one phone in ten not registered; anybody not sure about 911; a customer who asks.

### If the old provider doesn't help

It loses a customer, so count on slow answers. **Only the transfer needs it, and that it owes. The rest works without its good will, and takes longer:**

| We ask for | Without it |
|---|---|
| The list | The customer's administrator downloads the lines and the recordings and reads the rest from the screen (part 2); the bill has every number that is paid for. Then the walk through the building. **The customer record** (names, numbers, 911 information, hunting, freezes) is Hickory's to ask for with the customer's letter: Pennsylvania's rules oblige a local provider to hand it to the next one, within a day or so (52 Pa. Code § 63.203 [24]); `[attorney]` whether they reach this provider and this service |
| The 911 record | Not needed: Photon's own address check and number stand alone. Only the comparison is lost, so ask the customer twice |
| The forwarding of step 8 | The customer sets it: each line in its own page or by its star code, the attendant by switching it off (above). If a number can't be forwarded by them, it changes over at step 11 and not before |
| No forwarding at all | Steps 8, 9 and 11 become one: new phones on every desk and tried, 911 confirmed, then the numbers move. The old phones ring until then, so they stay plugged in; from the day before, everybody calls from the new one, 911 above all, and each old phone is unplugged the moment its number rings on the new one. **Callers may hear nothing for as long as the carriers need, and there is no way back.** Only for a small office that agreed to it in writing |
| The release of a phone | Every phone is new (part 6), so nothing |
| The transfer | It must make a valid request possible "without unreasonable delay" (47 CFR 52.34 [22]; the days: 52.35 [14]), and in Pennsylvania may refuse a number only when its service was shut off already (52 Pa. Code § 63.205 [24]): so the customer pays the last bills on time. Hickory sends the request again and complains: to the FCC, and in Pennsylvania through the commission's quick process for exactly this (§ 63.222 [24]). `[attorney]` before the first complaint |

**What it must never cost: the order.** 911 confirmed, new phones tried, old phones out, then the numbers. A provider that moves the numbers early, without asking, does the one dangerous thing: old phones still
in use whose 911 record is gone. So the request for the transfer goes out only when step 7 is done.

---

## 6. The phones: keep or replace

**Recommendation: replace.** New Grandstream phones, one scan and one tap each, set up and tried beside the old ones while those still work. It is the only way that
keeps two working phones on the desk through the whole change, and with it a way back in minutes.

| | Replace | Keep the Yealink phones |
|---|---|---|
| The change | side by side, days in advance | each phone stops at the old provider before it starts here: at every desk, on the day |
| 911 | two phones work | until it is set up here, this desk has **none**. Somebody stands there with a cell phone, one desk at a time |
| The way back | pick up the old phone | set the phone up again at the old provider |
| What the old provider must do | nothing | release every phone (below) |
| Software | can do it today | G3 and G4 first |
| Money | a phone for each desk | nothing, for now |
| How long they last | new | see below |

**The makers' dates decide it.** Yealink says of the SIP-T42S and the SIP-T46S: "discontinued since Mar 31 2022"; in the second to fifth year after that it "will attempt to
provide SW bug fixes" [17], [18]. By that the fifth year ends in **March 2027**: our sum, Yealink names no date, so ask the distributor in writing. A desk phone faces the internet; one whose maker no longer mends it isn't something to build on. (The T48S:
the page found gives June 30, 2022, for one version of it; ask Yealink.) Newer models (T5x, T4xU) may be worth keeping once `feature/yealink` is proven on a bench.
With it the change is gentler than the table says: the **old provider** points its phones to PhotonVox by changing three settings, and each comes over by itself (docs/YEALINK.md on that branch). It still needs that
provider's help, and each phone is without a line, and without 911, while it restarts.

**If a phone stays all the same**, two things hold it: the old provider's password in the phone, and Yealink's own service, which sends a phone to the provider that
registered it every time it starts, also after a factory reset. Only that provider or Yealink can release it there; Yealink wants the MAC, the serial number and a photo of the
label, and it "typically takes anywhere from a few hours up to 48 hours" [19]. A Grandstream phone is held the same way by the old provider's GDMS (GDMS answers 30011). Ask for
the release **on the day, not before**: until then the phone needs its provider, for 911 too.

**Who owns the phones?** Rented ones go back. The bill or the contract says it, not the customer's memory.

**Cordless phones, conference phones, door phones and adapters** each need a decision on the list; PhotonVox knows Grandstream's desk phones, adapters and paging
speakers.

---

## 7. 5, 50 and 500 customers

| | 5 | 50 | 500 |
|---|---|---|---|
| **How** | One at a time, all steps, the same person. The aim is to learn | In waves of the same kind: first simple offices, then menus with recordings, then the hard ones | A project of its own, with the old provider as a partner in it |
| **The list** | the spreadsheet, by hand | one export from the old provider for all, read by a small program written for **that** file (part 9) | the same, twice: once to plan, once just before, to see what changed |
| **The numbers** | forwarding, then a transfer | a trunk from the old switch, each number switched over by itself; transfers in batches behind it | the same trunk. Whether the numbers are transferred one by one or the whole block changes hands is a matter for the carriers and `[attorney]` |
| **The phones** | Photon installs | partners install, Photon checks the list; phones arrive with a label "desk 12, Ada" | a warehouse that scans and labels, installers by region, spare phones in every car |
| **911** | by hand, address by address | the same, by hand, address by address. Two people check each one | the same check, and a person whose only job it is. **This part never becomes a batch** |
| **Temporary numbers** | a few to twenty for each customer | with forwarding, a thousand; with the trunk, one for each site, for 911 | the same |
| **Calls at once** | the trunk has room | **add up the busiest hours** (their call logs) and compare with what Hickory's trunk takes; what comes in and goes out again (G1) counts twice | measured, with room to spare, on two carriers |
| **What must exist first** | Hickory's yes for each address (G19) | G1, G2, G4, G5, G14; the daily spend limit (ARCHITECTURE §15b, not built: one stolen password is a bill); the recorded times of the first five | also: a second engine that has carried real customers, a tested move between engines (ARCHITECTURE §17.9), people on call at night, a help line that can take a day's calls, billing |
| **Notices to customers** | each one signs | each one signs | perhaps a whole customer base changes provider: part 8 |
| **Stop when** | anything about 911 is unclear | two moves in a row went back | the same, or the queue of problems grows for a week |

**A full trunk is a 911 problem.** Fifty offices share one trunk, and nothing in PhotonVox keeps a line on it free for 911: when every line is in use, a 911 call may be refused like any other. Ask Hickory how many calls the trunk takes
at once, whether 911 goes through when it is full, and have more than the busiest hour needs. With the second way (G5) such a call goes out by the other carrier.

**Fifty offices "at once" are fifty mornings of step 8.** Each needs somebody in the building, somebody at the pages and somebody calling the numbers. With two teams that is five weeks, not a weekend. What can be done for all of
them together is steps 1 to 5; what can't is 911 (each address by a person), step 7 and step 8. Never put two customers' step 11 on one morning before one of them went well.

**After the first five, stop and look**: the times (part 11), what the list got wrong, which gaps came up. Then decide about fifty. One engine's real limit in calls and phones isn't measured
(ARCHITECTURE §5 keeps the figures, nobody has filled them in); do it before a wave, on staging, with SIPp.

**Never on one day:** more customers than people who can stand in an office that has a problem.

---

## 8. Permission, letters and notices

**This is a list of what is due, not legal advice, and none of the wording exists yet. Each `[attorney]` is a question for one, before the first customer signs.**

| What | Why | From | Status |
|---|---|---|---|
| **The customer's permission for their data**: their old provider may give Photon the list, the call records and the 911 record | A carrier "shall disclose customer proprietary network information, upon affirmative written request by the customer, to any person designated by the customer" (47 U.S.C. 222(c)(2), [20]). So it is a **written** request, that names Photon and says what | the customer | wording `[attorney]` |
| **The letter of authorization**: Photon (or Hickory for it) may move these numbers | A change of carrier needs the customer's verified order (47 CFR 64.1120(a), (c)); the form of a letter is in 64.1130 [21]: its own document, signed and dated, "inducements of any kind" kept out of it. It names every number, and the billing name and address | the person who may sign for the business | Hickory's form if it has one; wording `[attorney]` |
| **Its date** | The order goes out "within no more than 60 days" of the letter, but for some business agreements with a term (64.1130(j)). A plan that takes longer needs a new letter | Photon keeps the date | sign it when the date of step 11 is in sight |
| **Who it names** | "Any carrier designated in a letter of agency as a preferred carrier must be the carrier directly setting the rates for the subscriber" (64.1130(f)). Photon sets the rates, Hickory takes the number | | which of the two it names: `[attorney]` |
| **How long it is kept** | Two years at least (64.1120(a)(1)(ii); 52 Pa. Code § 63.203 [24]). So the letters are not among the files deleted at step 13 | Photon | a place for them is still to be chosen |
| **A freeze on the lines** | Some lines are "frozen": no change of carrier until the subscriber lifts it with their own provider (47 CFR 64.1190 [21]). Our letter doesn't lift it | the customer | asked in step 2 |
| **A company can't be kept from moving its number** | 47 CFR 52.34 and 52.35 [14], [22]: both providers must make a valid request possible | | for information |
| **The 911 notice, accepted** | 47 CFR 9.11(b)(5) [11] | every customer, before the service starts | wording `[attorney]` |
| **Photon's own standing**: registrations, filings, fees, who is the provider on paper, Photon or Hickory | ARCHITECTURE §19 and question 10, still open. **More customers make it more urgent** | Photon | `[attorney]` |
| **The people whose names are in the files** | names, emails, extensions, where somebody sits | | part 9, "What becomes of the files" |

**When a whole customer base changes provider.** 47 CFR 64.1120(e) [21] lets a carrier take over "part or all of another telecommunications carrier's subscriber base without obtaining each
subscriber's authorization and verification", if, no later than **30 days before** the transfer:

- it files a letter with the FCC (CC Docket No. 00-257) that names the parties, the services and the date, certifies compliance and has a copy of the customers' notice with it; and
- it gives **every customer a written notice**, also no later than 30 days before, with: the date; the rates, terms and conditions and how changes to them will be told; that the new carrier pays any charge for
  the change (with one exception, where it gets the customers by default and state law says otherwise); the right to choose another carrier, if there is one; that everyone who got the notice and hasn't chosen another
  will be moved, frozen lines too, and that a freeze is lifted by it; whether it handles complaints from before; and its toll-free number.

A change of these facts afterward is filed "no more than 10 days after the transfer date".

Questions for the attorney, in this order: **1.** Does this rule apply at all, when the service is internet telephony and Photon may not be a "telecommunications carrier"? **2.** Which
kind of deal is it: a sale of the customers, or each customer choosing Photon? Below a handful, signing each one is simpler and safer whatever the answer. **3.** Does the state want its own notice?
Pennsylvania has rules for a local provider that stops (52 Pa. Code §§ 63.301 to 63.310) and for moving customers between providers (from § 63.191 on) [23], [24]. **4.** The customers' contracts
with the old provider: may they be handed over, and do early-end fees apply? **5.** If the old provider **stops** its service instead of selling its customers, it has a notice and an application of its own to make
(47 CFR 63.71, which counts internet telephony in, 63.60 [25]), granted by itself on the 31st day at the earliest: who does what then, and may Photon speak to those customers before? **6.** Does taking over a customer
base need an approval as well as the letter (47 CFR 63.03 [25])? **7.** Who is named in the letter of authorization (the table above)?

**Never:** a customer moved who didn't ask, or wasn't told in time, because "the list was ready".

---

## 9. The spreadsheet

**Built, tested, off** (`MOVE_OVER_IMPORT=false`). It reads eight small tables, says everything that is wrong with its file and line, and puts the rest into the draft. **It never
publishes, never touches a phone, a carrier or GDMS.** Switched on, the Overview of a phone system has "Read from a spreadsheet".

| File | One line for each | Its columns |
|---|---|---|
| Sites | building | site (the name in PhotonID), street, unit, city, state, zip, **911 number**, outside calls show, hours, outside line digit |
| People | person or phone with an extension | name, extension, email, direct number, site (these five are the people table's own, with every heading it knows), voicemail |
| Numbers | number, also those still at the old provider | number, rings, after hours, hours, site |
| Groups | group | group, members, kind (ring, queue, pickup, page), order, ring seconds, then, extension, site |
| Menus | key of a menu | menu, key (greeting, 0 to 9, no key), goes to |
| Hours | stretch of days | hours, days, open, close, closed on holidays |
| Mailboxes | shared box | mailbox, email |
| Phones | phone on a desk | mac, extension, model, serial, site, keep |

- **CSV, one file for each table**, known by its headings and not by its name; the page has them for download. Not Excel workbooks: the API has no library that reads them, and a new one
  is a new door for hostile files. From Excel: File, Save As, **CSV UTF-8**.
- A place for a call is written `extension 101`, `group Sales`, `menu Main` or `voicemail 101`.
- **Three kinds of answers.** *Fix*: nothing goes in until it is right. *Can't*: PhotonVox has no match; it says what comes instead, and that is a gap to talk about. *Note*: worth knowing.
- **It only adds.** What the draft has stays as somebody left it; a difference is said. So the same files are read again on the day of step 11: by then the numbers are Photon's, and
  what waited goes in: the numbers, people's direct numbers, and what a site's outside calls show, if that is still its 911 number. The 911 number itself never changes here; a file that says another one is told so.
- **What is new is listed by name.** On the day of step 11 it must be numbers, and what a site shows. Anybody else in that list was taken out of the draft since, or has another name or extension there: correct
  the file, or that person comes back.
- **One mistake is said once**, where it was made.
- **A number Photon doesn't hold for this customer never gets in.** It waits, in a list. As a site's 911 number it is an error.
- **A 911 address** that differs from the one PhotonVox has is an error. A new one goes to Photon staff, like one typed on the Sites page.
- **The 911 number must ring somebody.** One that goes to a voicemail box is an error. One that leads to a menu, or to voicemail after hours, is said.
- **Phones** are checked and listed for the person who adds them. A phone at another site than its person is an error, because of 911.
- **One set of rules for people.** The People file goes through the people table's own importer (`app/document/importer.py`): the same headings (`contract/people/headings.json`), the same rules, the same
  words, the same extensions given out. A test sends thousands of random lines through both and compares. Two differences are meant: the file has a voicemail column (the table says that it left it out), and
  the file may name a direct number that is still on its way. For people alone, Users, Import users is the quicker way.
- For people who may build in the whole organization. Not on a phone system that was taken over in place.

**Hostile files.** At most 12 files, a million characters together, 2,000 lines and 40 columns each, 500 characters in a cell; a file is text and nothing in it is run. A formula
(`=`, `@`, `+` and `-` before anything but a number) is refused, and so is a character nobody can see. A site is found by its name among this customer's own; ids aren't read. Another
customer's number reads exactly like one nobody has. The document's own rules (`app/document/model.py`) have the last word, and publishing checks everything again.

**What becomes of the files.** They are read and forgotten: nothing is stored but the draft, and the audit log has counts, no names. The copies people send by email or keep in a folder are
the leak. Keep them in one place, and delete them at step 13.

**An export from the old provider** is a class in `app/moveover/sources.py` that fills the same tables and names the line of its own file; the checks, the page and the tests stay. **Write
it when a real file is on the table**, not from a description: the only columns any public guide names are name, number and department.

**Between "Put it into the draft" and the publish** nobody else should change that phone system: adding a user on the Users page publishes the whole draft, these files with it. The page says so.

**Not built:** keeping the files or the list of waiting numbers (they are sent again); a phone's keys; adding the phones from the list; recordings.

---

## 10. Every feature, side by side

"Same" means the customer notices nothing. The G numbers are part 1's. Features from the maker's list [13] and the administrators' guides [1], [2], [6].

| On Metaswitch | On PhotonVox | |
|---|---|---|
| **People and numbers** | | |
| Line, extension, name | user, extension | same; first digit and length: G11 |
| Direct number for each person | direct number | same |
| Departments, with an administrator each | sites; an admin can be limited to some | a department isn't a building: usually leave it out |
| Two or more numbers on one phone | one line on each phone | gap, small: a second number rings the same extension |
| Shared line on several phones ("bridged line") | a ring group, or two phones on one extension | gap: no "pick up the held call by its light". Park instead |
| Toll-free numbers | a number like any other, if the carrier has them | ask Hickory |
| Name shown to the people they call | not set in PhotonVox | ask Hickory (ARCHITECTURE, question 7) |
| **Calls to a person** | | |
| Forward always | the person dials `*72`; the admin has no setting | works; to an outside number for a group or menu: G1 |
| Forward when busy, not answered, unplugged | "if they don't answer", with busy and off separately | same inside; outside: G1 |
| Find me, SimRing: the cell phone rings too | none | G17; designed as phase 4 of CALL-HANDLING-PLAN |
| Do not disturb | `*78` | same |
| Reject, accept, forward or ring differently by caller; refuse hidden numbers; several "profiles" | none; blocking callers is planned for R2 | G17 |
| Call waiting, hold, transfer, three-way | on the phone | same |
| Call back the last caller, trace a call | the phone's own list | small; malicious calls: by hand, through Hickory |
| **Groups** | | |
| Hunt group, linear (the first line that is free) | ring group, one after another, each for its ring time | close: try it with the customer |
| Hunt group, circular, round robin, longest idle | all at once | G7 |
| Hunt group with waiting callers, sign in and out, reports, a supervisor who listens in | none | G7 |
| Rings all at once ("MADN") | ring group, all at once | same |
| Members outside the company | none | G1 |
| Pickup group ("dialing access code \*11" [6]), directed pickup | none | G6 |
| Paging, push to talk | paging group with its own extension, paging speakers | same or better |
| **Menus and hours** | | |
| Easy Attendant: one menu, or open and closed; keys to a person, a mailbox, a message | menu, with other places when closed; it plays three times when nobody presses a key | same, but for the message key: G8 |
| Premium Attendant: ten periods, menus that lead to menus, `*` and `#`, error settings | menus lead to menus; two periods | G8 |
| Dial by extension, by name, voicemail by extension | none | G8 |
| Recorded announcements | text, spoken | G2 |
| Special days | US federal holidays | G9 |
| The attendant switched off: forward or a message | change what the number rings, and publish | works; outside: G1 |
| An extension for a group or menu | none | G10 |
| **Voicemail and fax** | | |
| Box, PIN, message light, message by email | the same; the email needs the engine's outgoing mail set up (part 1) | same; new PIN, empty box: G16 |
| Several greetings (busy, closed, for colleagues), a spoken name | one greeting, recorded on the phone | small |
| Text of the message, message box for a group, forwarding of messages | shared box; no text, no forwarding inside | small |
| Reach the operator from the greeting | none | small; ask who uses it |
| Fax to a mailbox | none | G12 |
| **Dialing** | | |
| 9 for an outside line | per site, 8 or 9, and never needed | same |
| Short codes to people and outside numbers | none | G17 |
| Account codes | none | G17. Law offices bill by them: ask |
| Blocking by kind of call | call classes and blocking for the organization; not by person | gap for a phone in a lobby: ask |
| International | off; an owner switches countries on | tell customers who call abroad **before** step 8 |
| 411 and the other three-digit numbers | off unless switched on (ARCHITECTURE decision 34); 988, 711 and 311 always work | say so |
| **Phones** | | |
| Yealink, Polycom, Cisco, Mitel, Grandstream and others | Grandstream; Yealink on a branch, off | G3 |
| Keys: line, busy lamp, speed dial, park, pickup | none are set; on a branch, off, all but pickup | G4, G6 |
| Park with fixed places, by department | `*5900` parks and says the place; `*5901` and on picks up | works by dialing; keys: G4 |
| Music on hold, own file, by department | the standard music | G17 |
| Hot line, warm line | a door station that rings a person | ask what it is for |
| Door, gate, elevator, alarm lines | door stations; an adapter, by Photon staff | part 4 |
| **911** | | |
| Address for each person | address for each site | G13 |
| 911 wherever the customer is | the carrier's own area | G19 |
| Notice of a 911 call by email or a phone call | email, and on the dashboard | the call: gap, small. Check that alerts are switched on (`MONITOR_ALERTS`) |
| **App and web** | | |
| MaX UC (Accession) on cell phone, PC and Mac: calls, texting, chat, presence, meetings | in the browser (not switched on), Android (test) | G15 |
| The person's own page: forwarding, voicemail, contacts, call list | My phone, for the app | gap: the person has no page for voicemail or forwarding; `*97`, `*72` and email |
| Company contacts, own contacts | none on the desk phone | gap, small |
| Integration with Outlook, a CRM, Teams | none | ask who depends on it |
| The administrator's page | PhotonVox | better: every phone's state, publish and undo |
| Call logs as a file | the dashboard's figures | gap: no download. Take the old provider's logs along before step 13 |
| Call recording | none | G17; Pennsylvania needs everyone's consent (ARCHITECTURE §18) |
| **Other** | | |
| Limit on calls at once | the trunk's, shared by every customer | ask for the busiest hour from the call logs (part 7) |
| SIP trunks, a PBX of the customer's own | none | G18 |

---

## 11. Time: what is known and what to measure

**Known, with a source:** the old carrier's part of a transfer of several lines, four business days [14]; the whole transfer, 15 business days or more [15] or three to four weeks [16], as two
carriers tell their customers; a Yealink phone's release, a few hours to 48 hours, as one provider tells its customers [19]; 30 days' notice when a customer base changes provider [21].

**Not known**, and no public figure is worth repeating. ARCHITECTURE's "under 10 minutes for a typical small office" is a target nobody has measured. **Write these down for each of the first five**, in minutes,
with the number of phones beside them:

1. from the first request to the old provider until its list is there; and how much of it was wrong
2. filling the spreadsheet; how many errors the first check found
3. the walk through the building
4. from asking for an address to the carrier's confirmation
5. looking through the draft until it is published
6. one phone: from the box to "tried and ticked off"
7. forwarding on, for all numbers; and off again (**try it once on purpose**)
8. from the letter to the day the numbers moved, and how often the request came back
9. from the numbers' move until every one was called from outside
10. calls for help in the first two weeks, by kind

The date for a customer comes from 4 and 8, which others decide. Everything else fits inside that.

---

## 12. Questions

### For the old provider's phone team

1. For **one** customer of ours to look at together: what can you write out of your system into files, and what does such a file look like (names changed)?
2. Is the "Download all Lines" button on for your customers? Can you add the extension, the email and the kind of line to it?
3. Can you give us each customer's hunt groups, pickup groups, menus with their keys and schedules, forwarding and short codes as a list, or does somebody have to read them from the screen?
4. Can you save the recordings of a menu for us, or does the customer have to?
5. Which 911 address does your 911 company have for each number? Can we have that list, and who changes it on the day a number moves?
6. How many customers use queues, fax, call recording, account codes, texting or the phone app? How many have an elevator or alarm on your lines?
7. Which phones do they have, who owns them, and will you release them from your system on the day we agree?
8. Can you **send single numbers from your switch to ours over a trunk**, and back, before they are transferred? If not: how many calls at once can a forwarded number take, does the caller's number come through, and who pays?
9. How does a number transfer away from you work: what do you need, how long does it take, who do we call on the day, and are there numbers that can't be moved?
10. Is any of this your own, or run for you by another company? Until when does your contract for the system run?

### For Hickory

Beside the questions in ARCHITECTURE §22 (4 to 7):

1. **Which areas does your 911 reach?** For this list of addresses: does each call go to the center that serves it? In writing. (G19)
2. Which of these numbers can you take over? Which not, and why? (step 1a)
3. How many numbers can you lend for some weeks, and what does each cost: one for good at each site, and one for each number that is forwarded? (part 5)
4. How many calls does our trunk take at once? Does a 911 call go through when it is full? (part 7)
5. Whose name is on a 911 record you make for us? We want the customer's.
6. When a call comes in to our number and we send it out again to a cell phone: may it show the caller's own number, and what do you need with it (a Diversion header)? (part 14)
7. On the morning a number moves: who presses the button, when do calls reach us, and who do we call?

### For Connor

1. **G1, G2 and G4 before the first customer from another provider?** Recommended: yes, in that order. Without them only the simplest offices can come. G4 is built and waits for its bench test.
2. **New phones for everyone?** Recommended: yes (part 6). Who pays, and is it part of the offer?
3. **One extra number for each site, for 911, for good?** Recommended: yes (part 4). Hickory's price for it isn't known.
4. **How many moved customers may be on the one engine and the one trunk before G5?** Recommended: five, and Hickory Church is told nothing changes for it.
5. **Is a deal with a provider "each customer signs" or "the base is sold"?** It decides part 8. Recommended: the attorney before the first talk about price.
6. May outside calls show the customer's own number while it is still at the old provider? Recommended: no, keep the rule; make the days short.
7. **Only customers in the area Hickory's 911 reaches, until Hickory or another carrier says otherwise in writing?** Recommended: yes (G19).
8. The questions of the two build plans: end of part 14 and of part 15.

---

## 13. Sources

Read on 2026-12-23. All public. Nobody's portal was opened.

1. CommPortal User Guide, version 9.5.40, as given out by a US carrier: <https://info.momentumtelecom.com/rs/476-ZWP-927/images/CNG%20MaX%20CommPortal%20UG.pdf> (lines p. 59, extensions p. 70, short codes p. 68, phones p. 63, call logs p. 76, 911 notices p. 81, attendants pp. 87 to 98, greetings p. 40, emergency location p. 21, trunks pp. 53 to 66)
2. Hosted PBX Administrator Guide of another US carrier: <https://airespring.com/wp-content/uploads/docs/user-guides/hosted_pbx_administrator_guide.pdf> (lines 3-1, phone profile export 4-6, groups chapter 5, short codes 6-4)
3. Metaswitch, MetaSphere Messaging, product sheet, 2011: <https://info.metaswitch.com/hs-fs/hub/415294/file-1793957173-pdf/PDFs/Metaswitch-Metasphere-Messaging.pdf>
4. Hosted Voice CommPortal User Guide, 2013: <https://optimumlightpathvoice.com/LightpathHostedVoiceCommPortalGuidev01-10-13.pdf> (faxes 2.3.2, contacts 2.4.2)
5. CommPortal End User Guide, 2018: <https://nhcgrp.com/wp-content/uploads/2019/09/CommPortal_User_Guide.pdf>
6. CommPortal Admin Guide, 2021: <https://www.firstlight.net/wp-content/uploads/2021/05/13-CommPortal-Admin-Guide.pdf> (hunt groups pp. 5 and 6, pickup p. 7)
7. A company that moves providers off Metaswitch: <https://www.vox-matic.com/metaswitch-to-netsapiens-migration> (its own advertising)
8. Metaswitch, MetaView Explorer, product sheet, 2018: <https://info.metaswitch.com/hs-fs/hub/415294/file-1797525640-pdf/PDFs/Metaswitch-Metaview-Explorer.pdf>
9. Award Consulting, "7 Ways to Simplify Your Life with the Metaswitch APIs": <https://www.awardconsulting.com/7-ways-to-simplify-your-life-with-the-metaswitch-apis/>
10. NENA 02-011, version 7.1 (2012), section 21: <https://cdn.ymaws.com/www.nena.org/resource/resmgr/Standards/NENA_02-011-v7.1_9-1-1_Data_.pdf> (there may be a newer one; Hickory's 911 company knows which it follows)
11. 47 CFR 9.11: <https://www.ecfr.gov/current/title-47/section-9.11>
12. 47 CFR 9.16: <https://www.ecfr.gov/current/title-47/section-9.16>
13. Metaswitch Feature List, release 9.0: <https://www.flexipsolutions.com/wp-content/uploads/Metaswitch-Feature-List-9.0-12-5-14-1.pdf>
14. 47 CFR 52.35: <https://www.ecfr.gov/current/title-47/section-52.35>
15. Telnyx, how long a transfer takes: <https://telnyx.com/sip-trunks/how-long-does-number-porting-take.md>
16. Bandwidth, the same: <https://www.bandwidth.com/support/en/articles/12823390-how-long-does-it-take-to-port-a-phone-number>
17. Yealink, SIP-T42S: <https://www.yealink.com/en/product-detail/ip-phone-t42s>
18. Yealink, SIP-T46S: <https://www.yealink.com/en/product-detail/ip-phone-t46s>
19. Olatti, freeing a Yealink phone: <https://help.olatti.com/articles/9436644-removing-a-yealink-phone-from-a-third-party-provisioning-server>
20. 47 U.S.C. 222: <https://www.law.cornell.edu/uscode/text/47/222>
21. 47 CFR 64.1120, 64.1130 and 64.1190: <https://www.ecfr.gov/current/title-47/section-64.1120>, <https://www.ecfr.gov/current/title-47/section-64.1130>, <https://www.ecfr.gov/current/title-47/section-64.1190>
22. 47 CFR 52.34: <https://www.ecfr.gov/current/title-47/section-52.34>
23. 52 Pa. Code chapter 63, subchapters M and N: <https://www.law.cornell.edu/regulations/pennsylvania/title-52/part-I/subpart-C/chapter-63>
24. 52 Pa. Code chapter 63, subchapter M, the text (§§ 63.191 to 63.222): <https://www.pacodeandbulletin.gov/secure/pacode/data/052/chapter63/subchapMtoc.html>
25. 47 CFR 63.03, 63.60 and 63.71: <https://www.ecfr.gov/current/title-47/section-63.03>, <https://www.ecfr.gov/current/title-47/section-63.60>, <https://www.ecfr.gov/current/title-47/section-63.71>

The federal rules (9.11, 9.16, 52.34, 52.35, 63.03, 63.60, 63.71, 64.1120, 64.1130, 64.1190) were read again on 2026-12-24 in the government's own text (eCFR, as of 2026-12-01), and [15], [16], [18], [20] and [24] at their pages: every quotation here stands
there. What they mean for Photon is for the attorney.

---

## 14. Build plan: calls to an outside number (G1)

**Status: a plan, 2026-12-24. Nothing of it is built.** It works out phase 4 of [CALL-HANDLING-PLAN.md](CALL-HANDLING-PLAN.md) (its decision 7: "owner-approved per customer"), without the parts
about a person's own cell phone ringing along.

**What it is for:** after hours the answering service; "for emergencies press 9" to the on-call phone; nobody in the group answers, so a cell phone rings; the building burned down, so
everything goes to the owner.

### The idea: an outside number has a name, and one door

- A number outside is entered **once**, under a name ("On-call phone"), and used by that name. Who is on call this week changes in one place, not in four menus.
- A call to it goes out **through the same routes as a call somebody dials**: the block list, the call class, the carrier, and the daily limit once it exists (ARCHITECTURE §15b). There is no second way out of
  the engine, so nothing has to be made safe twice.

### The document

```
Outside {                          # PhoneSystem.outside: {key: Outside}, at most 20
  name:    Label                   # "On-call phone"
  number:  "+1" and ten digits     # see the rules below
  shows:   one of the organization's numbers      # what the person called sees
  ring_seconds: 10..60 = 25
  confirm: bool = true             # "press 1 to take this call"
  then:    Target | absent         # nobody took it; absent: the call ends
}
ToOutside { outside: Key }         # one more kind of Target: a number's open and closed, a menu's key and timeout, a group's "then", call rules
Calling.outside: bool = false      # may calls go to outside numbers at all: an owner's switch
```

- Not a member of a ring group in the first step: that is another road through FusionPBX (its ring group script dials an outside member by itself, without our caller ID and our limits). "The group, then the
  cell phone" covers most of it. Second step, below.
- Never a door station's outcome (it needs the "#" that opens the door proved on an outside call, which it is not) and never a paging member.
- `then` may not lead back to an outside number: one is enough, and the loops stay easy to see.

### Rules (`app/document/validate.py`, critical)

| Rule | Why |
|---|---|
| Only the `national` class, not blocked by the organization's block list, and `toll_free` when that is on. Checked with the compiler's own patterns (`classes.PATTERNS`, `blocking.block_route`), not a copy. **Never** international, premium or a high-cost area code, also when the organization may dial them | the expensive half of toll fraud |
| **No area code that is a service code** (911, 411, 988...): refused although the numbering plan has none | 911 and 933 can't be a destination: `E164` takes ten digits, and this closes the look-alikes |
| Not one of the organization's own numbers, and not a number that is on its way to it (G14, once there is a list) | a call that goes out and comes back in, for ever, on two lines each time. **While a customer moves, its old number is forwarded to us**: sending our calls to that number is exactly this loop |
| `shows` is one of the organization's numbers | only held numbers, as everywhere (ARCHITECTURE §10) |
| A site's 911 number may not lead outside before it has rung phones of that site, at every hour | a dispatcher who calls back must reach the building first; an on-call phone after that is better than voicemail |
| A person's rule, a group or a menu that leads outside counts in the loop check and in the sentence "rings 25 seconds, then..." | what `_loops` and `effective_calls` do today |
| Used but `calling.outside` is off: a problem on that setting, not a dead end for the caller | |

### Who may

- Switching `calling.outside` on is an **owner's** change (`policy.widened`, `vox.calling.policy`), as for a country.
- Adding, changing or removing a number needs **`vox.forwarding.external`** (it is in the roles and used by nothing today; admins have it). A site-limited admin can't: menus and groups are the whole organization's.
- Each change is in the audit log with the old and the new number's last four digits, and **the organization's contacts and Photon are emailed at once** with who did it. A stolen sign-in that sends a customer's
  calls to a stranger is the attack to expect; the bill is the smaller half of it.

### On the engine (`app/engine/fusionpbx.py`, critical)

One dial plan for each outside number: `photonvox.outside.<key>`, number `outside-<key>`, order 103 (after 911, groups and menus). It holds no bridge. It:

1. sets the caller ID to `shows` (`outbound_caller_id_number`, the one the routes use) and clears the name;
2. sets the call class for this call: `toll_allow=national`, or `toll_free` for such a number, **as a constant**, never the caller's or a member's;
3. sets where a call goes that nobody takes: FreeSWITCH's `transfer_on_fail` with the causes for no answer, busy and refused, to `then` or the hang-up plan. (The routes' own `continue_on_fail` moves on to the
   next carrier for a carrier's failure only; a phone that rang must not ring again through the second one.)
4. for `confirm`: plays "press 1 to take this call" to the person called (FreeSWITCH's `group_confirm_key` and `group_confirm_file`), so a cell phone's voicemail never takes the call;
5. transfers to the eleven digits, which then meet `photonvox.block`, the daily limit, and `photonvox.national` like any dialed number.

- **No more than 4 such calls at once in an organization** (a fifth goes to `then`), counted on the engine (`limit`). It is what ends a loop nobody could foresee (the cell phone is forwarded back to the office),
  and it keeps lines free for 911, since every such call uses two. The dial plan check (`check_xml`) learns this one form of `limit`, and nothing else.
- `FORWARD` and `check_forward` learn the shape `outside-<key>`, so call rules may use it. The compiler's `_dest` gives `outside:<key>`.
- Everything is written only when the document has an outside number: every other customer's rows stay byte for byte as they are (the golden files prove it, Hickory's zero-row publish too).
- **To prove on a scratch engine first, before a line of the builder is written**, because it was only read: that the class set in step 2 survives the transfer; that `transfer_on_fail` fires after the route's bridge; that the
  ring time can be given although the route clears `call_timeout`; that the confirmation is asked of the person called and not of the caller. If one of them doesn't hold, the plan bridges by itself with the route's own builder,
  and the block list is checked at compile time and the daily limit by the same switch as §15b's.

### Caller ID

The person called sees **the customer's number**, never the caller's. A carrier signs for the number we show, and may refuse or mark one we don't hold. So an on-call person sees "the office" and hears "press 1".
An answering service that tells its customers apart by the number called gets a `shows` of its own. Showing the caller's number, with a Diversion header, is a question to each carrier (part 12, for Hickory, 6), later.

### 911

- An outside number is never a way to 911, and a call that was sent outside never reaches the emergency route: its digits are eleven and fixed. A test runs every document's outside numbers through every emergency and service pattern, with each prefix.
- 911 dialed **by** the on-call person on their cell phone is that phone's own.
- What a phone's 911 call shows doesn't change. Whether a dispatcher who calls back ends outside: the rule above.

### The pages

- **Call flows**: a section "Outside numbers": name, number, what it shows, how long it rings, "Ask them to press 1 first" with the line "On for a cell phone, so its voicemail doesn't take the call. Off for an answering service.",
  and "If nobody takes it". Off for the organization: one sentence that says an owner switches it on, and for an owner the switch, on the Calling page.
- **Every picker** (`TargetPicker`) gets a group "Outside numbers". Everywhere a target is shown: "On-call phone, (724) 555-0123, outside".
- **Removing** one that is in use says where, as for a mailbox.
- The Dashboard and the call list show such a call as one that left, with the last four digits, as today.
- **The spreadsheet** (part 9): one more file, "Outside numbers" (name, number, press 1), and the place `outside On-call phone`. The sentence "can't send calls to an outside number yet" goes.

### Second step: a cell phone that rings with the group

A ring group's member may be an outside number: written to FusionPBX as `loopback/outside-<key>/<domain>`, so its script dials our own plan and every rule above holds. `confirm` is then always on. Only after a proof on the scratch
engine: the group stops ringing the cell phone when somebody at a desk answers, and the other way round.

### Tests

- Unit: each rule with a line that fails without it; the two critical modules stay at 100%; the emergency patterns against every outside number (property test); a document without one compiles byte for byte as before; `then` chains and loops.
- Policy: an admin can't switch it on, a site-limited admin can't touch it, a person without the capability can't change a number; the email goes out once, with four digits.
- Another organization: its number as `shows` is refused like nobody's; its outside numbers are never seen.
- Scratch engine, with SIPp as the caller, the cell phone and the carrier: taken with 1; not taken; busy; the cell phone's voicemail answers; the caller hangs up while it rings; the fifth call; the carrier refuses and the second takes it; a loop that is
  sent back in. **Then the post-publish check**, which must say "reached outside-<key>" and let no call out. Never 911, 933 or an N11 number.
- One real call to Photon's own cell phone, on staging's carrier, before the first customer.

### Deploy and way back

No migration: it is in the document. **An older version can't read a document that has an outside number.** So before going back: take them out and publish, or keep the statements that do it in DEPLOY.md, tried by a test (as the second way for
911 does). API and web together; an older page doesn't know the new kind of target and must say "something newer" instead of dropping it: check `targetText` and `toTarget` for that first.

### Questions for Connor

1. May admins change the numbers once an owner has switched it on? Recommended: yes, with the email.
2. At most 4 such calls at once for each organization? Recommended: yes; staff can raise it for one.
3. Must the daily limit (§15b) exist first? Recommended: no, for national numbers with the limit of 4. Yes before anything international.

---

## 15. Build plan: recorded greetings (G2)

**Status: a plan, 2026-12-24. Nothing of it is built.**

**What it is for:** the customer keeps the voice their callers know. A greeting is typed and spoken, as today, **or** a recording that was uploaded.

### The recording

| | |
|---|---|
| **Taken** | WAV or MP3, up to 2 minutes. Metaswitch's voicemail is "8 kHz 8 bit mono WAV" [3]; what its attendants' downloads are, nobody here has seen yet |
| **Turned into** | WAV, 16-bit PCM, one channel, 8 kHz if the file has no more (a phone system's own recordings don't), else 16 kHz as our spoken ones |
| **Where that happens** | **in the browser**: it already knows how to read every sound file (`decodeAudioData`), and the person hears the result before it is sent. So the server never opens an MP3: no decoder, no `ffmpeg`, no hostile file for one |
| **What the server does** | takes exactly one form and nothing else: reads it with Python's own `wave`, checks channel, width, rate and length against the real number of bytes, and **writes a new file from the samples**, so nothing else that was in the file is kept |

To check first: that Chrome, Safari and Firefox read the 8-bit telephone WAV (G.711) old systems write. Where one doesn't, thirty lines of our own do: it is a table of 256 values.

### Data

```
recording                          -- migration; row-level security as every table of an organization
  id, tenant_id, name              -- "Main menu 2025", unique in the organization
  file                             -- "photonvox-<32 hex>.wav": a hash of the organization's id and the sound
  words                            -- what it says, typed by the person: for the page, for search, and to compare with the keys
  seconds, audio (bytea), created_at, created_by_label
```

- **The document names it as it can already: `"greeting": "recording:photonvox-<32 hex>.wav"`.** Two things follow. The version before this one can read and publish the document, and plays the file that is on the engine, so
  **the way back is free**. (A new word such as `upload:...` would be read as text by the old version, and callers would hear a voice say "upload colon".) And vox-agent takes the name as it is
  (`SOUND` in `agent/vox_agent.py`), so **no engine changes**.
- The name comes from the sound: a new recording is a new name, a published version keeps its own, and undo plays the old one again. A hash with the organization's id in it, so nobody can name another's.
- **Space:** 2 minutes at 16 kHz are 3.8 MB; vox-agent takes 6 MB. At most 50 for an organization, 100 MB. The proxy in front of the API refuses large bodies (DEPLOY.md; the importer counts on 2 MB): this one path needs 4 MB. The sound travels as the body itself, not inside JSON.

### Publishing

- `service._greetings` keeps skipping `recording:`; `_put_greetings` also puts the uploaded files of the plan on the engine, from the table, before the rows. So a rebuilt engine, a standby and a move to another engine get them like spoken ones.
- A greeting that names a file of ours the table doesn't have is a **problem** in words before a publish ("The recording of the menu "main" is gone. Choose another."), checked by the route and the publish, never by the pure validator alone (it has no database).
  A file a taken-over engine had already (Hickory's) is left as it is, as today.
- Deleting is refused while the draft or one of the last 20 versions names it.
- **Clone** (`document/clone.py`) copies the document's words but not the sound: the other organization's file would be missing. The route copies the recordings that are used, under the new organization's hash, if the person may see both.

### The page

- **Call flows, menu**: "The greeting is: spoken from text | a recording". A recording: choose one, or "Upload"; play it; name; "What it says" (needed: it is what the page shows, and what somebody reads to check the keys).
- **The keys**: under the player, the menu's keys in words ("1 rings Front desk"), and a box to tick: "I listened to it, and it fits these keys." A recording that promises "press 3 for billing" with nothing on 3 is the mistake to expect
  after a move.
- **The spreadsheet** (part 9): the greeting's line may say `recording Main menu 2025`, the name of one uploaded before. Anything that looks like a file or a path stays refused.
- Later, not now: recording by phone (call, speak, hang up), and recordings for closed days.

### Who may, and what about the law

- Whoever may build in the whole organization. In the audit log: name, seconds, hash; no sound.
- The voice belongs to somebody: a recording made by an agency or a former employee may not be free to use elsewhere. One line beside the upload, "Do you have the right to use this recording?": **wording `[attorney]`**.
- It is a message to callers, not the recording of a call: nothing here records anybody.

### Limits against abuse

Files: length and size as above, 20 uploads an hour for each organization. The sound is played to callers and offered back to people of that organization only, as `audio/wav` with `nosniff`, never under the web app's own address, so a file that is something else can't
run there. No name from the person reaches the engine: the file's name is a hash, the menu's description is made harmless as today (`plain`).

**911:** untouched. A menu, recorded or spoken, is still the wrong thing for a 911 call back (part 4).

### Tests

- Unit: a WAV that lies about its length, has two channels, 24 bits, other chunks, a header and nothing else, an MP3 named .wav, 121 seconds; the new file has the samples and nothing more; the hash differs between two organizations with the same sound.
- API: another organization's recording is not found, not played, not nameable in a document; row-level security; delete while used; clone; undo to a version with an older recording; a publish with the row missing is refused before anything is written.
- The version before reads the new document: a menu with such a greeting passes the rule that is in production today (`RECORDING`), kept as a fixture.
- Golden files: nobody else's rows change. A plan with a recording has the file in both greeting columns.
- Web: the conversion against a known file (rate, length, first samples); a file that isn't sound; the keys' box; three sizes and the keyboard.
- Scratch engine: a SIPp caller hears the recording three times and then the menu's exit; staging with a recording from a real phone system, listened to on a desk phone and a cell phone.

### Deploy and way back

One migration that only adds a table. API before web. The proxy's limit for the one path. The way back needs nothing: the version before publishes the same document, as long as the engine keeps the files.

### Questions for Connor

1. Up to 2 minutes, WAV and MP3? Recommended: yes.
2. Is "What it says" needed for each one? Recommended: yes; it takes a minute and is what makes a wrong recording visible.
3. The same for other languages: a recording per language, or one menu per language as today? Recommended: as today.
