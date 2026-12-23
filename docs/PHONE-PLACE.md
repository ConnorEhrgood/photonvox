# Where a desk phone is: the moved phone, and the leaked password

Written 2026-12-22 for the December audit (VOX-B-8). ARCHITECTURE §11 and §15 promised two protections that **did not exist**: a warning when a phone
turns up somewhere else, and phones that work only from their own building. This is what each needs, what is built, and what is not.

| Protection | Built | Not built |
|---|---|---|
| **The moved-phone warning** (part 1) | the engine's half: vox-agent 0.7.0 gives each registration a `place` | the monitor's half (`api/app/monitor`): learning a site's usual place, the problem row, the words on the page |
| **Outside calls only from the building** (part 2) | the rule itself, tested as text: `engine/site_limit.py`. Nothing uses it: **off** | the generator writing it (`api/app/engine/fusionpbx.py`), a site's setting for it, a proof on a real FreeSWITCH, Connor's yes for each customer |

**Until both columns are done, neither protects anybody, and nobody may be told they do.**

## 1. The moved-phone warning

Someone takes a desk phone home. It signs in and works, and a 911 call from it sends help to the office. PhotonVox can't stop that, but it can say so.

- **What the engine says.** Each registration in the agent's `live` has `place`: 16 digits that are the same for the same public address and say nothing
  else. The agent still never tells an address. The key is the engine's own (`/var/lib/vox-agent/place.key`); an engine that lost it, or another engine,
  gives other digits. An older agent sends no `place`, and a null one means "can't say".
- **What the monitor should do with it.** For each site, the usual place is the one most of its phones have shared for a day. Then:
  - one phone at another place for more than 15 minutes: a problem for staff, and on the page beside the phone: *"This phone may have moved. If it did, 911
    would send help to (site's address)."* It goes away when the phone is back or staff says "it's meant to be there" (that place is then the phone's own);
  - **every** phone of a site at a new place at once: the building got another address, or the engine another key. Nobody moved. Learn the new place, say nothing;
  - a site with one phone has no "most": its place is the one it has had for a week;
  - `place` null or absent: not checked, and never "in its place".
- **It isn't an alarm and changes no call.** The address 911 gets is the site's until somebody moves the phone to another site in PhotonVox.
- **What it can't see:** a phone taken to another room or floor, one behind a VPN into the office, or two buildings behind one address.

## 2. Outside calls only from the building

A SIP password that leaks works today from any address the colo's router lets in: every HTC customer's. Calls then go out on the customer's account, and the
spend limit that would stop them isn't built either.

**What was promised is the wrong tool.** FreeSWITCH can tie an extension to an address (`auth-acl`), and then refuses *every* request from
elsewhere (read in `sofia_reg.c`, 1.11.1), a 911 call too. An office's address changes when its internet provider changes something, usually at night. The next
morning no phone there could call anyone, 911 included. A stolen password costs money; that costs more. **So not that.**

**Instead,** one dial plan rule after the emergency route and before every way out (`engine/site_limit.py`): a call to an **outside number**, by a phone that **signed in**,
from an address **not on the site's list**, is refused and written to the log (`PhotonVox-away extension=…`). It never touches 911, 933, 988 or 112 in any form, calls inside the
organization, calls coming in, forwarded calls, or the app. When the building's address changes, outside calls stop with one clear reason in the log, 911 goes
on working, and the monitor has the line to raise a problem from.

- **Off by default, and a choice for each site.** Only for a site with a **fixed** address, confirmed by its internet provider, not one that has merely not changed for a while.
- **What it leaves open:** a thief can still sign in and be called, and reach the organization's own extensions and voicemail. The password must be changed as soon as
  the rule catches one.
- **Two ways around it, both seen on staging on 2026-12-23, to be closed before anybody is given it:**
  1. *a transfer:* the phone elsewhere calls a colleague and transfers the colleague to an outside number. The colleague's leg makes that call, and nobody signed in for it;
  2. *a forward:* the phone elsewhere dials `*72` and an outside number. From then on every call to that extension goes out, whoever calls it.
  So the generator must also refuse, from elsewhere, the forwarding codes (`*72`, `*90`, `*92` and the like) and a transfer whose transferor is elsewhere.
- **Seen on staging on 2026-12-23** (`a1.vox.test`, the rule in for a few minutes): from the building everything went; from elsewhere an outside call got 603 and its line in the log, a colleague and the
  echo went through; the app called outside. FreeSWITCH's own reader says of 911, 933, 988 and 112, alone, with an 8 or 9 and with a +, that the rule does not match. No such number was dialed.
- **To finish it:** a site setting (its fixed addresses; empty is off), the generator calling `site_limit.rule`, the document's checks, then a proof on staging or a
  scratch engine: SIPp signs in from two addresses and calls an outside number, an extension, a forwarded number and the *stand-in* for 933. Never 911.
- **At Hickory:** only with Connor's yes, after its phones are converted, and once HTC has said that the church's address is fixed.

**Question for Connor:** is the rule above, which lets a phone at home still call 911, the right one? Recommended: yes, and build part 1 first.

*Not the same thing:* `engine/live/site-allow.sh` also holds a building's address, for the opposite reason: so that FusionPBX's guard never blocks the building after a wrong
password. That list gives nobody any right, and part 2 doesn't read it.
