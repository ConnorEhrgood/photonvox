-- PhotonVox's write role may not put a command into the engine (December audit 2026-12-22, VOX-B-16). gate-rw-scope.sql holds photonvox_rw to its
-- own domains; inside them it could still write any dial plan action, FreeSWITCH's `system` among them, so whoever takes over PhotonVox's server
-- could run commands on the machine that carries everybody's calls. PhotonVox's own code refuses such an action (check_xml in
-- api/app/engine/fusionpbx.py), and that code is on the server that was taken over; this makes the engine's database refuse it as well.
-- Run by gate-rw-commands.sh (in one transaction), which first tries it on every row the role already manages. Five functions and a trigger on each of
-- the nine tables; no table, row, grant or policy changes. It looks at photonvox_rw only: FusionPBX's own pages and every other login write as before.
--
-- What is refused, in an action of a dial plan (its XML and its details), a menu's option and exit, a ring group's timeout, a number's
-- destination and an extension's dial string:
--   * an application that runs a command, a script or another program's orders (the list `runs`), under its own name or behind another one
--     (`bind_digit_action … exec:system,…`, `system::…`, `system:… inline`, `loopback/app=system:…`);
--   * `lua` with anything but FusionPBX's own scripts (the list `scripts`: what PhotonVox's dial plans and FusionPBX 5.5.12's standard features run);
--   * a variable that runs something when the call is answered or ends (`api_on_answer=system …`, `execute_on_…`, `bridge_pre_execute_…`);
--   * `${system …}` and the like in any column, and a name put together from another variable (`${sys${x}tem …}`);
--   * any `${…}` in an extension's names, and `&#…;` there, which FreeSWITCH reads as the character it stands for;
--   * XML that two readers could read differently: not well formed, a DTD, a comment, CDATA, or an element dial plans don't have.
-- What it does NOT stop: calls to anywhere through the engine's trunks (the role writes routes: that is its work), listening to a call
-- (`eavesdrop`, `intercept`), a recording into a folder FreeSWITCH may write, whatever a FusionPBX script does with its words, and a command put
-- together from pieces in several variables, or taken from a call's own headers. It is a second lock, not a reason to leave the first one open.
create function photonvox_run_words() returns text language sql immutable as $f$
  select '(?:(?:bg_?)?(?:system|spawn\w*)|lua|luarun|js|jsrun|jsapi|javascript|v8|python3?|pyrun|perl|perlrun|managed\w*|java|basic|erlang\w*|'
      || 'socket|httapi|curl\w*|shell_stream|expand|bgapi|fsctl|load|unload|reload\w*|global_setvar|set_global|limit_execute|limit_hash_execute|'
      || 'sched_broadcast|sched_api|uuid_broadcast|originate|tone_detect)' $f$;

-- `${…}` in any text: what FreeSWITCH runs while it reads the text.
create function photonvox_expands(v text) returns text language plpgsql immutable set search_path = pg_catalog, public as $f$
begin
  if v ~* ('\$\{\s*' || photonvox_run_words() || '\M') then return 'a command inside ${...}'; end if;
  if v ~ '\$\{[^}(\s]*\$' then return 'a variable''s name made from another variable'; end if;
  return null;
end $f$;

-- One action (an application and its data), or a dial string (application null): the reason it is refused, or null.
create function photonvox_runs(app text, data text) returns text language plpgsql immutable set search_path = pg_catalog, public as $f$
declare
  runs text := photonvox_run_words();
  scripts constant text := '(?:page|intercept|intercept_group|disa|recordings|wakeup|eavesdrop|extension_queue|transfer2|'
                        || 'app/ring_groups/resources/scripts/call_forward)\.lua|app\.lua[ ]+[a-z_]+';
  hook constant text := '\m(?:api_(?:on|hangup|reporting|before|after)\w*|execute_on_\w*|exec_\w+|\w+_execute_\w+|\w+_exec|group_confirm_\w+)(?:\[\d*\])?\s*';
  a text := lower(app);
  v text := coalesce(data, '');
begin
  if app is not null then
    if a !~ '^[a-z0-9_]+$' then return 'an application name with unusual characters'; end if;
    if a ~ ('^' || runs || '$') and not (a = 'lua' and v ~ ('^\s*(?:' || scripts || ')(?:\s|$)')) then return a; end if;
  end if;
  if photonvox_expands(v) is not null then return photonvox_expands(v); end if;
  v := regexp_replace(v, '\mlua[ ,]+(?:' || scripts || ')(?=[\s,]|$)', 'fusionpbx_script', 'g');                 -- `api:lua,transfer2.lua ...`
  if v ~* (hook || '[= ]\s*[''"^]*' || runs || '\M') or v ~* (hook || '=\s*[''"]?\$')
     or (v ~* (hook || '=') and (v ~* ('[:,^(][''"]?' || runs || '\M') or v ~* ('\m' || runs || ':'))) then
    return 'a command when the call is answered or ends';
  end if;
  -- `set` gives a variable its value and `log` writes a line: a word like System in a name is only a word there.
  -- But the name set may not come out of a variable (`${a}_hook=lua …` after `a=api_hangup`), and no value may hold an inline command for a
  -- later action to run (`a=lua:~… inline`, then `transfer ${a}`).
  if a in ('set', 'export', 'multiset', 'unset') then
    if v ~ '^[^=]*\$' or a = 'multiset' and v ~ '\$[^=[:space:]]*=' then return 'a variable''s name made from another variable'; end if;
    if v ~* ('\m' || runs || ':[^[:space:]]') then return 'a command kept in a variable'; end if;
  end if;
  if a in ('set', 'export', 'multiset', 'unset', 'log') then return null; end if;
  if v ~* ('[:=]''?' || runs || '\M') or v ~* ('\m' || runs || ':') then return 'a command behind ' || coalesce(a, 'a dial string'); end if;
  if a in ('transfer', 'execute_extension') and v ~* '\sinline(?:\s|$)' then return 'a dial plan written into a transfer'; end if;
  return null;
end $f$;

-- One row, as JSON: the reason it is refused, or null. With the row as it was (`o`), only what changed is looked at.
create function photonvox_row_runs(tbl text, n jsonb, o jsonb) returns text language plpgsql stable set search_path = pg_catalog, public as $f$
declare
  x xml; node xml; part text; r record; why text;
begin
  if n is not distinct from o then return null; end if;
  for r in select e.key, e.value from jsonb_each_text(n) e where e.value like '%${%' and o ->> e.key is distinct from e.value loop
    why := photonvox_expands(r.value);
    if why is not null then return why; end if;
  end loop;
  -- An extension's names: FusionPBX drops a `$` from them on the way to a call, and FreeSWITCH then reads `&#36;{...}` as `${...}` and runs it (seen on
  -- staging, 2026-12-23). The `$` is taken out first, since dropping it can make a reference (`&$#36;`). PhotonVox writes neither (app/document/names.py).
  if tbl = 'v_extensions' then
    for r in select e.value from jsonb_each_text(n) e where e.key ~ 'name' and o ->> e.key is distinct from e.value loop
      if r.value ~ '[$][$\\]*[{]' or replace(r.value, '$', '') ~ '&(amp;)*#' then return 'a name the engine would run'; end if;
    end loop;
  end if;
  -- What goes into a dial string: an extension's own, a forward, a ring group's member.
  for r in select e.value from jsonb_each_text(n) e where coalesce(e.value, '') <> '' and o ->> e.key is distinct from e.value
             and (tbl = 'v_extensions' and (e.key = 'dial_string' or e.key like 'forward\_%\_destination') or tbl = 'v_ring_groups' and e.key = 'ring_group_forward_destination'
                  or tbl = 'v_ring_group_destinations' and e.key = 'destination_number') loop
    why := photonvox_runs(null, r.value);
    if why is not null then return why; end if;
  end loop;
  -- What a row names as an application and its data.
  for r in select c.app, c.data from (values
               ('v_dialplan_details', case when n ->> 'dialplan_detail_tag' in ('action', 'anti-action') then coalesce(n ->> 'dialplan_detail_type', '-') end, n ->> 'dialplan_detail_data'),
               ('v_ivr_menus', n ->> 'ivr_menu_exit_app', n ->> 'ivr_menu_exit_data'),
               ('v_ivr_menu_options', case when n ->> 'ivr_menu_option_action' ~* '^\s*menu-exec' then coalesce(substring(n ->> 'ivr_menu_option_param' from '^\s*(\S+)'), '') end,
                                      substring(n ->> 'ivr_menu_option_param' from '^\s*\S+\s+(.*)$')),
               ('v_ring_groups', n ->> 'ring_group_timeout_app', n ->> 'ring_group_timeout_data'),
               ('v_destinations', n ->> 'destination_app', n ->> 'destination_data')) as c (t, app, data)
           where c.t = tbl and c.app <> '' loop
    why := photonvox_runs(r.app, r.data);
    if why is not null then return why; end if;
  end loop;
  if tbl = 'v_destinations' and coalesce(n ->> 'destination_actions', '') <> '' then
    for r in select e ->> 'destination_app' as app, e ->> 'destination_data' as data from jsonb_array_elements((n ->> 'destination_actions')::jsonb) e loop
      why := case when r.app <> '' then photonvox_runs(r.app, r.data) end;
      if why is not null then return why; end if;
    end loop;
  end if;
  if tbl = 'v_dialplans' and coalesce(n ->> 'dialplan_xml', '') <> '' and o ->> 'dialplan_xml' is distinct from n ->> 'dialplan_xml' then
    if n ->> 'dialplan_xml' ~ '<[!?]' then return 'a comment, CDATA or a DTD in the dial plan''s XML'; end if;
    begin x := xmlparse(document n ->> 'dialplan_xml'); exception when others then return 'dial plan XML that is not well formed'; end;
    if xpath_exists('//*[not(self::extension or self::condition or self::regex or self::action or self::anti-action)]', x) then
      return 'an element dial plans don''t have';
    end if;
    foreach part in array (xpath('//@*', x))::text[] loop                                                          -- entities read: `$&#123;system ...}` too
      why := photonvox_expands(part);
      if why is not null then return why; end if;
    end loop;
    foreach node in array xpath('//action | //anti-action', x) loop
      why := photonvox_runs(coalesce((xpath('/*/@application', node))[1]::text, ''), (xpath('/*/@data', node))[1]::text);
      if why is not null then return why; end if;
    end loop;
  end if;
  return null;
end $f$;

create function photonvox_no_commands() returns trigger language plpgsql set search_path = pg_catalog, public as $f$
declare why text;
begin
  if current_user = 'photonvox_rw' then
    why := photonvox_row_runs(tg_table_name, to_jsonb(new), case when tg_op = 'UPDATE' then to_jsonb(old) end);
    if why is not null then raise exception 'photonvox_rw may not write this into %: % (engine/live/gate-rw-commands.sql)', tg_table_name, why; end if;
  end if;
  return new;
end $f$;

do $$
declare t text;
begin
  foreach t in array array['v_extensions', 'v_voicemails', 'v_destinations', 'v_ivr_menus', 'v_ivr_menu_options', 'v_ring_groups',
                           'v_ring_group_destinations', 'v_dialplans', 'v_dialplan_details'] loop
    execute format('create trigger photonvox_no_commands before insert or update on %I for each row execute function photonvox_no_commands()', t);
  end loop;
end $$;
