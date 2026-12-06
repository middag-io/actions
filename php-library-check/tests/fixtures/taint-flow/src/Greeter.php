<?php

declare(strict_types=1);

namespace Example\TaintFlow;

final class Greeter
{
    /**
     * Echoes a query parameter without escaping it: a known taint flow
     * (TaintedHtml) that the taint analysis must report.
     */
    public static function greet(): void
    {
        $name = $_GET['name'] ?? 'world';
        echo '<p>Hello ' . $name . '</p>';
    }
}
