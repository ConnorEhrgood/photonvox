# PhotonVox pricing: market research, COGS and the proposed price list

**Status: PROPOSAL (2026-12-10). Nothing is applied and no billing exists** (metering is R2, billing R3). This doc is the
basis for Connor's decision. Market figures were gathered 2026-12-10 from vendor pages, price sheets and cost guides (sources
at the end). **The single biggest unknown is Hickory Telephone's (HTC) actual wholesale rates**: COGS below uses public
carrier wholesale benchmarks (Telnyx, Twilio, Flowroute, SIP.US) and must be redone with HTC's numbers before prices are
final — on-net local termination at an ILEC may well be cheaper, which only improves the margins shown. USD per month unless
stated; regulatory fees are separate line items (§5).

## 1. The recommendation in one page

**Seats and lines** (month-to-month / annual):

| Product | Monthly | Annual | What's in it |
|---|---|---|---|
| **Basic line** | **$12** | **$10** | Common area, lobby, break room, door station, gate, paging, back-office analog (ATA). Extension, outbound US/CA (fair use 200 min), shares the site's numbers, 911 via the site. No personal number. *Not* for life-safety lines (§4) |
| **Standard seat** | **$24** | **$21** | A full user: extension + direct number, unlimited US/CA calling (fair use: org-pooled average 750 outbound min/seat), voicemail-to-email **with transcription**, locked E911, desk phone provisioned by scan (GDMS), and every org-level feature included: auto attendants, ring groups, business hours/holidays, **text-to-speech greetings**, music on hold, monitoring |
| **Pro seat** (R2 features) | **$32** | **$28** | Standard + the PhotonVox app (desktop/mobile/browser softphone), call recording, call queues with supervisor views, 100 toll-free minutes pooled |
| Voicemail-only box | $4 | $4 | |

**Numbers, fax and add-ons**

| Item | Price |
|---|---|
| Extra local number (911-registered at its site) | **$6** |
| Toll-free number | **$6** + **$0.035/min** inbound |
| Call recording (on a Standard seat) | **$5**/seat (in Pro) |
| **Virtual fax** (fax-to-email/web, number included) | **$12** for 250 pages (send + receive), **$0.06/page** over; extra fax number $4 |
| **Fax line** (T.38 on an ATA, for fax machines and MFPs) | **$20** per line, 500 pages fair use, **$0.04/page** over; ATA $59 one-time |
| International calling | off by default (toll-fraud defaults); at cost + 50% when an owner turns a country on |
| Texting (R3) | 100 SMS/seat included in Standard/Pro; extra **$15 per 1,000**; 10DLC registration passed through (one-time ~$20, then **$15/mo** per business) |

**PhotonVox Trunking** (SIP trunks for a customer's own PBX)

| Item | Price |
|---|---|
| Unlimited channel (US/CA, org-pooled fair use 2,000 min/channel) | **$25** monthly / **$23** annual |
| Metered channel (low-use) | **$8** + **$0.012/min** outbound, inbound included |
| Number on a trunk | **$2**; E911 registration **$3** per number that can call out |

**One-time and terms**

- **Activation: $0.** Partners charge their own installation. **Porting in: free** on a 12-month term, otherwise **$15/number**.
- **Phones:** buy GRP2602P **$59**, GRP2612P **$79**, HT801 ATA **$59** — or rent **$3 / $4 / $3** a month.
- **Partner (integrator) price = list less 35%** (same as PhotonGuard). Partners set their own retail.
- **No "regulatory recovery" fee.** Government fees (USF, state 911) are passed through at cost as line items (§5).

**Positioning in one line:** priced with the national SMB leaders (Ooma $19.95, RingCentral $20 annual / $30 monthly, Zoom
$16–18) and at or below the regional ILEC/municipal hosted PBX ($24.95–39.99), but **delivered and installed by a local
integrator, with auto attendants, TTS greetings, transcription and locked 911 included** where ILECs charge $15–20/month per
auto attendant — and with fax and analog lines on the same bill.

## 2. COGS: what a line costs us

### Carrier benchmark (public wholesale, 2026-12-10; HTC's real rates to replace these)

| Item | Benchmark | Range seen |
|---|---|---|
| Local number (DID) | $1.00/mo | $0.50–1.15 |
| E911, fixed address, per number | $1.50/mo | $0.75–1.50 (nomadic $2.50); $75–95 fee per unaddressed 911 call |
| Outbound US lower-48 | $0.008/min | $0.0046–0.010 |
| Inbound local | $0.0035/min | $0.0028–0.0055 |
| Toll-free inbound | $0.013/min; number $1–2/mo | $0.0098–0.0175 |
| CNAM dip (inbound name) | $0.004/call | $0.003–0.01; outbound listing ~free |
| Fax (T.38) | ~$0.015/page all-in (≈$0.007/page + ~1 min) | |
| SMS out | ~$0.008–0.009 incl. carrier fee; 10DLC $4.50 + $15 one-time, $10/mo per campaign | |

### Overhead per line (at ~300 lines)

| Item | $/line/mo |
|---|---|
| Platform (FusionPBX instances in the HTC colo, the R2 DC10 standby, PhotonVox app on the shared host, GDMS, TTS in Google's free tier, monitoring) + regulatory compliance (Form 499, CPNI, counsel) — est. $400/mo total | **1.33** |
| Support: direct customer **1.50** / partner-sold **0.50** (the partner does tier 1) | 0.50–1.50 |
| Add-ons (numbers, boxes, recording) | 0.10 |

### Usage profiles

- **Standard seat, typical** (Telzio: ~400 min/employee/month): 250 out + 250 in, 100 CNAM dips, transcription → **carrier
  $6.08**, all-in **$7.91** partner-sold.
- **Standard seat at the fair-use cap** (org-pooled 750 out + 400 in): carrier ~$11.6 → the pool is what protects margin.
- **Basic line**: 100 out + 50 in → carrier ~$1, all-in ~$2.81.
- **SIP channel**: typical 1,500 min (750/750) → $8.62 carrier; at the 2,000 fair use → $11.50.

## 3. The market (2026-12-10)

**National UCaaS, full seat (annual / monthly):** RingCentral RingEX $20/$30 (Core) to $35/$45; Nextiva $15–25 annual;
Zoom Phone unlimited $16/$18; Ooma Office $19.95/$24.95/$29.95 (monthly, no contract); Vonage $19.99–39.99 (1-yr);
Dialpad $15/$27; Intermedia Unite $27.99; GoTo ~$26/$29; Teams Phone + calling plan $17/$20.40 (+ M365). **Band: $15–35
annual, $23–50 monthly.**

**Regional, municipal and ILEC hosted PBX (the closest peers to an HTC-backed offer):** All West (rural ILEC) from $9.99;
TDS managedIP $24.95–31.95 (36-month); SpringNet $25–27 seat, $10 extension-only, AA $15, toll-free $8.95, virtual fax
$15.95, transcription $2.95; OMU $39.99 line, $14.99 extension, AA $19.99; Spectrum $20 promo / $31.99; Comcast $24.95–44.95;
Cable One from $19.99. **Band: $10–40; extras sold à la carte.**

**Basic / common-area:** extension-only $10–15; Teams shared device $8 (+$8 to dial out); Zoom metered ~$10 + usage;
ILEC lobby seat $20–25.

**White-label wholesale (for context):** $2–19/seat platform-only (numbers, E911, taxes extra); vendor-stated reseller
margins 50–75% (biased upward).

**Fax:** virtual fax $9–19 for 200–550 pages (Fax.Plus $8.99/200, eFax $18.99/200, SRFax HIPAA $12.60/200, Nextiva
$9.95/500, HumbleFax $10 "unlimited"), overage $0.03–0.15/page; extra number ~$5. **ATA/T.38 fax line $25–48** bundled
(sip.us $24.95/1,000 pages, Patton $34–48 unlimited), or ~$9 + $0.025/min (T38Fax); ATA $129–160.

**SIP trunks:** unlimited channel **$20–25** list (SIPStation, sip.us, Nextiva, Intermedia; fair use ~3,000 min);
metered $0.005–0.008 out; DID $1–2 (up to ~$4 on unlimited plans); E911 $1.39–2.50/number.

**POTS replacement (life safety):** **$35–55/line**, ~$40 anchor (Ooma AirDial $39.95, Atlantech $40, Lumen ~$47.50),
cellular + battery hardware bundled or $400–500 per box, 36-month terms; cable analog lines $20–40 are not sold for life
safety.

## 4. What the list deliberately does

1. **Includes what ILECs nickel-and-dime** (auto attendants, hunt/ring groups, TTS greetings, transcription, monitoring):
   that is the integrator's sales line against the local incumbents.
2. **Fair use is pooled per organization**, so one heavy caller doesn't break a seat — and pricing assumes the typical
   ~400 min/employee.
3. **Fax two ways:** virtual for most, a real T.38 line for the MFP that must stay — undercutting sip.us/Patton.
4. **Life-safety lines are not offered yet.** An ATA on the customer's internet has no cellular path or battery and is not
   acceptable for elevators (ASME A17.1), fire panels (NFPA 72/UL 864) or alarm lines. Offer it later through a listed
   cellular communicator (AirDial, Telguard or similar) at the **~$40/line** market anchor — a natural tie-in with
   PhotonGuard sites. The Basic line covers door, gate, paging and back-office analog.
5. **HIPAA fax is not claimed** until delivery is secure (encrypted portal/link rather than a PDF attached to email) and a BAA
   process exists; then it can be a no-premium differentiator, as SRFax and Documo do.

## 5. Regulatory fees (pass-through, not price)

- **Federal USF:** contribution factor 42.0% (Q4 2026), **48.3% proposed for Q1 2027**; interconnected VoIP uses the 64.9%
  safe harbor → ~27–31% of the assessable (interstate) portion. Shown as a line item, as every provider does. If Photon is a
  *de minimis* reseller, HTC charges it to Photon instead — either way it must be recovered.
- **Pennsylvania 911 fee: $1.95 per line** that can call out (through 2029-01-31); other states vary (~$0.14–2.00).
- **No "regulatory recovery fee"** (Nextiva charges $3.95/line, Vonage $3.50 + $0.99): passing through only real government
  fees is cleaner and a selling point.
- Photon's regulatory standing (§19 of ARCHITECTURE: 499 filing, CPNI, CALEA, state registration — or selling as HTC's
  agent) decides who collects and remits. **Needs counsel before customers beyond today's.**

## 6. Margins of the proposed list

Benchmark carrier, ~300 lines. Partner = list less 35%. "Cap" = at the fair-use limit.

| Product | List | GM list (direct) | Partner price | GM partner typ / at cap |
|---|---|---|---|---|
| Basic line | $12 / $10 ann. | 68% / 62% | $7.80 / $6.50 | 64% / 52% |
| Standard seat | $24 / $21 ann. | 63% / 58% | $15.60 / $13.65 | 49% / 17% (annual 42% / 5%) |
| Pro seat | $32 / $28 ann. | 67% / 62% | $20.80 / $18.20 | 53% / 29% |
| Extra number | $6 | 57% | $3.90 | 33% |
| Toll-free number | $6 + $0.035/min | 73% | $3.90 | 59% |
| Virtual fax | $12 | 70% | $7.80 | 54% / 35% (all 250 pp) |
| Fax line (ATA) | $20 | 64% | $13.00 | 53% / 32% (500 pp) |
| SIP channel | $25 / $23 ann. | 54% | $16.25 | 36% / 18% (2,000 min) |
| Recording, voicemail box | $5, $4 | 96% | | 88–94% |

- Typical-use margins are healthy (49–64% to Photon on partner-sold seats). **The thin spots are the fair-use caps**
  (annual Standard and SIP channels near the cap) — acceptable because pooled averages sit far below the caps, and they all
  improve if HTC's on-net rates beat the benchmark.
- **Voice resellers often expect 40–50% margin** (vs. 35% here). Revisit the partner discount once HTC's rates are known; a
  deeper discount is affordable only if carrier cost comes in well under the benchmark.

## 7. Open decisions for Connor

1. **HTC's wholesale rates** (DID, E911 per number, local/LD per minute, toll-free, T.38 fax support, porting) — the input
   everything else depends on. Then redo §2/§6.
2. **Accept the anchors:** Standard $24 / $21 annual, Basic $12, Pro $32 (R2), virtual fax $12, fax line $20, SIP channel $25.
3. **Partner discount:** 35% (consistent with PhotonGuard) or 40%+ for voice once HTC rates are known.
4. **Fair-use pools:** 750 outbound min per Standard seat and 2,000 per SIP channel, org-pooled; overage $0.015/min.
5. **Regulatory path (§5):** sell as an interconnected VoIP provider (Form 499, CPNI, etc.) or as HTC's agent — counsel.
6. **Life-safety lines** later via a listed cellular communicator at ~$40/line (with PhotonGuard), or not at all.
7. **HIPAA fax** only after secure delivery + BAA process.

## Sources (fetched 2026-12-10 unless dated)

- UCaaS: ringcentral.com/office/plansandpricing.html; nextiva.com/pricing; zoom.us/pricing/zoom-phone; ooma.com/office/plans; vonage.com; dialpad.com; intermedia.com/products/unite/pricing; support.google.com/a/answer/9229433; o365hq.com (Teams list); callhippo, quo.com, tech.co, fitsmallbusiness (3rd-party).
- Regional/ILEC: allwest.com; tdsbusiness.com; springnet.net rate sheet (eff. 2026-06-25); omu.org/telephone-rates; spectrum.com price guide (eff. 2025-09-22); cloudtalk.io (Comcast); telecompetitor.com (Cable One); ipcomms.net/hosted-pbx/pricing.
- Wholesale/white-label: voiply, viirtue, portaone, skyswitch (vendor statements).
- Carrier: telnyx.com/pricing (numbers, elastic-sip, fax-api, messaging, number-lookup); twilio.com SIP trunking US pricing; flowroute.com/pricing-details; sip.us/pricing; signalwire.com/pricing; plivo.com; bandwidth.com/pricing; presidio.com Intrado list; USAC contribution factors (DA 26-946, DA 26-1253); PEMA (PA 911 fee); FCC 2006 safe-harbor order.
- Fax: efax.com/pricing; fax.plus/pricing; ringcentral.com/products/fax; srfax.com; humblefax.com; documo.com/plans; ifaxapp.com; metrofax.com; nextiva.com/products/vfax.html; sip.us; patton.com/cloud-fax; t38fax.com/pricing.
- POTS replacement / SIP trunks: TouchTone Ooma AirDial partner sheet (rev 2023-08-25); atlantech.net; intwineconnect.com; fusionconnect.com; napcosecurity.com/starlink; alarmgrid.com; kingsiii.com; sipstation.com; intermedia.com; nextiva.com/products/sip-trunking.html.
