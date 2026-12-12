-- Step 5's staging verification, S8 (docs/STEP5-STAGING.md): the Step 5 test domain's rows the usage figures come from, as one JSON object
-- in contract/console-feed's records shape (figures.py). Read only; run on CT 610 as postgres, the SQL on standard input. Never a caller's
-- number beyond what the rows hold, never network_addr; the domain is fixed: s5.vox.test.
select json_build_object(
  'v_extensions', (select coalesce(json_agg(json_build_object('extension', e.extension, 'enabled', e.enabled::text = 'true') order by e.extension), '[]')
                   from v_extensions e join v_domains d using (domain_uuid) where d.domain_name = 's5.vox.test'),
  'v_xml_cdr', (select coalesce(json_agg(json_build_object(
                    'xml_cdr_uuid', x.xml_cdr_uuid, 'leg', x.leg, 'direction', x.direction,
                    'start_stamp', to_char(x.start_stamp at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                    'end_stamp', to_char(x.end_stamp at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                    'billsec', coalesce(x.billsec, 0), 'last_app', x.last_app, 'last_arg', x.last_arg,
                    'caller_destination', x.caller_destination, 'destination_number', x.destination_number) order by x.start_stamp), '[]')
                from v_xml_cdr x join v_domains d using (domain_uuid)
                where d.domain_name = 's5.vox.test' and x.start_stamp > now() - interval '40 days'));
