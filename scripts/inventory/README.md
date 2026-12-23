# Inventory of the live phone system (BUILD-GUIDE Step 0.2)

Read-only scripts that answer ARCHITECTURE §22 question 9 about the live FusionPBX. **Written, never run by an agent** (`setup.sh` and `compare.sh`, 2026-12-22, by nobody yet): Connor runs them, or
approves each run (suite rules: read-only production checks need his go-ahead too).

| Script | Where it runs | What it reports |
|---|---|---|
| `engine.sh` | inside the FusionPBX container, as root: `pct exec 600 -- bash -s < engine.sh > engine-inventory.txt` | versions; domains and, per domain, extensions, phones, numbers, ring groups, menus, queues, voicemail, fax; phones by vendor and model; live registrations by domain, model, transport and private/public source; gateways and their state, calls through each; dial plans by app; numbers whose dial plan is missing; provisioning, email and recording settings (secret values shown only as "set"); toll-fraud exposure counts; call volume; SIP profiles, listening ports, NAT mode; fail2ban/event guard/firewall; storage; backup cron files |
| `setup.sh` | inside the container, as root: `pct exec 600 -- bash -s < setup.sh > live-a.setup.new` | how the engine is **set up**, one line for each thing in a fixed order: versions, checksums of our files and units, settings by name (secrets only as "(set)"), SIP profiles and their settings, variables, trunks, access lists, what may log in to the database and read there, firewall rules, listening ports, fax servers (0 expected). Unlike `engine.sh`'s counts it stays the same until somebody changes something, so it can be compared |
| `compare.sh` | on the runner: `scripts/inventory/compare.sh live-a.setup.new` | what differs from the report saved in the repository (`engine/live/live-a.setup.txt`, once there is one), by name; "the same" only for two whole reports in which everything was read. How and when: `docs/LIVE-A.md` |
| `host.sh` | on the Proxmox host, as root: `bash host.sh 600 601 > host-inventory.txt` | the engine container's resources, storage and network settings (no addresses), the backup jobs that include it and its newest backups, what container 601 is |

They change nothing: the database is read in a read-only transaction with a statement timeout, FreeSWITCH gets only status commands, and
nothing is written to disk. Reports hold counts and categories, domain names and gateway names; never people's names, numbers, MAC or IP
addresses, usernames or passwords. **Read a report before sending it on.**

Checked so far (2026-11-13): every table, column and app uuid the SQL uses against FusionPBX's own schema definitions (`app_config.php` on its
master branch, 5.7); the FreeSWITCH-output parsers against sample output with `mawk` (Debian's default awk): `tests/test_parsers.sh`. **Not
checked:** the SQL has not run against a real FusionPBX database (an older release may lack a table or column: each query then prints "not
available" rather than stopping), and the FreeSWITCH output format of the installed version.
