-- PhotonVox's write role held to its own domains in the database itself (audit VOX-B-1), and allowed to add new domains and nothing more
-- (docs/DEPLOY.md, "Adding a domain"). Revised 2026-12-12 for adding domains (branch engine/domain-add); proved on a scratch engine (FusionPBX
-- 5.5.12, PostgreSQL 18, the live engine's roles: engine/scratch/grants-proof.sh). APPLIED on CT 600 2026-12-12 (docs/LIVE-A.md) with
-- engine/live/gate-rw-scope.sh apply; another engine needs Connor's go. Run by that script as postgres, which sets :'domain' (HUEPC's domain_uuid, read by name).
--
-- After it, photonvox_rw (engine/live/gate-rw.sql) may:
--   * read what photonvox_ro reads, as before (every domain: the writer's check that no other domain answers a number, and the add-domain
--     guard's fingerprints, read other domains);
--   * insert, update and delete rows of the nine tables PhotonVox writes **only in a domain listed in photonvox_managed_domain** (HUEPC,
--     "adopted"; the domains it added, "created"); a row of any other domain, or of no domain, is refused by Postgres;
--   * add a domain: list a domain_uuid that is not on the engine yet as "created" (the only rows it may add to that list), then insert that
--     domain's v_domains row (5 columns, a name no domain has), then its rows; delete a v_domains row only of a domain it created (the
--     add-domain undo). It may never update a v_domains row, delete one it did not create, or list an existing domain.
--   * and since FusionPBX picks dial plans by context and by number, not by domain (dialplan.lua: a domain's calls run every dial plan in
--     its context, 'global' and '${domain_name}'; in 'single' mode a public call runs the dial plan of whichever v_destinations row has the
--     number, in any domain), insert or update (revised 2026-12-12, review of huepc/managed-911-features):
--       - a dial plan only in its domain's own context, 'public' (and then one no other domain's number points to), or its own
--         'conf-xfer@<domain>' context: never 'global', '${domain_name}' or another domain's context;
--       - a dial plan detail, a menu option or a ring group member only under a parent row of the same domain;
--       - a number (v_destinations) only when no other domain holds the same last ten digits, and pointing only to a dial plan of the same
--         domain (or none).
-- Every other role reads and writes exactly as before: one permissive policy for everyone on each table, and the restrictive ones name
-- photonvox_rw alone. FusionPBX's own login (fusionpbx) is a superuser, which row-level security never applies to.
-- Undo: engine/live/gate-rw-scope.sh undo (the policies, row-level security, the two grants on v_domains and the list, all gone).
\set ON_ERROR_STOP on
begin;
create table photonvox_managed_domain (
  domain_uuid uuid primary key,
  kind text not null check (kind in ('adopted', 'created')),
  note text not null default '',
  added_at timestamptz not null default now());
revoke all on photonvox_managed_domain from public;
grant select, insert (domain_uuid, kind, note) on photonvox_managed_domain to photonvox_rw;
alter table photonvox_managed_domain enable row level security;
create policy photonvox_rw_read on photonvox_managed_domain for select to photonvox_rw using (true);
create policy photonvox_rw_claim on photonvox_managed_domain for insert to photonvox_rw
  with check (kind = 'created' and not exists (select 1 from v_domains d where d.domain_uuid = photonvox_managed_domain.domain_uuid));
insert into photonvox_managed_domain (domain_uuid, kind, note) values (:'domain', 'adopted', 'taken over in place (decision 32)');

grant insert (domain_uuid, domain_name, domain_enabled, domain_description, insert_date) on v_domains to photonvox_rw;
grant delete on v_domains to photonvox_rw;
alter table v_domains enable row level security;
create policy photonvox_everyone on v_domains as permissive for all to public using (true) with check (true);
create policy photonvox_rw_insert on v_domains as restrictive for insert to photonvox_rw
  with check (domain_uuid in (select m.domain_uuid from photonvox_managed_domain m where m.kind = 'created')
              and not exists (select 1 from v_domains d where lower(d.domain_name) = lower(v_domains.domain_name)));
create policy photonvox_rw_update on v_domains as restrictive for update to photonvox_rw using (false);
create policy photonvox_rw_delete on v_domains as restrictive for delete to photonvox_rw
  using (domain_uuid in (select m.domain_uuid from photonvox_managed_domain m where m.kind = 'created'));

do $$
declare t text;
begin
  foreach t in array array['v_extensions', 'v_voicemails', 'v_destinations', 'v_ivr_menus', 'v_ivr_menu_options', 'v_ring_groups',
                           'v_ring_group_destinations', 'v_dialplans', 'v_dialplan_details'] loop
    execute format('alter table %I enable row level security', t);
    execute format('create policy photonvox_everyone on %I as permissive for all to public using (true) with check (true)', t);
    execute format('create policy photonvox_rw_insert on %I as restrictive for insert to photonvox_rw '
                   'with check (domain_uuid in (select m.domain_uuid from photonvox_managed_domain m))', t);
    execute format('create policy photonvox_rw_update on %I as restrictive for update to photonvox_rw '
                   'using (domain_uuid in (select m.domain_uuid from photonvox_managed_domain m)) '
                   'with check (domain_uuid in (select m.domain_uuid from photonvox_managed_domain m))', t);
    execute format('create policy photonvox_rw_delete on %I as restrictive for delete to photonvox_rw '
                   'using (domain_uuid in (select m.domain_uuid from photonvox_managed_domain m))', t);
  end loop;
end $$;

-- What runs where (insert and update; another set of restrictive policies, so both must hold).
create policy photonvox_rw_scope_insert on v_dialplans as restrictive for insert to photonvox_rw
  with check (dialplan_context in ((select d.domain_name from v_domains d where d.domain_uuid = v_dialplans.domain_uuid), 'public',
                                   'conf-xfer@' || (select d.domain_name from v_domains d where d.domain_uuid = v_dialplans.domain_uuid))
              and not exists (select 1 from v_destinations o where o.dialplan_uuid = v_dialplans.dialplan_uuid
                              and o.domain_uuid is distinct from v_dialplans.domain_uuid));
create policy photonvox_rw_scope_update on v_dialplans as restrictive for update to photonvox_rw
  using (true)
  with check (dialplan_context in ((select d.domain_name from v_domains d where d.domain_uuid = v_dialplans.domain_uuid), 'public',
                                   'conf-xfer@' || (select d.domain_name from v_domains d where d.domain_uuid = v_dialplans.domain_uuid))
              and not exists (select 1 from v_destinations o where o.dialplan_uuid = v_dialplans.dialplan_uuid
                              and o.domain_uuid is distinct from v_dialplans.domain_uuid));
do $$
declare t text; parent text; col text;
begin
  foreach t in array array['v_dialplan_details:v_dialplans:dialplan_uuid', 'v_ivr_menu_options:v_ivr_menus:ivr_menu_uuid',
                           'v_ring_group_destinations:v_ring_groups:ring_group_uuid'] loop
    parent := split_part(t, ':', 2); col := split_part(t, ':', 3); t := split_part(t, ':', 1);
    execute format('create policy photonvox_rw_scope_insert on %1$I as restrictive for insert to photonvox_rw '
                   'with check (exists (select 1 from %2$I p where p.%3$I = %1$I.%3$I and p.domain_uuid = %1$I.domain_uuid))', t, parent, col);
    execute format('create policy photonvox_rw_scope_update on %1$I as restrictive for update to photonvox_rw using (true) '
                   'with check (exists (select 1 from %2$I p where p.%3$I = %1$I.%3$I and p.domain_uuid = %1$I.domain_uuid))', t, parent, col);
  end loop;
end $$;
create function photonvox_ten(prefix text, area text, num text) returns text language sql immutable
  as $f$ select right(regexp_replace(coalesce(prefix, '') || coalesce(area, '') || coalesce(num, ''), '[^0-9]', '', 'g'), 10) $f$;
create policy photonvox_rw_scope_insert on v_destinations as restrictive for insert to photonvox_rw
  with check ((dialplan_uuid is null or exists (select 1 from v_dialplans p where p.dialplan_uuid = v_destinations.dialplan_uuid
                                                and p.domain_uuid = v_destinations.domain_uuid))
              and not exists (select 1 from v_destinations o where o.domain_uuid is distinct from v_destinations.domain_uuid
                              and photonvox_ten(o.destination_prefix, o.destination_area_code, o.destination_number) <> ''
                              and photonvox_ten(o.destination_prefix, o.destination_area_code, o.destination_number)
                                  = photonvox_ten(v_destinations.destination_prefix, v_destinations.destination_area_code,
                                                  v_destinations.destination_number)));
create policy photonvox_rw_scope_update on v_destinations as restrictive for update to photonvox_rw
  using (true)
  with check ((dialplan_uuid is null or exists (select 1 from v_dialplans p where p.dialplan_uuid = v_destinations.dialplan_uuid
                                                and p.domain_uuid = v_destinations.domain_uuid))
              and not exists (select 1 from v_destinations o where o.domain_uuid is distinct from v_destinations.domain_uuid
                              and photonvox_ten(o.destination_prefix, o.destination_area_code, o.destination_number) <> ''
                              and photonvox_ten(o.destination_prefix, o.destination_area_code, o.destination_number)
                                  = photonvox_ten(v_destinations.destination_prefix, v_destinations.destination_area_code,
                                                  v_destinations.destination_number)));
commit;
