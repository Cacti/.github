<?php
/*
 +-------------------------------------------------------------------------+
 | Copyright (C) 2004-2026 The Cacti Group                                 |
 +-------------------------------------------------------------------------+
*/

function plugin_topx_install() {
	api_plugin_register_hook('topx', 'config_arrays', 'topx_config_arrays', 'setup.php');
}

