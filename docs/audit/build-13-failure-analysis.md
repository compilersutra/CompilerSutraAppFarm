# Build #13 Failure Analysis

## Status
No Build #13 Jenkins artifacts available in this checkout.

## Overall statistics
- Total applications: 116
- Passed: 52
- Build failures: 51
- Test failures: 8
- Environment failures: 5
- Total failures: 64

## Environment failures (Meson)
- cairo, harfbuzz, pixman, dav1d, busybox
- Cause: determine whether Meson missing from worker PATH/toolchain.

## Build failure clustering (investigation groups, not confirmed)
- Dependency resolution: DuckDB, MariaDB, MongoDB, MySQL, RocksDB
- Compiler compatibility: OpenSSL, mbedTLS, wolfSSL, OpenBLAS
- Build-system/toolchain: Ninja, Flex, pkgconf, strace
- System configuration: OpenSSH, sudo, nginx, HAProxy
- Libraries/media: Protobuf, libxml2, libarchive, x265

## Test failures
- 8 applications; exact tests unknown locally.

## Evidence references
- Jenkins artifacts not present locally.

## Unknowns
- Toolchain (GCC vs Clang) unknown.
- Exact first errors unknown.
- Cache/worker environment unknown.

## Recommended fix order
1. Verify Meson availability on Jenkins worker.
2. Reproduce representative build failures.
3. Classify compiler vs infra vs config.

## Evidence recovery
Build #13 artifacts are not present in this checkout. Jenkins evidence recovery should be performed by a maintainer with Jenkins access. No rerun, recipe changes, or commits were made.
