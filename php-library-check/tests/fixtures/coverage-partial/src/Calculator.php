<?php

declare(strict_types=1);

namespace Example\CoveragePartial;

/**
 * Two one-line methods, so the line coverage of this fixture is known: the
 * test suite runs add() and never runs subtract(), which makes one covered
 * line out of two, that is 50 percent. The coverage job of php-library-ci
 * passes against a floor below that value and fails against one above it.
 */
final class Calculator
{
    public static function add(int $left, int $right): int
    {
        return $left + $right;
    }

    public static function subtract(int $left, int $right): int
    {
        return $left - $right;
    }
}
