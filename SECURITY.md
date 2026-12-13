# Security and Safety Policy

Tessera Studio runs a local daemon (`studio/backend`) that invokes `ngspice` and `iverilog` on
imported circuit decks today and will drive live programmable power rails and crosspoint switches
beginning in Phase 1. We treat **hardware-safety interlock bypasses** with the same priority as
software security vulnerabilities.

## Supported Versions

Tessera is pre-1.0; only the latest commit on `main` (and the current `0.11.x` phase) receives
fixes.

| Version | Supported |
|---|---|
| `main` / `0.11.x` | Yes |
| `< 0.11.0` | No (historical development phases, never tagged) |

## Reporting a Vulnerability or Safety Bypass

**Do not open a public GitHub issue** for anything that could let an untrusted web page, imported
project or netlist, or caller execute arbitrary code or bypass a hardware-safety interlock.

- **Preferred:** file a private report via
  [GitHub Private Vulnerability Reporting](https://github.com/spinnyballs/Tessera/security/advisories/new).
- Include the commit SHA (or `VERSION`), operating system, whether you used the launcher or the
  packaged desktop app, and minimal steps or a sample deck/request that reproduces the issue.

Tessera is maintained by one person, so please allow up to **7 days** for an initial reply. Valid
reports will be fixed on `main` and credited in [`CHANGELOG.md`](CHANGELOG.md) (unless you prefer
to stay anonymous).

## In Scope

1. **Local daemon boundary (`studio/backend/security.py`):** bypassing the `Host`, `Origin`,
   `Sec-Fetch-Site`, CORS, or `TESSERA_API_TOKEN` checks so an external web page or cross-site
   request can read from or control `/api/*` or `/ws/events`.
2. **Simulation and upload sandboxing (`virtual_bench/deck_runner.py`, design import):** arbitrary
   command execution (`.control` / `shell`), reading arbitrary host files via `.include` / `.lib`
   or path traversal, or bypassing upload/process resource limits.
3. **Desktop shell (`studio/desktop/`):** privilege escalation, unexpected IPC exposure in Tauri
   capabilities, or bundled-binary hijacking.
4. **Hardware-safety interlocks (`virtual_bench/erc.py`, `bench_api.py`, `studio/backend/`):**
   any path that energizes the board past a blocking ERC error, mutates routing while energized,
   exceeds configured OCP/switch limits silently, or clears a latched E-STOP without an explicit
   operator reset.

## Out of Scope

- Actions by another local process running as the same OS user when `TESSERA_API_TOKEN` is not
  configured in `SIMULATED` mode (per-launch tokens are tracked for Phase 1/2 in the December 2026
  audit, `X-16`).
- Windows SmartScreen warnings on unsigned CI build artifacts (code signing is not enabled yet;
  see [`studio/desktop/README.md`](studio/desktop/README.md)).
- Denial-of-service requiring multi-megabyte manual input by the local operator within documented
  simulation timeouts.
