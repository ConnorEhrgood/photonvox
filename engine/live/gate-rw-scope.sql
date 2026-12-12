-- PhotonVox's write role held to its own domains in the database itself (audit VOX-B-1), and allowed to add new domains and nothing more
-- (docs/DEPLOY.md, "Adding a domain"). Revised 2026-12-12 for adding domains (branch engine/domain-add); proved on a scratch engine (FusionPBX
-- 5.5.12, PostgreSQL 18, the live engine's roles: engine/scratch/grants-proof.sh). NOT APPLIED on CT 600: engine/live/gate-rw-scope.sh
-- apply, with Connor's go. Run by that script as postgres, which sets :'domain' (HUEPC's domain_uuid, read by name).
--
-- After it, photonvox_rw (engine/live/gate-rw.sql) may:
--   * read what photonvox_ro reads, as before (every domain: the writer's check that no other domain answers a number, and the add-domain
--     guard's fingerprints, read other domains);
--   * insert, update and delete rows of the nine tables PhotonVox writes **only in a domain listed in photonvox_managed_domain** (HUEPC,
--     "adopted"; the domains it added, "created"); a row of any other domain, or of no domain, is refused by Postgres;
--   * add a domain: list a domain_uuid that is not on the engine yet as "created" (the only rows it may add to that list), then insert that
--     domain's v_domains row (5 columns, a name no domain has), then its rows; delete a v_domains row only of a domain it created (the
--     add-domain undo). It may never update a v_domains row, delete one it did not create, or list an existing domain.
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
commit;
