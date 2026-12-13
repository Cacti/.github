<?php
/*
 +-------------------------------------------------------------------------+
 | Copyright (C) 2004-2026 The Cacti Group                                 |
 |                                                                         |
 | This program is free software; you can redistribute it and/or           |
 | modify it under the terms of the GNU General Public License             |
 | as published by the Free Software Foundation; either version 2          |
 | of the License, or (at your option) any later version.                  |
 +-------------------------------------------------------------------------+
*/

/*
 * Usage: php plugin_install_smoke.php <cacti directory> <plugin directory name>
 *
 * Installs and enables one plugin through Cacti's own plugin API, as the
 * Plugins page does, and exits 1 with the reason when Cacti refuses the
 * plugin or the plugin is not left installed and enabled. Uses only
 * functions that every Cacti 1.2.x release has (cli/plugin_manage.php first
 * shipped in 1.2.21), so the oldest declared compat release can be tested.
 */

if (PHP_SAPI !== 'cli' || $argc !== 3 || !preg_match('/^[A-Za-z0-9_-]+$/', $argv[2])) {
	fwrite(STDERR, "usage: plugin_install_smoke.php <cacti directory> <plugin>\n");
	exit(2);
}

$plugin = $argv[2];
chdir($argv[1]);
require './include/cli_check.php';

$base = "Cacti " . CACTI_VERSION . ' on PHP ' . PHP_VERSION;
$info = plugin_load_info_file($config['base_path'] . "/plugins/$plugin/INFO");

if ($info === false) {
	fwrite(STDERR, "$base cannot read plugins/$plugin/INFO\n");
	exit(1);
}

// plugin_load_info_defaults(): -1 is an incompatible compat, -2 a directory
// that does not match the INFO name, -3 a directory name with a space.
if (isset($info['status']) && $info['status'] < 0) {
	$reasons = [-1 => 'INFO compat ' . ($info['compat'] ?? '(missing)') . ' excludes it', -2 => 'the directory does not match the INFO name', -3 => 'the directory name has a space'];
	fwrite(STDERR, "$base refuses the plugin: " . ($reasons[$info['status']] ?? 'status ' . $info['status']) . "\n");
	exit(1);
}

$message = '';
if (function_exists('api_plugin_can_install') && !api_plugin_can_install($plugin, $message)) {
	fwrite(STDERR, "$base refuses to install the plugin: " . strip_tags((string) $message) . "\n");
	exit(1);
}

api_plugin_install($plugin);

if (!api_plugin_installed($plugin)) {
	fwrite(STDERR, "$base did not install the plugin; its install function returned false or failed\n");
	exit(1);
}

api_plugin_enable($plugin);

$status = db_fetch_cell_prepared('SELECT status FROM plugin_config WHERE directory = ?', [$plugin]);

if ((int) $status !== 1) {
	fwrite(STDERR, "$base left the plugin with status $status instead of enabled (1)\n");
	exit(1);
}

print "$plugin " . ($info['version'] ?? '') . " installed and enabled on $base\n";
