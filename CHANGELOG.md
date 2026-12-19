# Changelog

## Unreleased

- `-s NAME` picks the site file with that exact name before matching by region slug, so
  with `uc.sh` and a second CHI@UC credential, `-s uc` now means `uc.sh` instead of both
  (which made create commands refuse). A slug still selects every site file on that
  region when no file has that name.

## 0.2.0

First release on PyPI, as `cctl-cli`. The command is still `cctl`.

- **CloudLab support** through the Portal REST API. A site is a `<name>.toml` file with
  `provider = "cloudlab"` and a token file. Experiments appear as leases and their nodes as
  servers, so `status`, `leases`, `servers`, `up`, `down`, `leases renew` and
  `servers reboot` work on both providers. See `docs/cloudlab.md`.
- New `cctl reservations` (`list`, `search`, `create`, `delete`) for CloudLab advance
  reservations.
- New `cctl config refresh-token` to exchange a CloudLab token before it expires;
  `config check` reports the token expiry and `config list` shows each site's provider.
- Commands that only exist on Chameleon (`nodes`, `ips`, `images`, `keys`,
  `servers create/delete/wait`) skip CloudLab sites, or explain why they do not apply.
- The import package is now `cctl_cli` (was `cctl`), to avoid clashing with the unrelated
  `cctl` distribution on PyPI. If you installed an editable checkout, reinstall it:
  `uv tool install --force --editable .`
- Added a test suite, an MIT license and a GitHub workflow that publishes releases to PyPI.

## 0.1.0 (not published)

The Python rewrite of the original Bash script, labelled 2.0.0 in the git history before
the project had releases: OpenStack and Blazar through their SDKs, hardware search with
availability windows, `up` / `down` workflows, `--json` output for agents, and the SSH
helpers ported from the Bash version.
