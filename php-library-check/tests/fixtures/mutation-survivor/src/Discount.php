<?php

declare(strict_types=1);

namespace Example\MutationSurvivor;

final class Discount
{
    /**
     * Orders of 100 or more get 10 percent off.
     */
    public static function apply(int $total): int
    {
        if ($total >= 100) {
            return intdiv($total * 90, 100);
        }

        return $total;
    }
}
