-- PhotonVox's write role may read ONE extension's SIP password at a time, and only in a domain PhotonVox manages (docs/ENGINE.md, "Hickory fully
-- managed"). Today photonvox_rw cannot read v_extensions.password at all (gate-1c.sql withholds it, gate-rw.sql grants writes only), which is
-- right for everything the publisher does: the writer never needs an existing secret. Two things do:
--   * enrolling a SECOND phone on an extension that was built by hand (its GDMS account must exist with that password), and
--   * taking over a hand-built extension's password (docs/DEPLOY.md, "Hickory fully managed", stage 2): the old one is kept sealed so the
--     change can be undone.
-- This adds one function and nothing else: no grant on the column, no change to any table, policy or role.
--   photonvox_extension_password(domain uuid, extension text) -> text
--     SECURITY DEFINER (runs with its owner's right to read the column), a fixed search_path, and it answers only for a domain listed in
--     photonvox_managed_domain (gate-rw-scope.sql: HUEPC "adopted", a domain PhotonVox added "created"): any other domain, an unknown extension,
--     or no list at all (gate-rw-scope not applied) answers NULL. EXECUTE belongs to photonvox_rw alone (not PUBLIC, so not photonvox_ro).
-- Run by gate-ext-password.sh apply, after gate-rw-scope.sh. Undo: gate-ext-password.sh undo (drops the function).
\set ON_ERROR_STOP on
begin;
create function photonvox_extension_password(p_domain uuid, p_extension text) returns text
  language sql stable security definer set search_path = pg_catalog, public
  as $f$ select e.password from public.v_extensions e
          where e.domain_uuid = p_domain and e.extension = p_extension
            and p_domain in (select m.domain_uuid from public.photonvox_managed_domain m) $f$;
revoke all on function photonvox_extension_password(uuid, text) from public;
grant execute on function photonvox_extension_password(uuid, text) to photonvox_rw;
commit;
