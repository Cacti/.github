<?php
/*
 +-------------------------------------------------------------------------+
 | Copyright (C) 2004-2026 The Cacti Group                                 |
 +-------------------------------------------------------------------------+
*/

function plugin_restapi_install() {
	api_plugin_register_hook('restapi', 'config_arrays', 'restapi_config_arrays', 'setup.php');
}

/**
 * Cacti checks this hook before enabling the plugin's runtime hooks.
 */
function plugin_restapi_check_config() {
	return PHP_VERSION_ID >= 80100;
}

