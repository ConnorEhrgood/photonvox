"""Fails unless every CRITICAL module has 100% line and branch coverage (docs/DEV.md, "Testing rules"): anything that decides who may see or do what.
Run after a coverage run:  python tests/check_critical.py /tmp/cov.json   (scripts/remote-test.sh does with COVERAGE=1)."""
import json
import sys

# Add to this list as modules arrive (the document's validation, the compiler, the engine adapter's scoping, the fraud breaker, GDMS signing and
# the push receiver, enrollment, caller-ID choice, vox-agent request signing).
CRITICAL = [
    "app/access.py",            # roles and scopes
    "app/roles.py",             # the role catalog
    "app/deps.py",              # who is signed in, and their context in an organization
    "app/oidc.py",              # token verification
    "app/rls.py",               # who the database thinks it is talking to
    "app/sync.py",              # keeping the directory copy; resolving a first sign-in
    "app/directory/projection.py",   # applying the directory's documents to our copy
    "app/document/validate.py", # whether a phone system may be published (911 first)
    "app/document/calls.py",    # how long a person's phones ring and where an unanswered call goes: the one resolution the compiler, validator and screens read
    "app/moveover/check.py",    # what a customer's spreadsheet may put into a draft: 911 numbers and addresses, and never a number that isn't theirs
    "app/compiler/compile.py",  # the phone system as the engine runs it: routes, caller IDs, the locked 911 route
    "app/compiler/classes.py",  # which numbers each call class allows
    "app/compiler/blocking.py", # which numbers are blocked (decision 29), and that 911 never is
    "app/document/names.py",    # the names the engine would run instead of show: written harmless, and a new one refused (VOX-ATK-2)
    "app/document/policy.py",   # who may open up calling, change numbers, or reach outside their sites (review H1)
    "app/emergency.py",         # what the carrier is told about where each number is (911, decision 31)
    "app/engine/fusionpbx.py",  # the engine rows: every one in its own domain, call classes anchored, 911 and the block route as built
    "app/engine/compare.py",    # 911 and 933 as the engine's own dial plans would take them (the read that refuses a publish that leaves 911 elsewhere)
    "app/engine/live911.py",    # the rows that read evaluates: the engine's now, or as a build would leave them, before anything is written
    "app/engine/defaults.py",   # a new domain's standard rows: FusionPBX's own, for that domain only, as the reviewed contract pins them
    "app/engine/domains.py",    # adding a domain: the backup, the guard that no other domain changes, the undo
    "app/engine/features.py",   # a domain's standard features: never the excluded (listen-in), the conflicts, the guard, the undo
    "app/monitor/rules.py",     # what customers and staff are told: phone, site and engine states, whose problem it is, which problems open
    "app/monitor/classify.py",  # which registrations count as a phone (an app or a softphone never hides a desk phone's absence)
    "app/monitor/useragent.py", # the User-Agent table classify reads
    "app/monitor/store.py",     # what the monitor keeps between reads: a restart must lose nothing the rules decide from
    "app/monitor/pane.py",      # what customers are told of their phones: the Phones card, their problems, the suite's home line (WP6)
    "app/monitor/phone_level.py",   # each extension's verdict from two sources, its devices, and what an admin may do about it (WP8)
    "app/alerts.py",            # who is emailed what, when: the holds, the recipients, the ceilings, 911 exempt from all of them (WP7)
    "app/devices.py",           # the PhotonVox app's devices: their keys and proofs, pairing codes, who may enroll one on which line
    "app/gateway/registry.py",  # what each gateway is sent: which devices may call, credentials only for their lines, the seal
    "app/gdms/signing.py",      # GDMS request signing (docs/GDMS.md §2)
    "app/gdms/credentials.py",  # Photon's GDMS credentials at rest, what is ever printed of them, the push token
    "app/phones/paging.py",     # a paging speaker's allow list: who counts as a speaker, what a list may hold, and that everyone not on it is always blocked (P22209 = 0)
    "app/buttons/rules.py",     # what may be on a phone's button: never 911 or a number like it, who may be watched, the phone's own line first
    "app/buttons/grandstream.py",   # the buttons as a Grandstream takes them: every key, the four settings they need, and nothing about dialing
    "app/buttons/service.py",   # a phone gets what somebody confirmed for it and nothing else; never while it is on a call
    "app/routes/buttons.py",    # who sees and changes which layout, and who puts buttons on which phone
    "app/phones/rules.py",      # who may add a phone where; the 911 rule before the first phone; what a removal may take
    "app/phones/enroll.py",     # adding and removing a phone: the steps, the SIP passwords it reads and sends, what it may delete
    "app/phones/yealink.py",    # a Yealink phone's line: whose password its file holds, and that a removed phone's dies
    "app/yealink/files.py",     # a Yealink phone's settings file: one line per value, 911 an ordinary call on its line, nothing secret in the file that clears it
    "app/yealink/access.py",    # each Yealink phone's own address, name and password; a site's move address, open for days
    "app/yealink/deliver.py",   # which file a request gets: never another phone's, another organization's, or a removed phone's password
    "app/routes/yealink.py",    # Yealink phones: every route's organization and site scope, the 911 rule for each phone of a list
    "app/engine/passwords.py",  # one extension's SIP password on the engine: read through the one function, changed only from the value seen, never in an error
    "app/phones/retire.py",     # what a removed phone leaves behind: the factory reset asked for, its password killed, and only ever for a phone PhotonVox enrolled
    "app/phones/convert.py",    # taking over a hand-built extension's SIP password: the order, the verification, the automatic restore, the undo
    "app/routes/phones.py",     # phones: every route's organization and site scope, the push receiver
    "app/routes/extensions.py", # the phone level: each extension at the person's sites only, Check now's throttle, who sets the expectation
    "app/monitor/customers.py", # the all-customers level: each organization's line, the demo out of the totals, staff-only fields for staff (WP9)
    "app/routes/monitor.py",    # which organizations and sites each person's lines cover; staff's view of every organization, audited (WP9)
    "app/retention.py",         # which records of 911 and alert email are deleted, when, and that none is unless a setting names its kind
    "app/tokens.py",            # which organization an integration token reads, and that a token of one scope never opens another's routes (WP10)
    "app/token_age.py",         # when an integration token has ended, and what is said of one that ends soon or that nobody uses
    "app/monitor/feed.py",      # what PhotonConsole records of an organization's phones: nulls never false or zero, its point keys kept (WP10)
    "app/routes/console.py",    # the PhotonConsole feed: one organization's stored readings only, its timezone, the throttle (WP10)
    "app/carrier/__init__.py",  # what is known of each carrier, and why 911 may not leave through one as the second way
    "app/ways911.py",           # which way a 911 call went: staff learn from it that a carrier did not take one
    "app/routes/backup911.py",  # who sets a second way out for 911, and that it is refused where a publish would refuse it
    "app/carrier/telnyx.py",    # Telnyx's client: what is retried (never a POST), the sentence each failure becomes, the key in no message, "registered" (docs/TELNYX.md)
    "app/carrier/e911.py",      # the same 911 address however typed, a registered number's address changed ("stale"), what staff and customers are told
    "app/carrier/gate.py",      # the proofs a Telnyx phone system's publish needs, read fresh from the database at each compile
    "app/carrier/telnyx_ports.py",  # Telnyx's calls for moving numbers in: only our own orders, whole groups, a confirmed day only while the status says so (docs/PORTING.md)
    "app/carrier/port_rules.py",    # moving numbers in: which may be asked for, where a transfer stands, what stops it from being sent, the days and deadlines
    "app/carrier/ports.py",     # moving numbers in: never sent twice, a number ours only once it was found here, the account number and the PIN
    "app/carrier/port_views.py",    # what staff and customers read of a transfer: never a secret, and to a customer only its own numbers
    "app/carrier/service.py",   # ordering (money: once, at the price quoted), registering 911, releasing; every refusal in plain words
]

data = json.load(open(sys.argv[1]))["files"]
bad = []
for path in CRITICAL:
    f = data.get(path)
    if f is None:
        bad.append(f"{path}: not measured")
        continue
    s = f["summary"]
    if s["missing_lines"] or s.get("missing_branches", 0) or s.get("num_partial_branches", 0):
        bad.append(f"{path}: {s['percent_covered']:.1f}% (missing lines {f['missing_lines']}, missing branches {f.get('missing_branches')})")
if bad:
    print("CRITICAL modules below 100% branch coverage:\n  " + "\n  ".join(bad))
    sys.exit(1)
print(f"critical modules at 100%: {', '.join(CRITICAL)}")
