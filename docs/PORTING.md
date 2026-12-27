# Moving numbers in from another provider (porting)

Written 2026-12-27; Connor asked for it on that day. **The server side is built on branch `feature/porting`, and off: `NUMBER_TRANSFERS=true` switches it on.** Tested against the fake Telnyx only
(`tests/fake_telnyx.py`); no real number has been asked for, and nothing is deployed. "Transfer" is the word people see; "port" is the word in the code.
Telnyx's calls and field names are from its published API description (github.com/team-telnyx/openapi, `openapi/spec3.json`, read on 2026-12-27); where a guide says otherwise, the API description counts.
Tried on 2026-12-27 in Telnyx's sandbox (`https://api-sandbox.telnyx.com/v2`: the same calls with the normal key, nothing bought or billed) with made-up numbers: check, create, look up by reference, change, papers, days, letter, comments, delete, cancel.
**Sending could not be tried:** the sandbox refuses every order with "the requirements of the porting order are not met", names none that is missing, and has no way to bring about a refusal, a confirmed day or an arrival. It has no customer
records either (404). Those answers are from the description alone.

| What the sandbox answered | What the code does about it |
|---|---|
| **A change replaces a whole group.** `end_user` with only a new name in it emptied the account number, the PIN and the address, and `documents` with only a new letter lost the bill, though the description says that what is left out stays | only whole groups are ever sent |
| **The same order asked for twice is two orders**, also with the same reference and the same numbers | never asked for twice (rule 1) |
| An order names its numbers **without the plus** (17245550142); everything else has it | read either way |
| An order that was deleted, asked for by its id, is answered with **somebody's made-up order** and status 200 | orders are read by our reference, one that the list leaves out also by its id, and one with another reference is dropped |
| `required_document` is the word `"null"` where the description says null | read as none |

## Where it is
| | |
|---|---|
| `api/app/carrier/port_rules.py` | the rules without a database: which numbers, the states, the days and deadlines, what is missing |
| `api/app/carrier/telnyx_ports.py` | Telnyx's calls |
| `api/app/carrier/ports.py` | what staff do, and what the worker does |
| `api/app/carrier/port_views.py` | what staff and customers read |
| `api/app/routes/transfers.py` | the routes |
| `api/app/compiler/compile.py` `porting_problems` | a number that is still elsewhere is never shown |
| `api/app/carrier/sweep.py` `_transfers`, `api/app/monitor/outbox.py` `_transfers` | the worker's reading; the alerts |
All but the routes and the last two are critical modules (100% branch coverage).

## What it does
Photon staff move a customer's US local numbers from the old provider to Photon's Telnyx account, and see at every moment what is missing, what was refused and why, and on which day the numbers move.

| Not in this version | Why |
|---|---|
| Toll-free numbers | another process at the carriers. Refused with that sentence |
| Numbers Photon already holds through Hickory Telephone | they are in use here; changing their carrier needs a plan of its own. Refused |
| Customers starting a transfer themselves | later. They see the state and the day on their Numbers page |
| Starting the move by hand on the day (Telnyx's "on-demand", FastPort only) | the numbers move by themselves at the confirmed time; that is Telnyx's default for every order |
| Telnyx's webhooks | the worker reads the orders, as it does for number orders. No open address, no signature to get wrong |

## The one rule that keeps calls working
**A number must ring something here before the day it moves.** Calls arrive from the first minute, and a number that isn't in the published phone system rings nobody.
So a number gets a `held_number` row when the transfer is started: carrier `telnyx`, the customer's organization, and the new state **`porting`**.

| | `porting` | `active` |
|---|---|---|
| In the phone system as an incoming number, published | yes | yes |
| Caller ID of a site or a user | **no**: a carrier only signs numbers it holds | yes |
| A site's 911 number, or the second way out | **no**: the 911 address can only be registered once the number is here | yes, once registered |

`app/carrier/gate.py` takes `active` numbers only for the second and third row on Telnyx's routes, and on the instance's own routes no Telnyx number is ever shown. On top of both, the compiler refuses a `porting` number wherever one
is shown, with its own sentence (code `number_porting`): "(724) 555-0100 is still with the old provider. It can be used for calls out and for 911 once it has moved." The draft shows it before anybody publishes; every way to publish asks
the same question (a restore, `manage publish`, the worker). A running version that is only rebuilt (the drift check, a put-back) isn't asked.

**Every other place that reads the number stock:** the people table and the spreadsheet give such a number to somebody as a direct number that is *not* shown, and say so; the spreadsheet refuses it as a site's 911 number; Number stock doesn't
move it to another organization, give it back, order it or register it for 911 (`number_porting`); `manage confirm-911`, `carrier-number-adopt` and the takeover refuse it as any number held through Telnyx or held already; the staff's
daily summary and the customer's 911 page leave it out of the unconfirmed 911 numbers.
**Being on the account's list is not being here,** there neither: Telnyx's description has the states `port-pending`, `port-failed` and `ported-out` for numbers that another provider has. "Check again" on a number that a canceled transfer left behind,
"Use it without paying" and `manage carrier-number-adopt` don't take such a number.

Until then the customer's sites call out, and call 911, with a number bought from Telnyx, registered at the site's address (docs/TELNYX.md). **Nothing switches a site's 911 number by itself after the move**: staff register the moved number, then
change it in the phone system and publish.

## Steps, as staff see them (Platform, Transfers)
1. **Numbers.** Choose the customer, paste the numbers. Telnyx says for each whether it can be moved (`POST /portability_checks`). One that can't is named with Telnyx's reason, and nothing is started.
2. **The old provider's record.** Name on the account, who may sign, main billing number, account number, PIN if they use one, service address, and whether all of the account's numbers move or only these. "Get the record" asks the old
   provider through Telnyx where that is possible (`/porting/customer_service_records`), only after "The customer agreed that Photon may ask for it" is ticked. Most refusals are a name or an address that differs from this record. Telnyx first
   says whether that provider can be asked and what it wants to know; only that is sent. When the record names more numbers on the account than the transfer has, "all of them move" isn't taken as it is: they could be cut off.
3. **Papers.** Download the letter of authorization, already filled in (`loa_template`); the customer signs it; upload it with its date, and the latest bill. When Telnyx made several orders, each has a letter of its own: the customer signs all of
   them, and they are uploaded as one file, which goes to each order.
4. **The day.** Only the days Telnyx offers (`allowed_foc_windows`).
5. **Send it.** The page lists what is still missing. Only a platform administrator can send or cancel.
6. **Then:** waiting, needs attention (with the field to correct), day confirmed, moving, moved. **After a correction somebody sends it again** ("Send it"): the description calls that resubmission and doesn't say whether the correction alone is
   enough. If Telnyx went on by itself, there is nothing to send and the page says so. To be seen with the first real refusal.

**The checklist** stays on the page until the end, each line checked by PhotonVox and not by hand:
every number is in the published phone system and rings something; the engine has the Telnyx gateway; each site has a registered 911 number that isn't one of these; the letter is not older than 60 days on the day it is sent (47 CFR 64.1130(j));
and, always shown: "The customer must not cancel the old service before the numbers have moved: they would be lost."

## What Telnyx and the rules ask (read 2026-12-27; each in the page's words where staff need it)
| | |
|---|---|
| Cost | $0 for US numbers. After the move $1 a month for a number and $1.50 for its 911. Telnyx's price list also has fees of $25 to $50 for a canceled, changed or refused order and doesn't say whether they apply here: **ask Telnyx** |
| How long | a simple one about 7 business days, any other 15 or more. Monday to Friday only. A day is a wish until the old provider has confirmed it |
| The letter | every number, the name, the service address, signed by the person the old provider knows. Telnyx takes it up to 90 days old; the order must go out within 60 days of it (47 CFR 64.1130(j)): on the 60th day we don't take it any more. An electronic signature is fine |
| The bill | from the old provider, not older than 30 days, with the numbers on it (else a second page that shows them) |
| The address | Telnyx's texts say "service address" in one place and "billing address" in another. What counts is the old provider's record: the page says "exactly as in the old provider's record" |
| Only some of the account's numbers | when the main billing number moves, one that stays must become the new one: asked for, and refused when it is one of the moving ones. When it doesn't move, it is itself what Telnyx is told: its description wants a number whenever something stays |
| Change the day | at least 72 hours before. While an order waits for us, a new day goes to that one alone: another that has its day confirmed keeps it |
| Cancel | not in the last 48 hours: then only by phone with Telnyx. The page says so and refuses |
| Not answered | a refusal nobody corrects within 14 days ends the transfer; a draft is deleted after 30 days. The page shows both days |
| 911 with the move | the order can carry an emergency address, but Telnyx doesn't say that this registers 911. **Never relied on**: registered as any other number once it is here |

## States
| PhotonVox (`port_request.state`) | Telnyx (`status.value` of its orders) |
|---|---|
| `draft` | `draft` |
| `waiting` | `in-process`, `submitted` |
| `attention` | `exception` in any order |
| `confirmed` | `foc-date-confirmed` in all that are still open |
| `moving` | `activation-in-progress` in any |
| `done` | `ported` in all that were not canceled, **and every number found on Photon's account** (rule 5); until then `moving` |
| `canceling` | `cancel-pending` |
| `canceled` | `cancelled` in all, or a draft that Telnyx no longer has |

A request can become **several orders** at Telnyx (`POST /porting_orders` answers a list: by old provider and area). The request's state is the worst of theirs, in this order: attention, moving, canceling, waiting, confirmed, draft, done, canceled.
When a canceled order and a live one both name a number (Telnyx's porting team ended one and made another), it is in the live one.
A status nobody knows, a code nobody knows on an order that is under way, and an order that Telnyx no longer shows (neither in the list nor by its id; also a draft that was sent without an answer) are shown as they came, as `attention`, never dropped. An order that Telnyx splits later is found by the same
reference and becomes one more order of the transfer.

## Data (migration 0035, expand only)
- `held_number.state` also allows `porting`. The version before knows only `active` as usable, so after a way back these numbers stay unusable for 911 and caller ID, and the document that names them stays valid (tried: DEPLOY.md).
- `port_request`: id, tenant_id, state, the holder's details (**account number and PIN sealed**, also those that were corrected here, so that Telnyx's words about them stay hidden; never returned: the page gets "ends in 1234", only of a number of eight characters or more, and "set"), full or partial, the wished day, the old
  provider's record (its account number sealed too), the comments, who and when, `checked_at`, `error`, `untold` (something saved here isn't at Telnyx), `busy_until`.
- `port_order`: Telnyx's order id, request, status, details (codes, their sentence, the fields to correct), the wished and the confirmed time, support key, Telnyx's ids of its papers.
- `port_number`: number (unique among those whose transfer is open), request, order, state.
- `port_document`: request, kind (`letter`, `bill`), sha256, size, name, its date, when, who. **The signed letter is kept, sealed** (two years at least: 47 CFR 64.1120(a)(1)(ii)), also an earlier one when it is signed again; the bill isn't kept
  here, only Telnyx gets it. Nothing deletes a letter yet.
- No privilege for the API's role on any of them: every route opens a system session. The customer's route returns numbers, state and day, nothing else.
- The PIN and the account numbers are deleted when the request is done or canceled. Name and address stay with the letter.

## Rules (critical modules, 100% branch coverage)
1. **Never twice.** The request is committed before Telnyx is asked, `customer_reference` is `photonvox:<request id>`. A POST whose answer was lost is looked up by that reference (`GET /porting_orders`, `filter[customer_reference]`), never sent
   again. Before anything is sent or canceled the orders are read; only one that Telnyx itself shows as `draft` or `exception` is sent. One person at a time (`busy_until`, five minutes at most): the second waits a few seconds, then is told so, and the worker comes back later.
   One that is over is never read or sent again, whatever Telnyx says of its orders later.
2. A document must be linked to its order within 30 minutes or Telnyx deletes it, so uploading and linking are one request of ours. PDF, JPEG or PNG by their first bytes, 5 MB at most (the proxy lets 6 MB through on this path alone).
3. Sending needs the platform administrator, `confirm=<number of numbers>`, a complete checklist of papers and details, a day that Telnyx still offers, everything saved here also at Telnyx, and an active customer (never a demo organization, never
   a simulated engine).
4. The checklist's phone system lines don't stop the sending (the day is weeks off) but they are an alert to staff from three days before the day until they are right.
5. When Telnyx says `ported`, the number is read on the account (`find_number`): it must be **in service** there (`status` is `active`: by the description a number still on its way can be listed as `port-pending`), and is put on our connection if it isn't. Only when it is
   read back like that the row becomes `active` with its id. Audited `number.ported_in`. A number of the order that isn't on the account keeps `porting`, and staff are told.
6. Canceled: a number that no phone system names loses its row; one that is named becomes `failed` with "The transfer was canceled. Take the number out of the phone system, then remove it here." A new transfer for the same organization may take that
   row over: the number needn't leave the phone system for it.
7. No name, address, account number, PIN or file in a log line or an audit row. Telnyx's sentences go through `quotable`, and the account number and the PIN are taken out of whatever Telnyx says, before that. A paper's file name is cut out of the
   web server's log, the proxy doesn't log a paper's request at all (`log_skip` in `deploy/caddy/vox.caddy`: its log has whole addresses), a refused request isn't said back (`app/main.py`), and a database error's text has no values (`app/db.py`).
8. The worker reads open orders every 15 minutes, and every 2 minutes from an hour before the confirmed time until the numbers are here (a day at most), and while a record or a lost answer is awaited. After the number sweep and the balance, under the
   same time limits and key probe. When Telnyx doesn't answer about a transfer, the transfers wait five minutes; the numbers and their 911 are read all the same, and that one has its next turn after the others. Comments that can't be read hold up
   nothing: not the worker, not a sending, not a canceling. **It goes on when `NUMBER_TRANSFERS` is switched off:** what is under way moves either way.
9. A transfer that Telnyx never answered about can be canceled here once Telnyx says that it has none. Should the lost draft appear there later, it is nobody's: it costs nothing, moves nothing, and Telnyx deletes it after 30 days.

## Alerts (Photon's own staff address, as the other carrier alerts)
- `port_attention`: Telnyx or the old provider refused something. Customer, numbers' count, the reason. Closes when it is corrected. Also when Telnyx ended a transfer, or a part of it, and nobody here canceled it: until three days after the
  transfer is over.
- `port_not_ready`: three days or less before the confirmed day, a number isn't in the published phone system, or the engine has no Telnyx gateway. "Calls to it would reach nobody." Also when a number moved and still rings nobody (three days).
- `port_late`: two hours after the confirmed time the numbers aren't here.
Should Telnyx say that a day is confirmed and not name it, the alerts reckon with the one that was asked for; nobody is shown it as confirmed. A fault in this never keeps back the alerts about 911.
"Back to normal" is said only when something was put right: not when the day is gone because somebody refused the move, and not when the transfer was canceled.
The day's confirmation and the end are on the page; mails to customers are not part of this (new mails to customers need Connor's yes).

## API
The shapes below are also in `contract/transfers/samples.json`, which the API's and the web app's tests both read.
**How the web app learns that it is on:** `GET /me` says `"features": ["number_transfers"]` for Photon staff (beside `is_staff`), and in each of a customer's `tenants[].features`. Left out while it is off.

Staff (`platform_admin`; `submit` and `cancel`: `administrator`), 404 while the switch is off:
```
GET    /platform/transfers                        the list, open ones first
POST   /platform/transfers/check                  {numbers}  ->  [{number, portable, reason}]
POST   /platform/transfers                        {tenant_id, numbers, note}  ->  201 the transfer
GET    /platform/transfers/{id}                   the transfer, its orders, checklist and comments. Asks Telnyx nothing
PATCH  /platform/transfers/{id}                   {holder?, scope?, day?, note?, from_record?, based_on?}; to Telnyx in the same request
POST   /platform/transfers/{id}/record            {customer_agreed: true}  ->  202; the answer is in the transfer
GET    /platform/transfers/{id}/letter            the letter to sign (PDF from Telnyx); ?order=<orders[].id> when there are several
PUT    /platform/transfers/{id}/papers/{kind}     the file as the body; ?name=&signed_on=
GET    /platform/transfers/{id}/papers/letter     the signed letter back (audited)
GET    /platform/transfers/{id}/days              the days Telnyx offers  ->  [{day, from, to}]
POST   /platform/transfers/{id}/submit            ?confirm=<how many numbers>
POST   /platform/transfers/{id}/cancel            ?confirm=<how many numbers>
POST   /platform/transfers/{id}/comments          {text}: to Telnyx's porting team
POST   /platform/transfers/{id}/refresh
GET    /tenants/{tenant_id}/transfers             customers: [{numbers, state, day}]
```
Every change answers with the transfer as it is afterward. `numbers` may be typed as people write them; at most 50 in one transfer (Telnyx names only the first 50 of an order).
- **PATCH:** what is left out stays, also a part of the address; while something waits for us, any save, also an empty one, tells Telnyx again what it didn't take (the day of one under way is only asked for when it is chosen); in `holder`, `account_number: ""` and `pin: ""` take them out; `scope` is sent whole; `day` is the `from` of one of the offered days, or null. `from_record: true` takes name, signer, billing number, account number and
  address from the old provider's record (the page can't copy the account number: it never gets it). Saved here even when Telnyx doesn't take it: then the answer is 200 and `error` says so.
  `based_on` is the `version` of the transfer as the page read it: when somebody saved something since, nothing is saved (409 `changed_meanwhile`). Left out, the last one to save wins, field by field.
- **papers:** `kind` is `letter` or `bill`. `signed_on` is the date on the paper: a must for the letter, for the bill the date of the bill, if known.
- **letter with several orders:** each order has a letter of its own, with its own numbers. Without `order` the answer is 409 `several_letters`. The customer signs all of them; they are uploaded as one file.
- **submit** also sends again after a correction: only the orders Telnyx refused, never one that is under way.

### The transfer, as staff's page gets it
```json
{
  "id": "uuid", "version": "3f0c9a1be77d2458", "tenant_id": "uuid", "organization": "Example Bakery", "state": "attention", "note": "",
  "created_at": "iso", "created_by": "Pat Example", "submitted_at": "iso or null", "checked_at": "iso or null", "error": "", "ends_on": "2027-01-10 or null",
  "numbers": [{"number": "+17245550142", "state": "attention", "order_id": "uuid or null"}],
  "holder": {"name": "Example Bakery LLC", "signer": "Pat Example", "billing_number": "+17245550142", "account_number": {"set": true, "ends_in": "1234"}, "pin": {"set": false},
             "address": {"street": "1 Example St", "unit": "", "city": "Washington", "state": "PA", "zip": "15301"}},
  "scope": {"type": "full | partial | null", "rest": "keep | disconnect | null", "new_billing_number": "+17245550150"},
  "record": {"state": "none | asked | got | failed", "asked_at": null, "detail": "", "provider": "", "numbers": [], "holder": null},
  "papers": {"letter": {"name": "letter.pdf", "size": 48211, "signed_on": "2026-12-20", "uploaded_at": "iso", "too_old_on": "2027-02-18"}, "bill": null},
  "day": {"wished": "iso or null", "confirmed": "iso or null", "change_until": "iso or null", "cancel_until": "iso or null"},
  "orders": [{"id": "uuid", "state": "attention", "telnyx_status": "exception", "support_key": "sr_1", "count": 1, "confirmed": "iso or null",
              "problems": [{"code": "ENTITY_NAME_MISMATCH", "text": "Telnyx's sentence", "fix": "holder.name", "paper": null, "ends_on": "2027-01-10"}]}],
  "missing": [{"what": "papers.bill", "text": "Upload the latest bill from the old provider."}],
  "checklist": [{"key": "rings", "ok": false, "text": "(724) 555-0142 isn't in the published phone system: calls to it would reach nobody.", "link": "numbers"}],
  "comments": [{"at": "iso", "from": "photon | telnyx", "text": "..."}],
  "can": {"edit": true, "edit_day": true, "submit": false, "cancel": true, "why_not_submit": "Upload the latest bill first.", "why_not_cancel": ""}
}
```
- `ends_on`: the day Telnyx ends it by itself: a draft after 30 days, a refusal nobody corrected after 14. Null when nothing ends it.
- `day.confirmed` is null until **every** open order has its day; it is then the first of them, and each order has its own in `orders[].confirmed`. `cancel_until` and `change_until` count from the first confirmed one, also while others are open.
- `record.holder` has the shape of `holder` without `pin`; `record.numbers` are the other numbers on that account, `record.provider` the old provider's name.
- `checklist[].key` is `rings`, `gateway`, `911` or `letter`; `link` is `numbers`, `911` (the organization's pages), `upstreams` (Platform), `papers` (this page) or null. The sentence about the old service isn't in it: the page always shows it.
- `ends_in` is empty for an account number shorter than eight characters.
- `version` is another word after each change that staff save (details, scope, day, note), and the same after a look at Telnyx.
- `checklist`'s letter is judged against today while something waits for us; once everything is sent, by its age on the day of the last sending.

The list has `id, tenant_id, organization, state, count, first_number, canceled, day, wished, created_at, checked_at, code, text`: `canceled` says how many of its numbers stay with the old provider (a transfer can be `done` with some of them), `day` is the first day
that is confirmed for a part of it, or null (`day.confirmed` of the transfer itself waits for every part; so a day beside a state before `confirmed` is only a part's), `code` and `text` are the first problem of one that needs attention, else null.
A customer gets one entry for each group of numbers that moves together, open ones and those that ended in the last 30 days; `day` only once it is confirmed.
`fix` is one of our own field names (`holder.name`, `holder.signer`, `holder.billing_number`, `holder.account_number`, `holder.pin`, `holder.address`, `scope`, `day`), from Telnyx's `remediation.fields`; `paper` is `letter` or `bill`; both null: the text alone.
A detail of Telnyx's that names two fields is two entries with the same text.
Refusals are `{"code", "detail"}` as everywhere; `detail` is the sentence the page shows. `bad_numbers` (422) and `not_portable` (409) also have `numbers`: `[{number, reason}]`; `missing` (409, from `submit`) has `missing` as above.

## Trying it
1. Everything against the fake (`tests/fake_telnyx.py` has the calls above, with lost answers, splits, each kind of exception, a late number). Done; the same client was run once against Telnyx's sandbox, by hand, as far as the sandbox goes.
2. **One real number, with Connor's yes for it:** a number of Photon's own at another provider (voip.ms), from the check to the move. A draft costs nothing and can be deleted; sending is the real thing.
3. Only then a customer.

## For Connor
- **To ask Telnyx (porting@telnyx.com), before the first real one:** do the fees for canceled, changed and refused orders apply to moving numbers in; what does asking for a customer's record cost, and what consent does it need; does the order's
  emergency address register 911 by itself.
- And, since the sandbox doesn't show it: after a refusal, is correcting the order enough, or must it be sent again (`actions/confirm`)? Can the day of an order under way be changed through the API until 72 hours before? Does a ported number
  read `active` on the account at once?
- The letter is Telnyx's own form. An attorney should read it once: which company it names, and whether Photon must be on it (docs/MOVE-OVER.md, part 8).
