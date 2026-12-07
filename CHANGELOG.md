# Changelog

## Unreleased

### Upgrade notes (action needed)

- **Pipeline config render order.** Within a pipeline file, the inline `config` is now rendered after the pipeline's `templates` instead of before them, matching the order documented in the README. If you relied on `config` running first (e.g. to define filters that your templates then use), re-check the rendered `/etc/logstash/pipelines.d/<id>.conf`.
- **Data and queue directories are created by the role.** `path.data` and `path.logs` (and their parent for a relocated path) now exist with the right owner and SELinux context before Logstash starts, instead of relying on the package default.
- **`LS_JAVA_OPTS` appends.** The role's heap and buffer settings are appended to any existing `LS_JAVA_OPTS` instead of replacing it, so drop-in JVM options survive.

### Added

- `--check` completes end to end, and pipeline readiness waits fall back to `systemctl is-active logstash` when `logstash_api_enabled` is false, instead of polling a dead API until timeout.
- Multi-host correctness: API URLs, credentials and repository overrides are read from the target host's `hostvars` during rolling restarts, and per-host `enablerepo` values come from that host's repository facts.
- TLS private keys convert to unencrypted PKCS#8 with a public-key comparison and an atomic `mktemp`/`mv` rewrite, so an existing `<name>.pkcs8.key` is never left half-written and a key rotated after a failed conversion converts on the next run; the conversion and verification tasks skip cleanly in check mode.
- Preflight: `logstash_environment` mapping shape, name and collision rules, `logstash_pipeline_validate_heap` and buffer-type checks, and firewall settings are validated before service capabilities are probed.
- Persistent-queue capacity checks skip `df` when the queue base directory does not exist yet, instead of failing the run.
- `examples/requirements.yml` lists `community.general`.

### Fixed

- fapolicyd: reading the recorded trust state tolerates an empty state file (`default('e30=', true)` before `from_json`), so the refresh decision no longer fails on a zero-byte file.
- Rolling restarts keep `fapolicyd` trust current after plugin reconciliation, and nested includes carry `apply:` tags so `--tags logstash_config`/`logstash_service` runs the tasks they own.
- `logstash_environment` values with newlines are rejected up front, and the plugin tasks hide their environment from output when it is set.
- The stale `template-alma8` EL8 recipe line is gone from the README (EL8 is not supported).
- `molecule`/`verify` and README notes realigned with what the scenarios actually assert.
