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
}

function intropage_create_panel_data(): void {
	db_execute('CREATE TABLE IF NOT EXISTS plugin_intropage_panel_data (
		id int(11) unsigned NOT NULL auto_increment,
		PRIMARY KEY (id)) ENGINE=InnoDB');
}
