#!/bin/bash
# Harmless DTD check: one small entity in a throwaway answer for translate.conf (module not loaded), read through the engine's own XML lookup.
F=/var/cache/fusionpbx/configuration.translate.conf
[ -e $F ] && { echo "$F already exists: not touched"; exit 1; }
[ "$(fs_cli -x 'module_exists mod_translate')" = false ] || { echo "mod_translate is loaded: not touched"; exit 1; }
trap 'rm -f $F' EXIT
cat > $F <<'X'
<?xml version="1.0" encoding="UTF-8" standalone="no"?>
<!DOCTYPE document [<!ENTITY voxtest "expanded">]>
<document type="freeswitch/xml"><section name="configuration"><configuration name="translate.conf" description="entity: &voxtest;"><profiles/></configuration></section></document>
X
chown www-data:www-data $F
echo "xml_disable_dtd = [$(fs_cli -x 'global_getvar xml_disable_dtd')]"
fs_cli -x 'xml_locate configuration configuration name translate.conf'
