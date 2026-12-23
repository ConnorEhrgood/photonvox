begin;
insert into v_sip_profile_settings (sip_profile_setting_uuid, sip_profile_uuid, sip_profile_setting_name, sip_profile_setting_value, sip_profile_setting_enabled, sip_profile_setting_description, insert_date)
select gen_random_uuid(), p.sip_profile_uuid, 'enable-chat', 'false', true, 'Photon: SIP text messages off (GHSA-mg63-h38w-8p9p)', now()
from v_sip_profiles p
where not exists (select 1 from v_sip_profile_settings s where s.sip_profile_uuid = p.sip_profile_uuid and s.sip_profile_setting_name = 'enable-chat');
select p.sip_profile_name, s.sip_profile_setting_name, s.sip_profile_setting_value, s.sip_profile_setting_enabled from v_sip_profiles p left join v_sip_profile_settings s on s.sip_profile_uuid = p.sip_profile_uuid and s.sip_profile_setting_name = 'enable-chat' order by 1;
commit;
