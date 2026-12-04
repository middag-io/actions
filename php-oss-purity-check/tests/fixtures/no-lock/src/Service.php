<?php

namespace Acme\NoLock;

use Psr\Log\LoggerInterface;
use Random\Randomizer;

final class Service
{
    public function __construct(private LoggerInterface $logger, private Randomizer $random)
    {
    }

    public function now(): \DateTimeImmutable
    {
        return new \DateTimeImmutable();
    }
}
