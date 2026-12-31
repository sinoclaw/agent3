# compare_versions(a, b)
Inputs are SemVer 2.0 strings `MAJOR.MINOR.PATCH[-PRERELEASE][+BUILD]`.
- Numeric core must be non-negative integers without leading zeros (except "0"); invalid raises ValueError.
- Pre-release (after `-`, before optional `+`) is dot-separated identifiers of [0-9A-Za-z-]+; numeric identifiers have no leading zeros; empty identifier invalid (ValueError).
- Precedence: major, minor, patch numerically. If equal: a version without pre-release is HIGHER than one with pre-release. Two pre-releases: identifiers left to right; numeric < alphanumeric; numeric compared numerically; alphanumeric lexicographically (ASCII); if all shared identifiers equal, the one with fewer identifiers is LOWER.
- Build metadata (`+...`) is ignored for precedence but must be non-empty identifiers if present (otherwise ValueError).
- Return -1 if a < b, 0 if equal precedence, 1 if a > b.
