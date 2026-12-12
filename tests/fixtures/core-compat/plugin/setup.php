<?php
function plugin_example_install() {
	api_plugin_register_hook('example', 'poller_bottom', 'example_poller_bottom', 'setup.php');
}

function example_poller_bottom() {
	$output = array();
	cacti_exec('/bin/true', array(), $output);
	cacti_exec('/bin/true', array(), $output, 30);
	cacti_exec('/bin/true', array(), $output, 'host', 30, 'extra');
	$x->cacti_exec('/bin/true');
	Example::cacti_exec('/bin/true');
	// cacti_exec('/bin/commented');
	cacti_log('ok');
	strlen('builtin');
	cacti_exec(
		'/bin/multiline',
		array()
	);
}
