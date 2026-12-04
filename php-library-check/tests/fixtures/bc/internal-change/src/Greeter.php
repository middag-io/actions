<?php

declare(strict_types=1);

namespace Fixture\Bc;

/**
 * Public contract of the library.
 *
 * @api
 */
final class Greeter
{
    public function greet(string $name): string
    {
        return 'Hello, ' . $name;
    }

    public function shout(string $name): string
    {
        return strtoupper($this->greet($name));
    }
}
