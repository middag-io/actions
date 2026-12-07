<?php

declare(strict_types=1);

namespace Fixture\Stubs;

/**
 * A task of the host, part of the contract.
 *
 * @api
 */
final class Job extends \Host\Task
{
    public function execute(): void {}

    public function label(): string
    {
        return 'job';
    }
}
