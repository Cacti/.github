<?php
/*
 +-------------------------------------------------------------------------+
 | Copyright (C) 2004-2026 The Cacti Group                                 |
 +-------------------------------------------------------------------------+
*/

function plugin_wmi_install() {
	api_plugin_register_hook('wmi', 'config_arrays', 'wmi_config_arrays', 'setup.php');
}

/**
 * Cacti checks this hook before enabling the plugin's runtime hooks.
 */
function plugin_wmi_check_config() {
	return PHP_VERSION_ID >= 80200;
}

