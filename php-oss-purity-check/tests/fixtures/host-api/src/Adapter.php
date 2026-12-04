<?php

namespace Acme\HostApi;

use Host\Api\Thing;
use host_privacy\local\Provider;
use function Host\Api\helper;

final class Adapter
{
    public function all(): string
    {
        return \Host\Api\Output\Writer::render() . \host_privacy\Other::class . \Acme\Elsewhere\X::class . \HostGlobal::f();
    }
}
