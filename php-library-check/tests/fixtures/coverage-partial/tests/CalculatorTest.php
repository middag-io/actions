<?php

declare(strict_types=1);

namespace Example\CoveragePartial\Tests;

use Example\CoveragePartial\Calculator;
use PHPUnit\Framework\TestCase;

/**
 * Covers add() only. subtract() stays uncovered on purpose, so the fixture
 * has a known line coverage of 50 percent.
 */
final class CalculatorTest extends TestCase
{
    public function testAddSumsTheTwoNumbers(): void
    {
        self::assertSame(7, Calculator::add(3, 4));
    }
}
