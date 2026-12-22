delete from v_sip_profile_settings where sip_profile_setting_name = 'enable-chat' and sip_profile_setting_description like 'Photon: SIP text messages off%';
select 'enable-chat rows left', count(*) from v_sip_profile_settings where sip_profile_setting_name = 'enable-chat';
