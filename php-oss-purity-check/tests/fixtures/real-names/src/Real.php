<?php

namespace Acme\RealNames;

use Acme\Other\Imported;
use function Acme\OtherFn\helper;

#[\Acme\Other\Attr]
final class Real
{
    public function all(): string
    {
        $text = 'a string first \' then code';
        $text .= <<<TEXT
        \Acme\Other\InHeredoc::f()
        TEXT;
        return \Acme\Other\Fqn::f() . $text;
    }
}
