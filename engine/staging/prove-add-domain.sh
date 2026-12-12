#!/usr/bin/env bash
# PhotonVox's guarded add-domain on the real staging engine (CT 610), through a throwaway PhotonVox stack on LXC 800, never production:
#   engine/staging/prove-add-domain.sh up       ship this commit's api/ to /root/vox-test/stgadd, make its .env there (secrets made there,
#                                               never printed), build and start db, migrate and api as Compose project photonvox-test-stgadd
#                                               (API on LXC 800's 127.0.0.1:18951 only; no worker, no web)
#   engine/staging/prove-add-domain.sh run      the proof (below); needs CT 610's vox-agent 0.4.0 allowing backup, domain/add, domain/remove
#   engine/staging/prove-add-domain.sh down     remove the project's containers, volume, image and folder (nothing global is pruned)
# The proof: fingerprints of every domain on the engine (engine/staging/fingerprints.sh); seed the stack (api/scripts/dev_addtest_seed.py:
# addtest.vox.test, +1 212 555 0900/0901, extensions 801/802; staging's adapter login and agent secret on standard input); `manage
# add-domain` (a backup through vox-agent, the domain's standard rows, every other domain proved unchanged); again ("already added");
# `manage publish` (with the post-publish check's synthetic calls); `manage drift` 0; SIPp calls from the upstream's address to both numbers
# (nobody is registered: the group and the user go to voicemail, which answers); every other domain byte-identical; `manage unpublish`,
# `manage remove-domain`; the domain's row, which staging's adapter login may not delete, deleted as postgres; the engine as before.
# Engine-wide nothing changes: no gateway, no ACL entry, no profile (the upstream's address stays in providers throughout).
set -uo pipefail
cd "$(dirname "$0")/../.."
HOST=lxc800 DIR=/root/vox-test/stgadd P=photonvox-test-stgadd
C="cd $DIR && IMAGE_TAG=stgadd API_PORT=18951 docker compose -p $P -f docker-compose.yml"
DOMAIN=addtest.vox.test ORG=ad0d0000-0000-4000-8000-0000000000a1
OUT="${OUT:-$HOME/.local/state/vox-staging-update}"
SIPP=scripts/sipp.sh
S() { ssh -i ~/.ssh/vox_staging root@10.10.0.60 "$@"; }
q() { S "sudo -u postgres psql -d fusionpbx -qtAX -c \"$1\""; }
manage() { ssh $HOST "$C exec -T api python -m app.manage $*"; }
pass=0; fail=0
check() { if [ "$2" = "$3" ]; then echo "ok    $1"; pass=$((pass+1)); else echo "FAIL  $1 (got $2, wanted $3)"; fail=$((fail+1)); fi; }
others() { grep -v "|$DOMAIN|" "$1"; }      # every line but the test domain's

case "${1:-}" in
  up)
    git archive --format=tar HEAD api docker-compose.yml | ssh $HOST "mkdir -p $DIR && cd $DIR && rm -rf api && tar -xf -"
    ssh $HOST "cd $DIR && [ -f .env ] || (umask 077; {
      echo POSTGRES_PASSWORD=\$(openssl rand -hex 24); echo APP_DB_PASSWORD=\$(openssl rand -hex 24); echo SYSTEM_DB_PASSWORD=\$(openssl rand -hex 24)
      echo SECRETS_KEY=\$(python3 -c 'import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())')
      echo ENVIRONMENT=development; echo DB_HOST=$P-db-1
      echo OIDC_ISSUER=http://10.10.0.80:8085; echo OIDC_AUDIENCE=none; echo OIDC_WEB_CLIENT_ID=none; } > .env)"
    ssh $HOST "$C up -d --build db migrate api" 2>&1 | grep -vE "^ *(#|=>)" | tail -5
    ssh $HOST "sleep 5; curl -s -m 5 http://127.0.0.1:18951/healthz; echo" ;;
  down)
    ssh $HOST "[ -d $DIR ] && $C down -v --rmi local 2>&1 | tail -2; docker image rm photonvox-api:stgadd 2>/dev/null; rm -rf $DIR; true" ;;
  run)
    mkdir -p "$OUT" && chmod 700 "$OUT"
    # One run at a time: two runs at once (it happened, 2026-12-12) add, publish and remove the same domain under each other.
    exec 9> "$OUT/.prove-add-domain.lock"
    flock -n 9 || { echo "another prove-add-domain.sh run holds $OUT/.prove-add-domain.lock: wait for it" >&2; exit 1; }
    echo "== before"
    bash engine/staging/fingerprints.sh > "$OUT/fp-1-before.txt"
    check "the test domain is not on the engine" "$(grep -c "|$DOMAIN|" "$OUT/fp-1-before.txt")" 0
    check "no recordings folder for it" "$(S "test -e /var/lib/freeswitch/recordings/$DOMAIN && echo there || echo none")" none
    backups_before=$(S 'ls /var/lib/vox-agent/backups 2>/dev/null | wc -l')

    echo "== seed the throwaway stack (nothing written to the engine)"
    { sed -e '1s|^|postgresql+psycopg://photonvox_adapter:|' -e '1s|$|@10.10.0.60:5432/fusionpbx|' ~/.config/photonvox/staging-adapter.pass
      cat ~/.config/photonvox/agent-10.10.0.60.secret; cat api/scripts/dev_addtest_seed.py; } \
      | ssh $HOST "$C exec -T api python -c 'import sys; url = sys.stdin.readline().strip(); secret = sys.stdin.readline().strip(); exec(sys.stdin.read(), {\"__name__\": \"seed\", \"URL\": url, \"SECRET\": secret})'"
    bash engine/staging/fingerprints.sh > "$OUT/fp-2-seeded.txt"
    check "seeding wrote nothing to the engine" "$(diff -q "$OUT/fp-1-before.txt" "$OUT/fp-2-seeded.txt" > /dev/null && echo same)" same

    echo "== manage add-domain"
    t0=$(date +%s.%N)
    manage add-domain $ORG > "$OUT/add-domain.json"; rc=$?
    echo "   $(python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); print(r["outcome"], "|", r["reason"] or "-", "| steps:", ", ".join(s["step"] for s in r["steps"]), "| backup:", (r["backup"] or {}).get("file"), (r["backup"] or {}).get("bytes"), "bytes,", (r["backup"] or {}).get("seconds"), "s | changed elsewhere:", len(r["changed_elsewhere"]))' "$OUT/add-domain.json") ($(python3 -c "print(round($(date +%s.%N) - $t0, 1))") s)"
    check "add-domain: created (exit 0)" "$rc:$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["outcome"])' "$OUT/add-domain.json")" "0:created"
    check "  a new backup on the engine, mode 600, in /var/lib/vox-agent/backups" \
      "$(S 'ls /var/lib/vox-agent/backups | wc -l')/$(S 'stat -c %a $(ls -1d /var/lib/vox-agent/backups/*.dump | tail -n 1)')" "$((backups_before + 1))/600"
    check "  the domain: its row and 32 dial plans with 335 details" \
      "$(q "select (select count(*) from v_domains where domain_name = '$DOMAIN') || '/' || (select count(*) from v_dialplans d join v_domains o using (domain_uuid) where o.domain_name = '$DOMAIN') || '/' || (select count(*) from v_dialplan_details d join v_domains o using (domain_uuid) where o.domain_name = '$DOMAIN')")" "1/32/335"
    check "  its recordings folders, 0750 www-data" "$(S "stat -c '%a %U' /var/lib/freeswitch/recordings/$DOMAIN /var/lib/freeswitch/recordings/$DOMAIN/archive | sort -u")" "750 www-data"
    check "  vox-agent manages it now" "$(S 'cat /var/lib/vox-agent/domains' | grep -cx "$DOMAIN")" 1
    bash engine/staging/fingerprints.sh > "$OUT/fp-3-added.txt"
    check "  every other domain and the engine's own rows byte-identical" "$(diff <(others "$OUT/fp-1-before.txt") <(others "$OUT/fp-3-added.txt") > "$OUT/diff-added.txt" && echo same)" same
    manage add-domain $ORG > "$OUT/add-domain-again.json"; rc=$?
    check "add-domain again: already added, nothing written" "$rc:$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["outcome"])' "$OUT/add-domain-again.json")" "0:already added"

    echo "== manage publish (with the post-publish check)"
    manage publish $ORG "'staging add-domain proof'" > "$OUT/publish.json"
    python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); print("   version", r["version"], r["state"], r["error"] or ""); [print("   check", c.get("kind"), c.get("number"), c.get("ok"), c.get("got")) for c in r["checks"]]' "$OUT/publish.json"
    check "published (the version's state: ready)" "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["state"])' "$OUT/publish.json")" ready
    check "  every post-publish check passed (synthetic calls; 911 and 933 read, never dialed)" \
      "$(python3 -c 'import json,sys; c=json.load(open(sys.argv[1]))["checks"]; print(len(c) > 0 and all(x["ok"] for x in c))' "$OUT/publish.json")" True
    manage drift $ORG > "$OUT/drift.json"
    check "  drift after the publish: nothing changed, missing or added" \
      "$(python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); d=r.get("drift", r); print(len(d.get("changed", [])), len(d.get("missing", [])), len(d.get("extra", [])))' "$OUT/drift.json")" "0 0 0"
    check "  eavesdrop and intercept are off in the domain" \
      "$(q "select string_agg(dialplan_name || '=' || dialplan_enabled, ',' order by dialplan_name) from v_dialplans d join v_domains o using (domain_uuid) where o.domain_name = '$DOMAIN' and dialplan_name in ('eavesdrop', 'intercept-ext', 'group-intercept')")" \
      "eavesdrop=false,group-intercept=false,intercept-ext=false"

    echo "== calls in, from the upstream's address (SIPp on LXC 800, ports 5141/6141/8941: clear of A1's 5121-5124, 6000-6014 and 8888-8892; nobody registered, so voicemail answers)"
    call() { $SIPP run "$1" -sf /scenarios/call.xml -s "$2" -set from 3105550199 -set domain 10.10.0.60 -i 10.10.0.80 -p 5141 -mi 10.10.0.80 -mp 6141 -cp 8941 -m 1 -timeout 45s -d 2000 \
               10.10.0.60:5080 > /dev/null 2>&1; echo $?; }
    check "the direct number 2125550901 (user 801, unregistered): voicemail answers" "$(call addtest-801 2125550901)" 0
    check "the main number +12125550900 (the group, nobody registered, then the general box): answered" "$(call addtest-main +12125550900)" 0
    check "  the engine routed both into $DOMAIN" "$(S "grep -c 'XML $DOMAIN' /var/log/freeswitch/freeswitch.log" | awk '{print ($1 >= 2) ? "yes" : "no"}')" yes
    $SIPP stop addtest-801; $SIPP stop addtest-main

    bash engine/staging/fingerprints.sh > "$OUT/fp-4-published.txt"
    check "every other domain and the engine's own rows still byte-identical after the publish and the calls" \
      "$(diff <(others "$OUT/fp-1-before.txt") <(others "$OUT/fp-4-published.txt") > "$OUT/diff-published.txt" && echo same)" same

    echo "== take it off: manage unpublish, manage remove-domain"
    manage unpublish $ORG $DOMAIN > "$OUT/unpublish.json"
    echo "   $(cat "$OUT/unpublish.json")"
    manage remove-domain $ORG > "$OUT/remove-domain.json"; rc=$?
    echo "   $(python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); print(r["outcome"], "|", r["reason"] or "-", "|", r["steps"])' "$OUT/remove-domain.json")"
    check "remove-domain: removed (exit 0)" "$rc:$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["outcome"])' "$OUT/remove-domain.json")" "0:removed"
    check "  vox-agent no longer manages it" "$(S 'cat /var/lib/vox-agent/domains 2>/dev/null' | grep -cx "$DOMAIN")" 0
    left=$(q "select count(*) from v_domains where domain_name = '$DOMAIN'")
    # staging's adapter login has no delete on v_domains (docs/ENGINE.md): the empty row stays, and is deleted here as postgres, by id and name,
    # only while no table holds a row of it.
    if [ "$left" = 1 ]; then
      held=$(q "select sum(n) from (select count(*) n from v_dialplans where domain_uuid = 'ad0d0000-0000-4000-8000-0000000000d1' union all select count(*) from v_dialplan_details where domain_uuid = 'ad0d0000-0000-4000-8000-0000000000d1' union all select count(*) from v_extensions where domain_uuid = 'ad0d0000-0000-4000-8000-0000000000d1' union all select count(*) from v_destinations where domain_uuid = 'ad0d0000-0000-4000-8000-0000000000d1' union all select count(*) from v_voicemails where domain_uuid = 'ad0d0000-0000-4000-8000-0000000000d1' union all select count(*) from v_ring_groups where domain_uuid = 'ad0d0000-0000-4000-8000-0000000000d1') x")
      check "  the domain's row is left, empty (the adapter login may not delete domains)" "$held" 0
      [ "$held" = 0 ] && q "delete from v_domains where domain_uuid = 'ad0d0000-0000-4000-8000-0000000000d1' and domain_name = '$DOMAIN'" > /dev/null
    fi
    # The proof's own call records (FusionPBX imports them about once a minute; the fingerprints leave call records out as volatile), so the
    # engine keeps nothing of the test domain: deleted by its id once imported, as postgres.
    sleep 70
    echo "   the test domain's call records deleted: $(q "with a as (delete from v_xml_cdr_json where domain_uuid = 'ad0d0000-0000-4000-8000-0000000000d1' returning 1), b as (delete from v_xml_cdr_flow where domain_uuid = 'ad0d0000-0000-4000-8000-0000000000d1' returning 1), c as (delete from v_xml_cdr_logs where domain_uuid = 'ad0d0000-0000-4000-8000-0000000000d1' returning 1), e as (delete from v_xml_cdr_extensions where domain_uuid = 'ad0d0000-0000-4000-8000-0000000000d1' returning 1), f as (delete from v_xml_cdr_transcripts where domain_uuid = 'ad0d0000-0000-4000-8000-0000000000d1' returning 1), g as (delete from v_xml_cdr where domain_uuid = 'ad0d0000-0000-4000-8000-0000000000d1' returning 1) select (select count(*) from g) || ' records (' || (select count(*) from a) + (select count(*) from b) + (select count(*) from c) + (select count(*) from e) + (select count(*) from f) || ' detail rows)'")"
    # FusionPBX's voicemail makes a folder per box it is asked about (801, 9901 for the group's box); only empty folders are removed.
    S "[ ! -d /var/lib/freeswitch/storage/voicemail/default/$DOMAIN ] || find /var/lib/freeswitch/storage/voicemail/default/$DOMAIN -depth -type d -empty -delete; rm -f /var/cache/fusionpbx/*$DOMAIN*; true"
    bash engine/staging/fingerprints.sh > "$OUT/fp-5-after.txt"
    check "the engine as before: every domain and the engine's own rows, files and folders byte-identical" \
      "$(diff "$OUT/fp-1-before.txt" "$OUT/fp-5-after.txt" > "$OUT/diff-after.txt" && echo same)" same
    check "  no recordings folder for the test domain" "$(S "test -e /var/lib/freeswitch/recordings/$DOMAIN && echo there || echo none")" none
    check "  no voicemail folder for it" "$(S "test -e /var/lib/freeswitch/storage/voicemail/default/$DOMAIN && echo there || echo none")" none
    echo "$pass passed, $fail failed (files in $OUT)"; [ $fail = 0 ] ;;
  *) sed -n '2,15p' "$0"; exit 2 ;;
esac
