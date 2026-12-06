<?php

declare(strict_types=1);

namespace Example\PurityRed;

use ExampleVendor\Unlisted\Client;
use Host\Api\Context;

final class Leak
{
    public function __construct(private Client $client, private Context $context)
    {
    }
}
