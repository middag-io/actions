<?php

namespace Acme\ImportsLockOnly;

use Acme\Framework\Kernel;
use Psr\Container\ContainerInterface;
use Psr\Log\LoggerInterface;

// psr/container is in the lock only, through acme-io/framework: allowed at
// runtime, not importable once allowed-imports is set.
final class Service
{
    public function __construct(
        private readonly Kernel $kernel,
        private readonly ContainerInterface $container,
        private readonly LoggerInterface $logger,
    ) {
    }

    public function name(): string
    {
        return \Acme\ImportsLockOnly\Service::class;
    }
}
