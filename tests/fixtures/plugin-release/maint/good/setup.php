<?php
/*
 +-------------------------------------------------------------------------+
 | Copyright (C) 2004-2026 The Cacti Group                                 |
 +-------------------------------------------------------------------------+
*/

function plugin_maint_install() {
	api_plugin_register_hook('maint', 'config_arrays', 'maint_config_arrays', 'setup.php');
}

/**
 * Cacti checks this hook before enabling the plugin's runtime hooks.
 */
function plugin_maint_check_config() {
	return PHP_VERSION_ID >= 80000;
}

