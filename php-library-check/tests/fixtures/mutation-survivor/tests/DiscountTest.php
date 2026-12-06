<?php

declare(strict_types=1);

namespace Example\MutationSurvivor\Tests;

use Example\MutationSurvivor\Discount;
use PHPUnit\Framework\TestCase;

/**
 * Covers every line of Discount with weak assertions: it never checks the
 * boundary of 100 nor the discounted amount, so mutants of the comparison
 * and of the arithmetic survive and the covered MSI stays below 80.
 */
final class DiscountTest extends TestCase
{
    public function testLargeOrderGetsTheDiscount(): void
    {
        self::assertLessThan(200, Discount::apply(200));
    }

    public function testSmallOrderPaysTheFullPrice(): void
    {
        self::assertSame(50, Discount::apply(50));
    }
}
