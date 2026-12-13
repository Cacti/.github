<?php
/*
 +-------------------------------------------------------------------------+
 | Copyright (C) 2004-2026 The Cacti Group                                 |
 +-------------------------------------------------------------------------+
*/

/**
 * Called from setup.php's uninstall hook.
 */
function intropage_drop_database(): void {
	db_execute("DELETE FROM settings WHERE name LIKE 'intropage_%'");
	db_execute('DROP TABLE IF EXISTS plugin_intropage_panel_data');
	db_execute('DROP TABLE IF EXISTS plugin_intropage_panel_render_cache');
}

function intropage_create_panel_data(): void {
	db_execute('CREATE TABLE IF NOT EXISTS plugin_intropage_panel_data (
		id int(11) unsigned NOT NULL auto_increment,
		PRIMARY KEY (id)) ENGINE=InnoDB');
}

function intropage_create_render_cache(): void {
	db_execute('CREATE TABLE IF NOT EXISTS plugin_intropage_panel_render_cache (
		panel_id int(11) unsigned NOT NULL,
		height varchar(10) NOT NULL,
		data mediumtext,
		PRIMARY KEY (panel_id, height)) ENGINE=InnoDB');
}
