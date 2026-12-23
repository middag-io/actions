# Changelog

## [1.14.0](https://github.com/middag-io/actions/compare/php-library-check-v1.13.0...php-library-check-v1.14.0) (2026-12-23)


### Features

* **php-library-check:** tell a tool error of the BC check from a break ([20fea6e](https://github.com/middag-io/actions/commit/20fea6e2656ee091cc2ed7adcddafc16b8b6713f))

## [1.13.0](https://github.com/middag-io/actions/compare/php-library-check-v1.12.1...php-library-check-v1.13.0) (2026-12-17)


### Features

* **php-library-check:** coverage ratchet and a BC check that can fail the required check ([04dddd3](https://github.com/middag-io/actions/commit/04dddd316cc3d126aad736708075f1f7974977e8))
* **php-library-check:** gate the CI workflow on coverage and on a blocking BC check ([129d303](https://github.com/middag-io/actions/commit/129d303b79f531c0b76c266f57ea9879eb02fd44))
* **php-library-check:** measure the line coverage against a floor ([83eb9c1](https://github.com/middag-io/actions/commit/83eb9c144c20ca3941459808deebd00ebd9d449c))
* **php-library-check:** publish the BC mode before the tool runs ([51aaa67](https://github.com/middag-io/actions/commit/51aaa67ba5dfae470d25469fe61aa1539b91b672))

## [1.12.1](https://github.com/middag-io/actions/compare/php-library-check-v1.12.0...php-library-check-v1.12.1) (2026-12-13)


### Bug Fixes

* **php-library-check:** ignore the psl temporary-file advisory in the roave project ([d9955a6](https://github.com/middag-io/actions/commit/d9955a65a5821a85f7a33b55764932e8b7c2f04e))

## [1.12.0](https://github.com/middag-io/actions/compare/php-library-check-v1.11.0...php-library-check-v1.12.0) (2026-12-07)


### Features

* **php-library-check:** bc-extra-classmap input that lets the BC check locate class stubs without autoload rules ([085c5f1](https://github.com/middag-io/actions/commit/085c5f14f2dbc68b8bac9cc69d046975d4fc6335))


### Bug Fixes

* **php-library-check:** match package names in linear time, ask Composer for its home and keep the stub copies not canonical ([48f971d](https://github.com/middag-io/actions/commit/48f971d92b0c86ae1faad5ca38111909fd0fd044))

## [1.11.0](https://github.com/middag-io/actions/compare/php-library-check-v1.10.0...php-library-check-v1.11.0) (2026-12-07)


### Features

* **php-library-check:** install the require-dev dependencies of each side for the BC check ([af3a46a](https://github.com/middag-io/actions/commit/af3a46a4c1d6a50b59e879b0f99b17bb54f96c9c))

## [1.10.0](https://github.com/middag-io/actions/compare/php-library-check-v1.9.0...php-library-check-v1.10.0) (2026-12-07)


### Features

* **php-library-check:** pass allowed-imports to the purity jobs of php-library-ci ([f0661ba](https://github.com/middag-io/actions/commit/f0661baaba114ef7fba4743b971ef5a254d5bd4e))

## [1.9.0](https://github.com/middag-io/actions/compare/php-library-check-v1.8.0...php-library-check-v1.9.0) (2026-12-06)


### Features

* **php-library-check:** per-job expectations, host namespaces and a purity red fixture in php-library-ci ([462575d](https://github.com/middag-io/actions/commit/462575d9988493c448fae69abc73664852582d3f))


### Bug Fixes

* **php-library-check:** never pass composer-auth to the purity job ([ed16f5c](https://github.com/middag-io/actions/commit/ed16f5cb9855e34157b6cfc8cb8f29e5395d30e2))

## [1.8.0](https://github.com/middag-io/actions/compare/php-library-check-v1.7.0...php-library-check-v1.8.0) (2026-12-06)


### Features

* **php-library-check:** expose mutation-survivors as an output of php-library-ci ([8a56890](https://github.com/middag-io/actions/commit/8a5689065bafa23151879947c18deaf8334521e7))
* **php-library-check:** mutation testing of the changed lines and taint analysis ([6b36cfa](https://github.com/middag-io/actions/commit/6b36cfad85a46f7b90e6bad66dc9f43d96d69913))
* **php-library-check:** opt-in mutation and taint jobs in php-library-ci ([0c4ccd5](https://github.com/middag-io/actions/commit/0c4ccd53465ffecf1c29e5e0f072203d3e12c0f9))


### Bug Fixes

* **php-library-check:** accept @ in mutation-git-diff-base ([966d2af](https://github.com/middag-io/actions/commit/966d2afb44c72cff1ffed7ff0a5b620da015affb))
* **php-library-check:** count a taint flow at any SARIF level ([d36142c](https://github.com/middag-io/actions/commit/d36142c998eacd10c854e4dae823c280d09c0b83))
* **php-library-check:** draw the stop-commands token from os.urandom ([1f0db2b](https://github.com/middag-io/actions/commit/1f0db2b732a319bf22a82b095550897118fecbf2))
* **php-library-check:** echo tool output with the workflow commands stopped ([9ba6d32](https://github.com/middag-io/actions/commit/9ba6d32e366b8d970f945f82860b108232649f24))
* **php-library-check:** fail on a mutation-paths glob that matches no file ([adfe8d7](https://github.com/middag-io/actions/commit/adfe8d73106c21bf67f11a8b1d65a1c69e16064d))
* **php-library-check:** gate mutation-paths groups on the MSI of all their mutants ([583fd06](https://github.com/middag-io/actions/commit/583fd068ed7326aa4627c0148e01b9ead7175101))
* **php-library-check:** keep info-level taint flows with reportInfo off ([1446190](https://github.com/middag-io/actions/commit/1446190118cc51859e2410227950fee88f6de6c5))
* **php-library-check:** match mutation-paths globs only against mutable files ([ad5714b](https://github.com/middag-io/actions/commit/ad5714b3a9fa5774473c293c029a72d3494cbc0d))
* **php-library-check:** mutate the uncovered changed lines and report them ([e742787](https://github.com/middag-io/actions/commit/e74278748e1bd4be04da148adca0473aceef1624))
* **php-library-check:** read psalm.dist.xml as Psalm does ([72438ba](https://github.com/middag-io/actions/commit/72438baf319000e36debe7e99e68c324ae80a989))
* **php-library-check:** refuse an empty taint report and an exit 2 without issues ([d71a3f3](https://github.com/middag-io/actions/commit/d71a3f36b162158ee3574eca2f851f9fac5d065d))
* **php-library-check:** run the taint analysis without the Psalm baseline ([2f8c154](https://github.com/middag-io/actions/commit/2f8c154a4498fa83b8caa1706a8ca4bf51ffd0f3))
* **php-library-check:** upload only the report files of the mutation and taint checks ([157ae3c](https://github.com/middag-io/actions/commit/157ae3c741756ee6c00f9f9cdc414acb3beecdea))
* **php-library-check:** warn and report no-mutants when changed sources get no mutant ([ab2fd7b](https://github.com/middag-io/actions/commit/ab2fd7bbe890989161ff29635f8f74c255e19d02))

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
