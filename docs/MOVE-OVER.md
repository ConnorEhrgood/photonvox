# Moving a customer over from another provider

Written 2026-12-23. **Status: a plan, and one piece of it built.** The spreadsheet importer (part 9) is built and tested, and off. Nothing here has moved a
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

---

## 1. What is missing

What a business phone customer on Metaswitch may use today and PhotonVox can't do, worst first. "Stops" means: a customer who uses it can't move until it is
built or they agree to live without it. How many customers use each one is the first thing to count (part 12).

| # | Gap | Stops? | What happens without it | Recommendation |
|---|---|---|---|---|
| G1 | **A call can't go to an outside number**: no menu key, number, group or "nobody answers" can lead to a cell phone or an answering service. Only a person can forward their own phone (`*72`) | **Yes**, for anyone with an answering service, an on-call phone or a "press 9 for emergencies" | The call has nowhere to go after hours | **Build first.** It is already designed as phase 4 of `CALL-HANDLING-PLAN.md`. It is also the way back after the numbers have moved (part 5) |
| G2 | **No recorded greetings.** A menu speaks typed text; a recording can only be one that was already on an engine we took over | **Often.** Most attendants have a recording somebody paid for | The greeting is typed and spoken by a synthetic voice | **Build**: upload a WAV or MP3 for a menu. Attendant recordings can be downloaded from Metaswitch one by one (part 2) |
| G3 | **Yealink phones can't be set up.** PhotonVox sets up Grandstream phones only. A branch is on it (`feature/yealink`) | **Yes** if the customer keeps their phones | Every phone is replaced | Replace, don't wait: the T42S and T46S have been off sale since 2022-03-31 and the maker's fixes run out in March 2027 (part 6) |
| G4 | **No keys on phones**: who is busy, a colleague's extension, park. PhotonVox sets up line 1 and nothing else, on any phone | **Often**: reception lives by these keys | Reception works blind | **Build with G3**: one key layout for each group, not for each person |
| G5 | **No second way out, for 911 above all, and no standby engine.** One engine, and 911 leaves it by one trunk to one carrier | **Yes, for many customers at once** | One failure takes every moved customer's calls and 911 with it | Not before the first few customers, but **before the first group**: `911-SECOND-WAY-OUT.md` part 2 and the DC10 standby (ARCHITECTURE decision 19) |
| G6 | **No pickup** of a phone that rings on another desk, for a group or one extension. Left out on purpose: FusionPBX's version also lets a phone take answered calls (ENGINE.md, "Never added") | **Depends** | People walk to the phone, or everybody's phone rings | Build a safe one of our own: ringing calls only, inside one group |
| G7 | **No waiting line** (queue): calls held in order with music, people signing in and out, calls shared out in turn, reports | **Yes**, for a customer with a service desk | A ring group: callers hear ringing | Planned for R2. Leave customers with real queues for last |
| G8 | **Menus are simpler**: open and closed only (Metaswitch has up to ten periods), no dialing an extension or spelling a name from the menu, no repeat, no `*` or `#`, no message that plays and comes back | **Depends** | Callers who know an extension can't use it | Build "dial an extension at any time" and "repeat"; look at the rest when a customer needs it |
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

**The short of it:** a customer with desk phones, a simple menu, ring groups and voicemail by email can move today, on new Grandstream phones and with a spoken
greeting. G1, G2 and G4 decide how many others can. G5 decides how many may be on it at once.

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
| **1. The talk** | What they use, with the list in part 1 in hand: menus, after hours, who answers, the app, fax, queues, home workers, elevator, alarm, gate, card reader. What they will lose is said now | Photon, customer | The gaps they have are written down and they said yes to each. A gap that stops them ends it here, politely |
| **2. Permission** | The letters of part 8 are signed. The last bill is copied: it has the exact name and address the number transfer needs | Customer | Photon may ask the old provider, and may move these numbers |
| **3. The list** | The old provider sends what it can; the customer's administrator downloads the lines, short codes and recordings. Somebody **walks through the building** and writes down every phone, line and box on a wall, what hangs on it and where it stands. Everything goes in the spreadsheet (part 9) | Photon, customer, old provider | Every number on the bill and every device in the building is on the list, each with a decision: moves, stays, or is given up |
| **4. 911** | Each site's address is checked by Photon staff. Hickory gives a **temporary number** for each site and registers it for 911 at that address (part 4) | Photon, Hickory | `confirm-911` is recorded for every site's number. **Nothing after this starts without it** |
| **5. Build** | The spreadsheet is checked and read into the draft. A person goes through the draft page by page, then publishes. The numbers that are still at the old provider wait | Photon | Published, the check passed, and the customer heard their menu by calling the temporary number |
| **6. Tell people** | A one-page note to everyone: the date, their new phone, a new voicemail PIN, how to forward, transfer and park, and **"save the voicemail you need and record your greeting again"** | Photon writes, customer sends | Sent a week before |
| **7. The phones** | New phones go on the desks **beside the old ones** and are added in PhotonVox. Each one is tried: an inside call, an outside call, a call to its extension, voicemail. The old phones stay plugged in and still take the customer's calls | Installer | Every phone on the list is registered, tried and ticked off, and stands where the list says |
| **8. The change** | On one morning the old provider's numbers are **forwarded** to the temporary numbers. From then on people use the new phones. The old ones stay plugged in for the day | Customer or old provider sets it, Photon calls every number from a cell phone | Every number was called from outside and reached the right place, open and closed |
| **9. A few days like this** | Everything runs on PhotonVox and one switch leads back | Everyone | Three working days without a problem that would make somebody go back |
| **10. The old phones go** | Unplugged, collected, counted against the list. A forgotten one is a phone whose 911 stops working at the next step | Installer | Every old phone is in the box. The elevator, alarm and door lines have their own answer |
| **11. The numbers move** | On the agreed day, before the agreed hour: Photon assigns the numbers to the customer, reads the same spreadsheet again (what waited goes in), looks and publishes. Then the carriers move the numbers | Photon, Hickory, old provider | Every number was called from a cell phone **of another company** and rang here without the forwarding |
| **12. What people see** | Outside calls show the customer's own number again (the publish of step 11 does it, so do both within the hour). 911 stays on the temporary number (part 4) | Photon | A call to a cell phone shows the main number |
| **13. The end** | The old service is canceled, **in writing, by the customer, after step 11 and not before**: canceling first can lose the numbers. The last bill is checked. The files with people's names are deleted | Customer, Photon | Two weeks after, one call to ask how it is |

**What the customer notices, when all goes well:** two phones on the desk for some days, another voice in the menu (until G2), a new voicemail PIN, an empty
voicemail box, outside calls that show a number they don't know between steps 8 and 12, and perhaps a short gap on the day the numbers move (part 11 measures it).

**About that unknown number.** PhotonVox shows only numbers Photon holds (ARCHITECTURE §8 and §10), so until step 12 calls out show the temporary number.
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

| Moment | The phone people use | A 911 call from it | Why it is right |
|---|---|---|---|
| Before | the old one | as always, by the old provider | nothing changed |
| New phones on the desks (step 7) | the old one; the new one works too | from either: by its own provider | PhotonVox adds no phone at a site whose address isn't checked, and publishes no 911 number the carrier hasn't confirmed |
| Forwarded (steps 8, 9) | the new one | by Photon, showing the site's 911 number | forwarding is about calls coming **in**. The dispatcher calls back the 911 number, which rings here directly and never passes the old provider |
| Old phones gone (step 10) | the new one | the same | nobody can pick up a phone whose provider is about to stop |
| The numbers move (step 11) | the new one | the same | the 911 number isn't one of them |
| After | the new one | the same | it stays as it is |

The customer's own numbers get a 911 record too, each at its site's address: the publish of step 11 asks Hickory for it by itself (ARCHITECTURE §11a; by hand while
`HTC_E911_EMAIL` is empty), on the day the old provider gives its record up and not before. No 911 call shows them. Photon staff see in Platform, 911 when Hickory has confirmed each one.

**The dangerous phone is the old one after step 11.** When a number moves, the old provider marks its 911 record as given up, and the new one takes it over with a
record of its own: "the unlock (U) function code transaction record be sent by the donor SP and the migrate (M) function code transaction record be sent by the
recipient SP" [10]. If the second never comes, the record goes away [10]. So an old phone that is still plugged in may dial 911 and show nothing, or not dial at all. That
is why step 10 comes before step 11 and counts phones instead of asking whether they are gone.

**So the order can't be turned around.** Not "first the numbers, then the phones as we find time".

### Before the first phone, for each site

1. The street address, with suite, floor or room, comes from the **customer**, who is asked to walk there. The old provider's record is compared with it. A
   difference is cleared up, not averaged.
2. Photon staff check it and record it. The spreadsheet can't do this: it only proposes an address, and one that differs from PhotonVox's is an error on its line.
3. The temporary number is registered at that address with the carrier, and the carrier's answer is recorded (`manage confirm-911`).
4. It rings somebody who can answer for the building, all day and at night. A dispatcher calls it back.
5. Who is told when somebody dials 911 is set, with two people at least, **and alert email is switched on**: with `MONITOR_ALERTS=off`, today's default, nobody is emailed
   (ARCHITECTURE §11).
6. The customer is told, in plain words, when 911 may not work on an internet phone (no power, no internet, a phone taken home), and says that they understood,
   **before the service starts**. The rule is 47 CFR 9.11(b)(5) [11]. **The words: `[attorney]`.**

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
with a handset, credit card machines, and the provider's app on somebody's cell phone or laptop. Each is on the list with its own answer **before step 7**. An elevator
or alarm line never moves in a batch: Photon staff plan it alone, with the company that services it. If in doubt it stays with the old provider, paid and working,
until somebody signed off its replacement.

### Rules this touches

Direct dialing without a 9, telling somebody on site, and an address a responder can find are the operator's and installer's duty under 47 CFR 9.16 [12]. PhotonVox
does the first, and the second once alert email is switched on. For the third, "dispatchable location" in a building with floors: `[attorney]` (G13). **Who is responsible for 911 while a number is
forwarded, and on the day it moves: `[attorney]`.**

---

## 5. Calls during the change, the numbers, and the way back

### Forwarding (step 8)

Metaswitch has what is needed: a line can forward everything, and can forward when its phone is unplugged ("Unavailable Call Forwarding" [13]). **An attendant
is the easiest:** "When Easy Attendant is turned off, you can either forward callers to another telephone number or play a message" [1]. So the main number is
moved by turning the attendant off with the temporary number set, and back by turning it on again.

Set and try **before** the day, on one number: how many calls at once does a forwarded number take? Does the caller's own number come through, or the customer's? Who
pays for the forwarded minutes? A group whose first line forwards may still ring the others: forward the group's own number, not its members.

### Better, if the old provider agrees: point the numbers at us

On Metaswitch the provider can send a number to a trunk instead of a phone (the guides show "Trunking Destinations" with lines assigned to them [1]). A trunk from
its switch to PhotonVox would let **each number be switched over in a moment and back in a moment**, with the caller's number intact and no forwarded
minutes. The transfer between carriers then follows as paperwork, whenever it suits. For a few customers forwarding is enough. **For fifty or more this is the
way**, and it is the most important technical question to the provider. On our side it is one more upstream, which the platform already knows how to add; its limits,
its security and the fraud rules need a small plan of their own. 911 never goes over it.

### The transfer (step 11)

A transfer of several lines is not a "simple" one. The old carrier must do its part "within four business days unless a longer period is requested" (47 CFR
52.35(d), [14]). What the whole takes is longer: Telnyx tells its customers 15 business days or more [15], Bandwidth three to four weeks [16]. Hickory's own time isn't
known (ARCHITECTURE, question 5).

Most delays are a name or an address that differs from the old provider's record [15], [16]. So ask for the customer's record first and copy it letter by letter.
A toll-free number moves by another process and is asked about separately. Ask for all of a site's numbers on one day, a Tuesday to Thursday, in the morning, with
both carriers' people on the phone.

### The way back

| Until | What goes back | How fast | What is needed |
|---|---|---|---|
| step 8 | nothing has changed | at once | nothing |
| steps 8 to 10 | the forwarding off; people use the old phones | as long as switching it off takes: try it once on purpose | the old phones still on the desks, the old service still paid |
| step 10 to 11 | the same, and the old phones out of their box | that, and plugging them in again | the box is on site until step 11 |
| after step 11 | the numbers, by another transfer | **a transfer's time again: days or weeks** | both carriers; the old service not yet canceled |

**After step 11 there is no quick way back.** That is why steps 8 to 10 exist and why nobody skips them to save a week. What helps after it: Hickory can send a number
somewhere else if the engine is down (ask: `911-SECOND-WAY-OUT.md`, question 5), and G1.

**Who decides, and when:** the person at Photon who leads the move, by two o'clock on the day of step 8 and step 11 (a proposal, like the numbers in this paragraph and the days in part 3;
the first five will say if they are right). Any of these means back: a number that reaches
nobody; more than one phone in ten not registered; anybody not sure about 911; a customer who asks.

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
provide SW bug fixes" [17], [18]. The fifth year ends in **March 2027**. A desk phone faces the internet; one whose maker no longer mends it isn't something to build on. (The T48S:
the page found gives June 30, 2022, for one version of it; ask Yealink.) Newer models (T5x, T4xU) may be worth keeping once `feature/yealink` is proven.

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
| **What must exist first** | nothing more | G1, G2, G4, G5, G14; the daily spend limit (ARCHITECTURE §15b, not built: one stolen password is a bill); the recorded times of the first five | also: a second engine that has carried real customers, a tested move between engines (ARCHITECTURE §17.9), people on call at night, a help line that can take a day's calls, billing |
| **Notices to customers** | each one signs | each one signs | perhaps a whole customer base changes provider: part 8 |
| **Stop when** | anything about 911 is unclear | two moves in a row went back | the same, or the queue of problems grows for a week |

**After the first five, stop and look**: the times (part 11), what the list got wrong, which gaps came up. Then decide about fifty. One engine's real limit in calls and phones isn't measured
(ARCHITECTURE §5 keeps the figures, nobody has filled them in); do it before a wave, on staging, with SIPp.

**Never on one day:** more customers than people who can stand in an office that has a problem.

---

## 8. Permission, letters and notices

**This is a list of what is due, not legal advice, and none of the wording exists yet. Each `[attorney]` is a question for one, before the first customer signs.**

| What | Why | From | Status |
|---|---|---|---|
| **The customer's permission for their data**: their old provider may give Photon the list, the call records and the 911 record | A carrier "shall disclose customer proprietary network information, upon affirmative written request by the customer, to any person designated by the customer" (47 U.S.C. 222(c)(2), [20]). So it is a **written** request, that names Photon and says what | the customer | wording `[attorney]` |
| **The letter of authorization**: Photon (or Hickory for it) may move these numbers | A change of carrier needs the customer's verified order (47 CFR 64.1120(a), (c)); the form of a letter is in 64.1130 [21]: its own document, signed and dated, nothing else in it that persuades. It names every number, and the exact name and address on the old bill | the person who may sign for the business | Hickory's form if it has one; wording `[attorney]` |
| **A company can't be kept from moving its number** | 47 CFR 52.34 and 52.35 [14], [22]: both providers must make a valid request possible | | for information |
| **The 911 notice, accepted** | 47 CFR 9.11(b)(5) [11] | every customer, before the service starts | wording `[attorney]` |
| **Photon's own standing**: registrations, filings, fees, who is the provider on paper, Photon or Hickory | ARCHITECTURE §19 and question 10, still open. **More customers make it more urgent** | Photon | `[attorney]` |
| **The people whose names are in the files** | names, emails, extensions, where somebody sits | | part 9, "What becomes of the files" |

**When a whole customer base changes provider.** 47 CFR 64.1120(e) [21] lets a carrier take over "part or all of another telecommunications carrier's subscriber base without obtaining each
subscriber's authorization and verification", if, no later than **30 days before** the transfer:

- it files a letter with the FCC (CC Docket No. 00-257) that names the parties, the services and the date, certifies compliance and has a copy of the customers' notice with it; and
- it gives **every customer a written notice** with: the date; the rates, terms and conditions and how changes to them will be told; that the new carrier pays any charge for the
  change; the right to choose another carrier; that everyone who got the notice and hasn't chosen another will be moved, frozen lines too; who handles complaints from before; and a
  toll-free number for questions.

A change of these facts afterward is filed "no more than 10 days after the transfer date".

Questions for the attorney, in this order: **1.** Does this rule apply at all, when the service is internet telephony and Photon may not be a "telecommunications carrier"? **2.** Which
kind of deal is it: a sale of the customers, or each customer choosing Photon? Below a handful, signing each one is simpler and safer whatever the answer. **3.** Does the state want its own notice?
Pennsylvania has rules for a local provider that stops (52 Pa. Code §§ 63.301 to 63.310) and for moving customers between providers (from § 63.191 on) [23]. **4.** The customers' contracts
with the old provider: may they be handed over, and do early-end fees apply?

**Never:** a customer moved who didn't ask, or wasn't told in time, because "the list was ready".

---

## 9. The spreadsheet

**Built, tested, off** (`MOVE_OVER_IMPORT=false`). It reads eight small tables, says everything that is wrong with its file and line, and puts the rest into the draft. **It never
publishes, never touches a phone, a carrier or GDMS.** Switched on, the Overview of a phone system has "Read from a spreadsheet".

| File | One line for each | Its columns |
|---|---|---|
| Sites | building | site (the name in PhotonID), street, unit, city, state, zip, **911 number**, outside calls show, hours, outside line digit |
| People | person or phone with an extension | name, extension, email, direct number, site (these five are the people table's own), voicemail |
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
  what waited goes in: the numbers, people's direct numbers, and what a site's outside calls show, if that is still its 911 number. The 911 number itself never changes here.
- **One mistake is said once**, where it was made.
- **A number Photon doesn't hold for this customer never gets in.** It waits, in a list. As a site's 911 number it is an error.
- **A 911 address** that differs from the one PhotonVox has is an error. A new one goes to Photon staff, like one typed on the Sites page.
- **Phones** are checked and listed for the person who adds them. A phone at another site than its person is an error, because of 911.
- The people go through the people table's own importer (`app/document/importer.py`): the same rules, once.
- For people who may build in the whole organization. Not on a phone system that was taken over in place.

**Hostile files.** At most 12 files, a million characters together, 2,000 lines and 40 columns each, 500 characters in a cell; a file is text and nothing in it is run. A formula
(`=`, `@`, `+` and `-` before anything but a number) is refused, and so is a character nobody can see. A site is found by its name among this customer's own; ids aren't read. Another
customer's number reads exactly like one nobody has. The document's own rules (`app/document/model.py`) have the last word, and publishing checks everything again.

**What becomes of the files.** They are read and forgotten: nothing is stored but the draft, and the audit log has counts, no names. The copies people send by email or keep in a folder are
the leak. Keep them in one place, and delete them at step 13.

**An export from the old provider** is a class in `app/moveover/sources.py` that fills the same tables and names the line of its own file; the checks, the page and the tests stay. **Write
it when a real file is on the table**, not from a description: the only columns any public guide names are name, number and department.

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
| Easy Attendant: one menu, or open and closed; keys to a person, a mailbox, a message | menu, with other places when closed | same, but for the message key: G8 |
| Premium Attendant: ten periods, menus that lead to menus, `*` and `#`, error settings | menus lead to menus; two periods | G8 |
| Dial by extension, by name, voicemail by extension | none | G8 |
| Recorded announcements | text, spoken | G2 |
| Special days | US federal holidays | G9 |
| The attendant switched off: forward or a message | change what the number rings, and publish | works; outside: G1 |
| An extension for a group or menu | none | G10 |
| **Voicemail and fax** | | |
| Box, PIN, message light, message by email | the same | same; new PIN, empty box: G16 |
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
| Yealink, Polycom, Cisco, Mitel, Grandstream and others | Grandstream | G3 |
| Keys: line, busy lamp, speed dial, park, pickup | none are set | G4 |
| Park with fixed places, by department | `*5900` parks and says the place; `*5901` and on picks up | works by dialing; keys: G4 |
| Music on hold, own file, by department | the standard music | G17 |
| Hot line, warm line | a door station that rings a person | ask what it is for |
| Door, gate, elevator, alarm lines | door stations; an adapter, by Photon staff | part 4 |
| **911** | | |
| Address for each person | address for each site | G13 |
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
| Limit on calls at once | the trunk's | ask for the busiest hour from the call logs |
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

### For Connor

1. **G1, G2 and G4 before the first customer from another provider?** Recommended: yes, in that order. Without them only the simplest offices can come.
2. **New phones for everyone?** Recommended: yes (part 6). Who pays, and is it part of the offer?
3. **One extra number for each site, for 911, for good?** Recommended: yes (part 4). Hickory's price for it isn't known.
4. **How many moved customers may be on the one engine and the one trunk before G5?** Recommended: five, and Hickory Church is told nothing changes for it.
5. **Is a deal with a provider "each customer signs" or "the base is sold"?** It decides part 8. Recommended: the attorney before the first talk about price.
6. May outside calls show the customer's own number while it is still at the old provider? Recommended: no, keep the rule; make the days short.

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
21. 47 CFR 64.1120 and 64.1130: <https://www.ecfr.gov/current/title-47/section-64.1120>, <https://www.ecfr.gov/current/title-47/section-64.1130> (64.1120 last changed 2018-08-16)
22. 47 CFR 52.34: <https://www.ecfr.gov/current/title-47/section-52.34>
23. 52 Pa. Code chapter 63, subchapters M and N: <https://www.law.cornell.edu/regulations/pennsylvania/title-52/part-I/subpart-C/chapter-63>
