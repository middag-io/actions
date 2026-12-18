<?php
/**
 * Reads the schema from https://docs.vendor-one.com/schema and posts to
 * https://api.vendor-two.org/hook. Writes to admin@example.org on failure.
 *
 * A single label such as http://cache and a private address such as
 * http://10.0.0.5:8080 are fine, and so is http://198.51.100.9/probe.
 */
$site = 'https://lms.example.org';
