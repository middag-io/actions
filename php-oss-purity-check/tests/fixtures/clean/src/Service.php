<?php

namespace Acme\Clean;

use Psr\Log\LoggerInterface;

final class Service
{
    public function __construct(private LoggerInterface $logger)
    {
    }
}
