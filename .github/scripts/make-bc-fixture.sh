#!/usr/bin/env bash
# Builds the backward-compatibility red fixture of php-library-check: a git
# repository whose stable tag holds the baseline tree and whose HEAD removes
# an @api symbol. The BC check needs the library at the top level of its own
# repository, so the fixture is a repository of its own, built inside the
# workspace from the trees that the unit tests already use.
#
# Internal tooling of this repository: _ci.yml calls it, and the job that
# follows proves that the check fails in block mode against that stable tag.
#
# Usage: make-bc-fixture.sh <directory> [tag]
set -euo pipefail

target=${1:?usage: make-bc-fixture.sh <directory> [tag]}
tag=${2:-v1.0.0}

here=$(cd -- "$(dirname -- "$0")" && pwd)
fixtures="$here/../../php-library-check/tests/fixtures/bc"

if [ ! -d "$fixtures/baseline" ] || [ ! -d "$fixtures/api-break" ]; then
  echo "make-bc-fixture: the baseline and api-break fixtures were not found under $fixtures" >&2
  exit 1
fi

rm -rf -- "$target"
mkdir -p -- "$target"

commit() {
  git -C "$target" -c user.email=ci@example.invalid -c user.name=CI "$@"
}

cp -R -- "$fixtures/baseline/." "$target/"
git -C "$target" init -q -b main
commit add -A
commit commit -q -m "baseline"
git -C "$target" tag "$tag"

# The break: the api-break tree drops an @api symbol that the tag published.
rm -rf -- "${target:?}/src"
cp -R -- "$fixtures/api-break/." "$target/"
commit add -A
commit commit -q -m "remove an @api symbol"

echo "make-bc-fixture: built $target with the stable baseline $tag and an @api break at HEAD"
