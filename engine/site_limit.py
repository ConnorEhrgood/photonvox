#!/usr/bin/env python3
"""Outside calls only from the building (December audit 2026-12-22, VOX-B-8; docs/PHONE-PLACE.md). OFF: nothing calls this yet, and no engine has it.

The design promised that a phone's extension works only from its site's known public address, so that a leaked SIP password is worth nothing.
FreeSWITCH can do that for a whole extension (its `auth-acl`), and that is the wrong tool: it refuses every call of a phone whose address is not
on the list, 911 included, the day the building's internet provider gives it another address. So this refuses only what the thief is after:

  a call to an outside number, from a phone that signed in with an extension's password, from an address that is not on the site's list.

Never refused: 911, 933, 988 and 112, with or without an 8 or 9 before them (they do not match, whatever comes before or after this rule);
calls inside the organization; calls coming in, and those a customer forwards outside (nobody signed in for them); the app, whose calls reach
FreeSWITCH from 127.0.0.1 through vox-gateway, which proves the device instead of the address.

Pure and stdlib only. `rule` is the dial plan for the generator (api/app/engine/fusionpbx.py) to write for a site that asks for it; until it does,
the command line prints the SQL for a proof on staging or a scratch engine, where PhotonVox's drift check then lists the row as an extra one:

  site_limit.py install --domain-uuid U --context D --address 203.0.113.7 [--address ...]      the SQL of one dial plan row, on standard output
  site_limit.py undo    --domain-uuid U
"""
from __future__ import annotations

import argparse
import ipaddress
import re
import sys
import uuid
from typing import List, Sequence
from xml.sax.saxutils import quoteattr

ORDER = 103                    # after the emergency route (100) and the synthetic checks, before the block route (105) and every way out
NAME = "photonvox.away"
NS = uuid.uuid5(uuid.NAMESPACE_DNS, "away.photonvox")
OUTBOUND_APP = "8c914ec3-9fc0-8ab5-4cda-6c9288bdc9a3"
NEVER = r"(?!\+?[89]?(?:911|933|988|112)$)"
LOOPBACK = "127.0.0.1"         # vox-gateway


def addresses(given: Sequence[str]) -> List[str]:
    """The site's addresses, each one public IPv4 address and no range. None at all would refuse every outside call, so none is an error."""
    out = []
    for a in given:
        ip = ipaddress.IPv4Address(a)         # a ValueError names it
        if not (ip.is_global or ip in ipaddress.ip_network("203.0.113.0/24")):
            raise ValueError(f"{a} is not a public address: a phone's address is its building's, as the internet sees it")
        out.append(str(ip))
    if not out:
        raise ValueError("no address given: every outside call would be refused")
    return sorted(set(out))


def rule(site_addresses: Sequence[str], rule_uuid: str) -> str:
    """The dial plan's XML. Every condition must hold for the call to be refused (FreeSWITCH reads a condition without an action as an "and")."""
    allowed = "|".join(re.escape(a) for a in [LOOPBACK, *addresses(site_addresses)])
    return (f'<extension name="{NAME}" continue="false" uuid="{uuid.UUID(rule_uuid)}">\n'
            '\t<condition field="${user_exists}" expression="false"/>\n'                       # not one of the organization's own numbers
            '\t<condition field="${sip_auth_username}" expression="^.+$"/>\n'                 # somebody signed in for this call
            f'\t<condition field="network_addr" expression={quoteattr("^(?!(?:" + allowed + ")$).+$")}/>\n'
            f'\t<condition field="destination_number" expression={quoteattr("^" + NEVER + "[+]?[0-9]{3,}$")}>\n'
            '\t\t<action application="log" data="WARNING PhotonVox-away extension=${sip_auth_username} to=${destination_number}"/>\n'
            '\t\t<action application="hangup" data="CALL_REJECTED"/>\n'
            '\t</condition>\n</extension>\n')


def rule_uuid(domain_uuid: str) -> str:
    return str(uuid.uuid5(NS, str(uuid.UUID(domain_uuid))))


def _q(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def install_sql(domain_uuid: str, context: str, site_addresses: Sequence[str]) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,199}", context):
        raise ValueError("the context is the domain's name")
    u = rule_uuid(domain_uuid)
    return ("begin;\n" + undo_sql(domain_uuid)
            + "insert into v_dialplans (dialplan_uuid, domain_uuid, app_uuid, dialplan_context, dialplan_name, dialplan_order, dialplan_enabled, dialplan_continue, "
              "dialplan_xml, dialplan_description, insert_date)\n"
            + f"select {_q(u)}, domain_uuid, '{OUTBOUND_APP}', {_q(context)}, '{NAME}', {ORDER}, true, false, {_q(rule(site_addresses, u))}, 'PhotonVox', now()\n"
            + f"  from v_domains where domain_uuid = {_q(str(uuid.UUID(domain_uuid)))} and domain_name = {_q(context)};\n"
            + f"do $$ begin if not exists (select 1 from v_dialplans where dialplan_uuid = {_q(u)}) then raise exception 'no such domain: nothing was written'; end if; end $$;\n"
            + "commit;\n")


def undo_sql(domain_uuid: str) -> str:
    return f"delete from v_dialplans where dialplan_uuid = {_q(rule_uuid(domain_uuid))} and dialplan_name = '{NAME}';\n"


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=["install", "undo"])
    ap.add_argument("--domain-uuid", required=True)
    ap.add_argument("--context", default="")
    ap.add_argument("--address", action="append", default=[])
    a = ap.parse_args(argv)
    try:
        sys.stdout.write(install_sql(a.domain_uuid, a.context, a.address) if a.command == "install" else undo_sql(a.domain_uuid))
    except ValueError as e:
        print(f"STOP: {e}", file=sys.stderr)
        return 2
    print(f"-- then clear the cache entry dialplan.{a.context or '<the domain>'} (vox-agent cache/delete, or the file in /var/cache/fusionpbx)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
