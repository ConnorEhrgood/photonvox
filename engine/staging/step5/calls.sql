-- Step 5's staging verification, S8 (docs/STEP5-STAGING.md): written call records in the Step 5 test domain (rows, never calls), so that
-- the feed's usage figures compared with records.sql's direct read are not all zero: minutes (outbound on the trunk, internal), the
-- seven-day count, the month's concurrent peak and the trunk's channel peak. Run on CT 610 as postgres, the SQL on standard input, with the
-- trunk's engine gateway (the feed's trunks[].engineGatewayId) as a psql variable:
--     S "$PSQL -v gw=<gateway uuid>" < engine/staging/step5/calls.sql
-- Each row ended before now (no call is in progress), none dials an emergency number, and every id starts 5e500000-0000-4000-8000-0000000008
-- (the way back deletes them by id: docs/STEP5-STAGING.md S8). The inbound rows dial the main office's number, which the seed holds with the
-- carrier `htc`, not the instance's trunk `sipp-upstream`, so they count in the totals and in no trunk's minutes (the same on both sides).
-- Inserts only into v_xml_cdr, the domain fixed: s5.vox.test.
insert into v_xml_cdr (xml_cdr_uuid, domain_uuid, extension_uuid, leg, direction, caller_id_name, caller_id_number, caller_destination,
                       destination_number, start_epoch, end_epoch, start_stamp, end_stamp, duration, billsec, last_app, last_arg, hangup_cause)
select c.id::uuid, d.domain_uuid, e.extension_uuid, c.leg, c.direction, 'Step 5 S8 written record', c.caller, c.dialed, c.dialed,
       extract(epoch from now() - make_interval(secs => c.ago))::bigint, extract(epoch from now() - make_interval(secs => c.ago - c.secs))::bigint,
       now() - make_interval(secs => c.ago), now() - make_interval(secs => c.ago - c.secs), c.secs, c.billsec, c.app,
       replace(c.arg, '<gw>', :'gw'), case when c.billsec > 0 then 'NORMAL_CLEARING' else 'NO_ANSWER' end
from (values
  -- id,                                   leg, direction,  caller,       dialed,        ago,  secs, billsec, app,      arg
  ('5e500000-0000-4000-8000-0000000008c1', 'a', 'outbound', '301',        '12125550199', 1500, 300,  290,     'bridge', 'sofia/gateway/<gw>/12125550199'),
  ('5e500000-0000-4000-8000-0000000008c2', 'a', 'outbound', '302',        '12125550198', 1400, 200,  185,     'bridge', 'sofia/gateway/<gw>/12125550198'),
  ('5e500000-0000-4000-8000-0000000008c3', 'a', 'outbound', '303',        '12125550197', 1300, 40,   0,       'bridge', 'sofia/gateway/<gw>/12125550197'),
  ('5e500000-0000-4000-8000-0000000008c4', 'a', 'inbound',  '4125550188', '12125550600', 1000, 120,  110,     'bridge', 'user/301@s5.vox.test'),
  ('5e500000-0000-4000-8000-0000000008c5', 'b', 'inbound',  '4125550188', '12125550600', 1000, 120,  110,     'bridge', 'user/301@s5.vox.test'),
  ('5e500000-0000-4000-8000-0000000008c6', 'a', 'local',    '302',        '303',         900,  60,   55,      'bridge', 'user/303@s5.vox.test')
) as c(id, leg, direction, caller, dialed, ago, secs, billsec, app, arg)
join v_domains d on d.domain_name = 's5.vox.test'
left join v_extensions e on e.domain_uuid = d.domain_uuid and e.extension = c.caller;
