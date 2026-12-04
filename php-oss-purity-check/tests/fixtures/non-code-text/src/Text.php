<html>use Acme\Other\InHtml; \Acme\Other\InHtml::f()</html>
<?php

namespace Acme\NonCodeText;

use Psr\Log\LoggerInterface;

// use Acme\Other\InLineComment; \Acme\Other\InLineComment::f()
# use Acme\Other\InHashComment; \Acme\Other\InHashComment::f()
/* use Acme\Other\InBlock;
   \Acme\Other\InBlock::f() */

final class Text
{
    public function all(string $input): array
    {
        $single = 'use Acme\Other\InSingle; \Acme\Other\InSingle::f() \'\Acme\Other\Escaped\'';
        $double = "\Acme\Other\InDouble::f() \"\Acme\Other\Escaped\" // not a comment";
        $heredoc = <<<TEXT
            use Acme\Other\InHeredoc;
            \Acme\Other\InHeredoc::f() ' " /* not a comment
            TEXT;
        $quoted = <<<"TEXT"
        \Acme\Other\InQuotedHeredoc::f()
        TEXT;
        $nowdoc = <<<'RAW'
        \Acme\Other\InNowdoc::f() TEXT
        RAW;
        $regex = preg_replace('/[\x00-\x20\x7F]+/', ' ', $input);
        $url = 'http://example.test/\Acme\Other\InUrl'; // trailing \Acme\Other\InTrailing
        return [$single, $double, $heredoc, $quoted, $nowdoc, $regex, $url, \Psr\Log\LogLevel::INFO];
    }
}
?>
trailing html \Acme\Other\InTrailingHtml
