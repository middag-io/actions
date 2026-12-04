<?php

namespace Acme\FqnAndGroups;

use Psr\Log\{LoggerInterface, LogLevel};
use Acme\Licensing\{License, Plan as LicensePlan};
// use Acme\Core\InComment;
/* \Acme\Core\InBlock */

final class Mixed
{
    public function kernel(): string
    {
        $a = \Psr\Log\LogLevel::INFO;
        $b = \Acme\DevTools\Runner::class;
        $c = 'Sub\Relative';
        return \Acme\FqnAndGroups\Other::class . $a . $b . $c;
    }
}
