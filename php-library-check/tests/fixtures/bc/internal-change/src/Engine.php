<?php

declare(strict_types=1);

namespace Fixture\Bc;

/**
 * Wiring detail, not part of the contract.
 *
 * @internal
 */
final class Engine
{
    public function run(string $mode): int
    {
        return 1;
    }
}
