delete from v_vars where var_name = 'xml_disable_dtd' and var_category = 'Security';
select 'xml_disable_dtd rows left', count(*) from v_vars where var_name = 'xml_disable_dtd';
