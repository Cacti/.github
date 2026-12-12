<?php
/*
 * function commented_out($a) {}
 */
function cacti_log(mixed $string, bool $output = false, string $environ = 'CMDPHP', mixed $level = '') : bool {
	$sql = "function in_a_string(\$x)";
	return true;
}

if (!function_exists('stats_standard_deviation')) {
	function stats_standard_deviation(array $items, bool $sample = false) : mixed {
		return 0;
	}
}

function &by_reference_return(&$value, int ...$rest) {
	$closure = function ($x) use ($value) { return $x; };
	$arrow   = fn($y) => $y;

	return $value;
}

function nested_defaults($a = array(1, 2), $b = ['x' => [3, 4]], $c = null) {
	$text = <<<EOT
function in_heredoc(\$z) {
EOT;
}

class Device {
	public function method_not_global($id) {
		if ($id) {
			return Device::class;
		}
	}
}

enum Status: string {
	case Up = 'up';

	public function label(): string {
		return 'x';
	}
}

function after_class_and_enum($enum) {
	$enum = 1;
}

function form_text_box(string $form_name, mixed $prev_val, mixed $default_val, int $max_length, int $size = 30) : void {
}
