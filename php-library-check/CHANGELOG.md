# Changelog

## [1.7.0](https://github.com/middag-io/actions/compare/php-library-check-v1.6.0...php-library-check-v1.7.0) (2026-12-05)


### Features

* **php-library-check:** expose audit-blocking-severities in the php-library-ci workflow ([fab24f4](https://github.com/middag-io/actions/commit/fab24f4ded9ca9183ba0cb7ad8bdafc916653dfe))

## [1.6.0](https://github.com/middag-io/actions/compare/php-library-check-v1.5.0...php-library-check-v1.6.0) (2026-12-04)


### Features

* family gates for PHP libraries (BC report, OSS purity, release-tag guards, library CI workflow) ([7f1ae38](https://github.com/middag-io/actions/commit/7f1ae3867a9ddbb1728d52b51fc03e82a5dfb89f))
* **php-library-check:** add an optional [@api](https://github.com/api) backward-compatibility check ([afeb577](https://github.com/middag-io/actions/commit/afeb577b46af25c89817af0c610dedb50d3fc8c9))
* **php-library-check:** add the php-library-ci family CI pipeline workflow ([51a52c6](https://github.com/middag-io/actions/commit/51a52c6edbb2580fb49745e4fc3dbc302554b944))
* **php-library-check:** move the plan and gate logic of php-library-ci into a tested action ([c959bf4](https://github.com/middag-io/actions/commit/c959bf4c5d51e9f30fcd6b5adde212658f35279e))
* **php-oss-purity-check:** allowlist check with allowed-packages replaces the forbidden-* lists ([fd2ec2e](https://github.com/middag-io/actions/commit/fd2ec2e48c6226390db0a89569808d27cbc0da8b))


### Bug Fixes

* **php-library-check:** after a stable release, the BC baseline is the highest stable tag of its major ([0984c54](https://github.com/middag-io/actions/commit/0984c54733e0019ce2e96c116160ff6e77e77be6))
* **php-library-check:** pick the BC baseline by semver precedence and scan sources in linear time ([b6b0343](https://github.com/middag-io/actions/commit/b6b03435bf343faf47bc76f9bcd17f8d1f3472c9))
* **php-library-check:** run purity by default, skip heavy jobs on docs-only pull requests ([f15e19c](https://github.com/middag-io/actions/commit/f15e19c8c0e7af463895de21d516310f5cd69b70))

## [1.5.0](https://github.com/middag-io/actions/compare/php-library-check-v1.4.1...php-library-check-v1.5.0) (2026-12-01)


### Features

* **php-library-check:** pass update-with and accept a minor in expect-majors ([99f652c](https://github.com/middag-io/actions/commit/99f652cf9c01d0d381dddf1a58ad54b230d9b655))

## [1.4.1](https://github.com/middag-io/actions/compare/php-library-check-v1.4.0...php-library-check-v1.4.1) (2026-11-25)


### Bug Fixes

* **php-library-check:** renew the Composer cache key without a lock file ([eaa82f7](https://github.com/middag-io/actions/commit/eaa82f7cb19c923d6e3b90379a27f2eaebcdabef))

## [1.4.0](https://github.com/middag-io/actions/compare/php-library-check-v1.3.0...php-library-check-v1.4.0) (2026-11-23)


### Features

* **php-composer-setup:** add the lowest dependency versions mode ([d0faf70](https://github.com/middag-io/actions/commit/d0faf70ca3ff6d1687ba30546456985849097883))

### Consumer impact

* Additive: the new lowest dependency versions mode of php-composer-setup is available. It is off by default, so existing callers are unaffected.

## [1.3.0](https://github.com/middag-io/actions/compare/php-library-check-v1.2.0...php-library-check-v1.3.0) (2026-11-17)


### Features

* add a runner input to every reusable workflow ([9bff40f](https://github.com/middag-io/actions/commit/9bff40f1d93a2e5d673ba0edb3bc875a8d880c78))

## [1.2.0](https://github.com/middag-io/actions/compare/php-library-check-v1.1.0...php-library-check-v1.2.0) (2026-11-16)


### Features

* **php-library-check:** default php-versions to 8.3, 8.4 and 8.5 ([37e8de9](https://github.com/middag-io/actions/commit/37e8de93612c2d665b1a66f5c68898240e5c7394))

## [1.1.0](https://github.com/middag-io/actions/compare/php-library-check-v1.0.0...php-library-check-v1.1.0) (2026-11-16)


### Features

* **php-library-check:** cache the PHPStan, Rector and PHP-CS-Fixer results ([7c48b4b](https://github.com/middag-io/actions/commit/7c48b4b7f0757557c296bc8f406bdab247708f42))
* **php-library-check:** check the highest dependency versions ([3025326](https://github.com/middag-io/actions/commit/30253262511e163982c0a07acee5a82fd2ee3eb9))


### Bug Fixes

* **php-library-check:** key the tool caches by the installed dependencies ([e64894b](https://github.com/middag-io/actions/commit/e64894bd1124c4a59188dab7a68b625978032ff8))
* **php-library-check:** match expect-majors items in linear time ([d7bca3b](https://github.com/middag-io/actions/commit/d7bca3be80a9efb16d9a966dd39c471a020fffc4))
* **php-library-check:** restore tool caches only with the same Composer and tool files ([56e0bf4](https://github.com/middag-io/actions/commit/56e0bf4e5cc116676d203f765d179ecc26202981))

## 1.0.0 (2026-11-05)


### Features

* **php-library-check:** add composite action and reusable workflow ([670a2e7](https://github.com/middag-io/actions/commit/670a2e7d4ca91941e95f91a85e39c713f48c9a10))


### Miscellaneous Chores

* release 1.0.0 of each new component ([58b1982](https://github.com/middag-io/actions/commit/58b198243b0726ffd3fcc345b8e78fdcec3b5802))
