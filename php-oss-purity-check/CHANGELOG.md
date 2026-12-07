# Changelog

## [1.1.0](https://github.com/middag-io/actions/compare/php-oss-purity-check-v1.0.1...php-oss-purity-check-v1.1.0) (2026-12-07)


### Features

* **php-oss-purity-check:** allowed-imports input that narrows the importable packages to the direct ones ([467fc32](https://github.com/middag-io/actions/commit/467fc32b6306aec492054b61809ed2b259caccc3))

## [1.0.1](https://github.com/middag-io/actions/compare/php-oss-purity-check-v1.0.0...php-oss-purity-check-v1.0.1) (2026-12-06)


### Bug Fixes

* **php-oss-purity-check:** refuse an allowed-namespaces entry that starts with a wildcard ([9abf15f](https://github.com/middag-io/actions/commit/9abf15f4eea01292889a44ebb9a6f56435e04824))
* **php-oss-purity-check:** refuse an allowed-namespaces entry that starts with a wildcard ([853e106](https://github.com/middag-io/actions/commit/853e10646ce409e7bb21e3a6f1e493db4f47ab6b))

## 1.0.0 (2026-12-04)


### Features

* family gates for PHP libraries (BC report, OSS purity, release-tag guards, library CI workflow) ([7f1ae38](https://github.com/middag-io/actions/commit/7f1ae3867a9ddbb1728d52b51fc03e82a5dfb89f))
* **php-oss-purity-check:** add a check that an open-source PHP package depends on no forbidden package ([44cebab](https://github.com/middag-io/actions/commit/44cebab8c09de6a82cbc3f7e39ede4c19341f7e7))
* **php-oss-purity-check:** allowed-namespaces input for host APIs that are not Composer packages ([a0bd5e3](https://github.com/middag-io/actions/commit/a0bd5e3393682859ff9b7c643014fc8596320b7b))
* **php-oss-purity-check:** allowlist check with allowed-packages replaces the forbidden-* lists ([fd2ec2e](https://github.com/middag-io/actions/commit/fd2ec2e48c6226390db0a89569808d27cbc0da8b))


### Bug Fixes

* **php-oss-purity-check:** name the workflow opt-out when every forbidden list is empty ([b40dbfb](https://github.com/middag-io/actions/commit/b40dbfbafbd02201ae430b230002e7c43326f65f))
* **php-oss-purity-check:** read PHP as code only, not strings, heredocs, comments or inline HTML ([f28dbc0](https://github.com/middag-io/actions/commit/f28dbc04c2954ddf82372fb8e72e5eddc7ecaf60))
* **php-oss-purity-check:** scan only run: values in workflows, not with: inputs or comments ([04e8d08](https://github.com/middag-io/actions/commit/04e8d088486167241a528570a84594ed6a080953))
* **php-oss-purity-check:** scan PHP code only, not strings, heredocs or comments ([6f21344](https://github.com/middag-io/actions/commit/6f213441a3060b3701cdb8d7c791fe4bc0a53784))


### Miscellaneous Chores

* release 1.0.0 of each new component ([58b1982](https://github.com/middag-io/actions/commit/58b198243b0726ffd3fcc345b8e78fdcec3b5802))
