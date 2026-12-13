<?php
/*
 +-------------------------------------------------------------------------+
 | Copyright (C) 2004-2026 The Cacti Group                                 |
 +-------------------------------------------------------------------------+
*/

function plugin_npc_install() {
	api_plugin_register_hook('npc', 'config_arrays', 'npc_config_arrays', 'setup.php');
}

