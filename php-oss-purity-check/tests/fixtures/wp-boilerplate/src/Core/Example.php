<?php

declare(strict_types=1);

namespace Acme\WpBoilerplate\Core;

use Acme\Framework\Kernel;

final class Example
{
    public function kernel(): string
    {
        return Kernel::class;
    }
}
