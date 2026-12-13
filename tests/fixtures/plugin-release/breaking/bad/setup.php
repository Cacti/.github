<?php
/*
 +-------------------------------------------------------------------------+
 | Copyright (C) 2004-2026 The Cacti Group                                 |
 +-------------------------------------------------------------------------+
*/

function plugin_weathermap_install() {
	api_plugin_register_hook('weathermap', 'config_settings', 'weathermap_config_settings', 'setup.php');
	api_plugin_register_realm('weathermap', 'weathermap-cacti-plugin.php', 'Plugin -> Weathermap: View', 1);
}

function plugin_weathermap_uninstall() {
	db_execute('DROP TABLE IF EXISTS weathermap_maps');
}

function weathermap_config_settings() {
	global $settings;

	$settings['misc'] += array(
		'weathermap_header' => array(
			'friendly_name' => __('Network Weathermap', 'weathermap'),
			'method' => 'spacer',
		),
		'weathermap_pagestyle' => array(
			'friendly_name' => __('Page style', 'weathermap'),
			'description' => __('How to display multiple maps.', 'weathermap'),
			'method' => 'drop_array',
			'array' => array(0 => 'Thumbnail Overview', 1 => 'Full Images'),
			'default' => 0
		),
	);
}

function weathermap_check_upgrade() {
	if (db_column_exists('weathermap_maps', 'thumb_width')) {
		db_execute('ALTER TABLE weathermap_maps DROP COLUMN thumb_width');
	}
}
