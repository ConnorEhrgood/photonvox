begin;
insert into v_vars (var_uuid, var_category, var_name, var_value, var_command, var_hostname, var_enabled, var_description, insert_date)
select gen_random_uuid(), 'Security', 'xml_disable_dtd', 'true', 'set', null, true, 'Photon: ignore DTD entity and attribute declarations in XML (GHSA-f73w)', now()
where not exists (select 1 from v_vars where var_name = 'xml_disable_dtd');
select var_category, var_name, var_value, var_command, var_enabled from v_vars where var_category = 'Security' order by var_name;
commit;
