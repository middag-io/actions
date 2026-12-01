# Changelog

## [1.5.0](https://github.com/middag-io/actions/compare/php-composer-setup-v1.4.1...php-composer-setup-v1.5.0) (2026-12-01)


### Features

* **php-composer-setup:** add update-with for temporary composer update constraints ([c9f6451](https://github.com/middag-io/actions/commit/c9f64510d300bc1cfea448e907fb07054239ec67))

## [1.4.1](https://github.com/middag-io/actions/compare/php-composer-setup-v1.4.0...php-composer-setup-v1.4.1) (2026-11-25)


### Bug Fixes

* **php-composer-setup:** renew the Composer cache key without a lock file ([2391c73](https://github.com/middag-io/actions/commit/2391c7364ba36c7fd1cc85e8775faf1c7377a1a8))

## [1.4.0](https://github.com/middag-io/actions/compare/php-composer-setup-v1.3.0...php-composer-setup-v1.4.0) (2026-11-23)


### Features

* **php-composer-setup:** add the lowest dependency versions mode ([d0faf70](https://github.com/middag-io/actions/commit/d0faf70ca3ff6d1687ba30546456985849097883))

### Consumer impact

* Additive: a new opt-in lowest dependency versions mode. It is off by default, so existing callers are unaffected.

## [1.3.0](https://github.com/middag-io/actions/compare/php-composer-setup-v1.2.0...php-composer-setup-v1.3.0) (2026-11-17)


### Features

* add a runner input to every reusable workflow ([9bff40f](https://github.com/middag-io/actions/commit/9bff40f1d93a2e5d673ba0edb3bc875a8d880c78))

## [1.2.0](https://github.com/middag-io/actions/compare/php-composer-setup-v1.1.0...php-composer-setup-v1.2.0) (2026-11-16)


### Features

* **php-composer-setup:** add dependency-versions and unset-platform-php inputs ([472ef89](https://github.com/middag-io/actions/commit/472ef89486b99fc14ec95d3480049753971fee5d))

## [1.1.0](https://github.com/middag-io/actions/compare/php-composer-setup-v1.0.0...php-composer-setup-v1.1.0) (2026-11-03)


### Features

* **php-composer-setup:** add the composer-auth and cache inputs ([e38f8cb](https://github.com/middag-io/actions/commit/e38f8cb1a27510c9c8578173229a67a4f46c23e4))

## 1.0.0 (2026-11-03)


### Features

* **php-composer-setup:** add composite action and reusable workflow ([3236658](https://github.com/middag-io/actions/commit/3236658820366da577654e9454eee1f4e7cd5e41))


### Bug Fixes

* **php-composer-setup:** keep auth.json private and reject malformed entries ([0ffde9f](https://github.com/middag-io/actions/commit/0ffde9fdb900f349b9458d7945ec34056868d17a))
* **php-composer-setup:** mask the credentials in the action step ([3d50ee1](https://github.com/middag-io/actions/commit/3d50ee16943dcd9299cf6b6629fb6db7728b558c))


### Miscellaneous Chores

* release 1.0.0 of each new component ([58b1982](https://github.com/middag-io/actions/commit/58b198243b0726ffd3fcc345b8e78fdcec3b5802))
