# cctl — research testbeds from the command line

`cctl` manages [Chameleon Cloud](https://www.chameleoncloud.org/) and
[CloudLab](https://www.cloudlab.us/) from one command: find free hardware, reserve it,
launch bare-metal nodes, keep leases alive, tear everything down, and run the usual
post-boot SSH chores.

```sh
pip install cctl-cli        # the command is `cctl`
```

- **One tool, several sites.** Each command runs against every configured site in
  parallel, or the one you pick with `-s`.
- **No `source openrc.sh`.** Credentials are read from files in `~/.config/cctl/`;
  nothing depends on the `openstack` CLI.
- **Scriptable.** Every command accepts `--json`, destructive ones need `-y`, creating
  ones have `--dry-run`. [AGENTS.md](https://github.com/xjtuwxg/cctl/blob/main/AGENTS.md) tells an LLM agent how to drive it.

```sh
cctl status                                  # leases + servers on every site
cctl nodes --gpu -d 3d                       # Chameleon GPU types with nodes free for 3 days
cctl up -s uc -t gpu_rtx_6000 -d 2d -n exp1  # Chameleon: lease + server + public IP
cctl up -s cloudlab -t m510 -d 4h -n exp2    # CloudLab: start an experiment
cctl leases renew exp1 -d 7d                 # extend
cctl down exp1                               # release everything that belongs to exp1
cctl ssh cc@IP adduser --user me --pubkey ~/.ssh/id_ed25519.pub --no-password
cctl ssh me@IP tunnel -L 8888 -L 6006
```

The PyPI package is called `cctl-cli` because the name `cctl` belongs to an unrelated
project there. On Chameleon `cctl` talks to the OpenStack and Blazar APIs through
`openstacksdk` and `python-blazarclient`; on CloudLab it uses the Portal REST API.

## Install

Requires Python 3.11 or newer. Installing into an isolated environment keeps its
dependencies (the OpenStack SDK is large) out of your projects:

```sh
uv tool install cctl-cli      # or: pipx install cctl-cli
cctl --version
```

`pip install cctl-cli` inside a virtual environment works too, and `uvx cctl-cli status`
runs it without installing. To upgrade: `uv tool upgrade cctl-cli`.

For development, install a checkout in editable mode, so edits under `src/cctl_cli/` take
effect immediately:

```sh
git clone https://github.com/xjtuwxg/cctl.git
uv tool install --editable ./cctl
```

## Sites and credentials

A site is one file in `~/.config/cctl/` (override with `--config-dir` or
`$CCTL_CONFIG_DIR`). The file name without its extension is the site name used by `-s`.

```
~/.config/cctl/uc.sh            # Chameleon CHI@UC      (OpenStack RC file)
~/.config/cctl/tacc.sh          # Chameleon CHI@TACC
~/.config/cctl/kvm.sh           # Chameleon KVM@TACC    (optional)
~/.config/cctl/cloudlab.toml    # CloudLab              (points at a token file)
~/.config/cctl/config.toml      # optional defaults, see config.toml.example
```

Keep these files private (`chmod 600`). After adding one, verify it:

```sh
cctl config check     # authenticates against every site and reports what works
cctl config list      # sites, providers and the files they come from
```

### Chameleon

Get an RC file from the site's portal under **Identity → Application Credentials →
Create**, download it and save it as `~/.config/cctl/<site>.sh`. The file is parsed, never
sourced or executed, so it can stay as the plain `export OS_...=...` lines you downloaded.
Chameleon's Blazar policy requires the credential to have:

- roles **member** and **reader**: without `reader` every lease call fails with
  `Policy doesn't allow blazar:leases:get`;
- **Unrestricted** ticked, which is needed to create and extend leases from the CLI.

A credential belongs to the project that was selected in the portal when you created it,
so check the project switcher first. With a credential that lacks `reader`, `cctl leases`
falls back to reconstructing your leases from the host allocation table (IDs and end
dates, but no names) and `leases create / renew / delete` are refused by the API.

### CloudLab

Log in at <https://www.cloudlab.us>, click your name (top right) → **Portal API Token**,
and save the downloaded file as `~/.config/cctl/cloudlab.token`. Then create
`~/.config/cctl/cloudlab.toml` (template: [cloudlab.toml.example](https://github.com/xjtuwxg/cctl/blob/main/cloudlab.toml.example)):

```toml
provider = "cloudlab"
project = "MyProject"
token_file = "cloudlab.token"
```

On CloudLab a lease is an *experiment* and a server is one of its nodes, so the same
commands apply:

```sh
cctl up -s cloudlab -t m510 -c 2 -d 4h -n exp1     # start, wait until ready and SSH answers
cctl servers                                       # exp1:node0, exp1:node1 with ssh targets
cctl leases renew exp1 -d 1d --reason "runs still in progress"
cctl down exp1
```

[docs/cloudlab.md](https://github.com/xjtuwxg/cctl/blob/main/docs/cloudlab.md) covers the details: how flags map to profile
parameters, token renewal, advance reservations (`cctl reservations`), where to look up
free hardware, and what to do when an experiment fails.

## Commands

The table describes Chameleon; the last column says what changes on CloudLab.

| Command | What it does | On CloudLab |
| --- | --- | --- |
| `status` | Leases and servers on every site; warns about leases ending within 48 h | same; leases are experiments |
| `nodes [types]` | Per `node_type`: total, reservable, free now, free for a window (`--start`, `-d`), GPU model, CPUs, RAM | not available |
| `nodes list` | Individual nodes with `busy until` / `next free`; filter with `-t TYPE`, `-g a100`, `--gpu`, `--free` | not available |
| `nodes show NODE` | Every Blazar property of one node and its reservations | not available |
| `leases [list]` | Active leases; `--all` includes terminated ones | experiments |
| `leases show NAME` | Lease details and reservation IDs | experiment and its nodes |
| `leases create` | `-t node_type` / `--node NAME` / `--properties JSON`, `-c N`, `--fip N`, `--start`, `-d 3d`, `--wait`, `--dry-run` | starts an experiment: `-t`, `-c`, `-d`, `--start`, `--profile`, `--param K=V` |
| `leases renew NAME` | `-d 3d` from the current end, `--until 'YYYY-MM-DD HH:MM'`, or `--all --within 2d` | requests an extension; add `--reason` |
| `leases delete NAME` | Delete a lease (asks first; `-y` skips) | terminates the experiment |
| `servers [list]` | Servers with public and fixed IP, image, flavor, key | experiment nodes with hostname and ssh target |
| `servers create` | `--lease NAME` uses its host reservation; `-i IMAGE`, `-k KEY`, `--wait`, `--no-ip`, `--dry-run` | not available; use `up` |
| `servers delete NAME` | `--release-ip` frees its floating IP too | not available; use `down` |
| `servers wait NAME` | Wait for ACTIVE; `--ssh` also waits for port 22 | not available |
| `servers reboot NAME` | Soft or `--hard` reboot | `NAME` is `EXPERIMENT:NODE`; `--hard` power-cycles |
| `up` | `leases create --wait` + `servers create --wait` + floating IP in one call | `leases create`, then waits for `ready` and SSH |
| `down NAME` | Delete the lease's servers (same name or `NAME-*`), release IPs, delete the lease | terminates the experiment |
| `ips` | Floating IPs: `list`, `create`, `attach SERVER [IP]`, `detach IP`, `release IP` | not available |
| `images` | Images, filtered by `-f` (default `CC-`) | not available |
| `keys` | SSH keypairs | not available |
| `reservations` | Advance reservations: `list`, `search`, `create`, `delete` | CloudLab only |
| `config` | `list`, `path`, `check` | plus `refresh-token`; `check` shows token expiry |
| `ssh [USER@]HOST …` | `adduser`, `addkey`, `fish`, `nopasswd`, `sudo`, `status`, `gpu`, `tunnel`, `run -- CMD` | same; log in as your CloudLab user |

Flags accepted by every command, before or after it: `-s SITE` (one site, a comma list, or
`all`), `--json`, `-y`, `-q`. Before the command only: `--config-dir DIR`, `--debug`.

Times you type are local time. `--start` accepts `now`, `+2h`, or `YYYY-MM-DD HH:MM`.
Durations are `90m`, `6h`, `3d`, `1w`. Lease dates in `--json` output are ISO-8601 UTC.

Leases and servers are addressed by exact name or ID. When the same name exists on several
sites the command stops with an "ambiguous" error instead of guessing; add `-s SITE`.

## Typical session (Chameleon)

```sh
cctl nodes --gpu -d 2d --free                 # what can I get for two days?
cctl up -s uc -t gpu_rtx_6000 -d 2d -n exp1   # 10–20 min: lease ACTIVE, server deployed, IP attached
cctl ssh cc@IP adduser --user me --pubkey ~/.ssh/id_ed25519.pub --no-password
cctl ssh me@IP gpu
cctl leases renew exp1 -d 3d                  # later, inside the renewal window
cctl down exp1 -y
```

Chameleon caps bare-metal leases at 7 days and only allows extending them near the end;
Blazar reports the exact rule when a renewal is rejected.

## Hardware search (Chameleon)

`cctl nodes` merges Blazar's host list with Chameleon's public hardware catalogue
(`api.chameleoncloud.org`, cached for 24 h in `~/.cache/cctl/`). Newer nodes such as
H100, A100 and MI100 have no GPU fields in Blazar; the catalogue supplies their GPU model,
GPU count, RAM and CPU model, so `--gpu` and `-g h100` work for all of them. Availability
is computed from Blazar allocations, so "free for 3 days" means no reservation overlaps
that window.

CloudLab's API has no hardware inventory; see
[docs/cloudlab.md](https://github.com/xjtuwxg/cctl/blob/main/docs/cloudlab.md#finding-hardware) for where to look instead.

## Using cctl from an agent

[AGENTS.md](https://github.com/xjtuwxg/cctl/blob/main/AGENTS.md) is written for LLM agents: always `--json`, `-y` for destructive
commands, `--dry-run` before creating anything, name resources with `-n`, pick a site with
`-s`. JSON data goes to stdout, progress to stderr, and errors are
`{"error": ..., "hint": ...}` on stderr with exit code 1 (generic), 3 (policy denied:
credential problem), 4 (not found) or 5 (ambiguous name).

## Configuration defaults

Copy [config.toml.example](https://github.com/xjtuwxg/cctl/blob/main/config.toml.example) to `~/.config/cctl/config.toml` to set a
default site, image, keypair, network, flavor, SSH user and lease length. Command-line
flags always win. The image, keypair, network and flavor defaults apply to Chameleon only.

## SSH helpers

`cctl ssh [USER@]HOST ACTION` wraps the post-boot chores: create a user with your public
key and passwordless sudo, add keys, install fish, check sudo, show status and GPU/CUDA
details, open port-forward tunnels, or run an arbitrary command. Details in
[docs/ssh.md](https://github.com/xjtuwxg/cctl/blob/main/docs/ssh.md) and [docs/tunnels.md](https://github.com/xjtuwxg/cctl/blob/main/docs/tunnels.md). Sudo passwords are
read from the terminal and sent over stdin to `sudo -S`, never placed on a command line.

## Layout

```
src/cctl_cli/   (the import package; the command is `cctl`)
  cli.py          argument parsing, site selection, error handling
  config.py       site profiles (RC files, cloudlab .toml) and config.toml defaults
  cloud.py        Site: openstacksdk connection + Blazar client, policy-error translation
  cloudlab.py     CloudLabSite: Portal API client, experiments shaped as leases/servers
  cmd_cloudlab.py CloudLab side of up/down/leases create, and `reservations`
  hardware.py     node inventory, public catalogue merge, availability windows
  leases.py       lease helpers (+ allocation fallback when the lease API is denied)
  servers.py      servers and floating IPs
  timeutil.py     durations, local/UTC conversion, Blazar date format
  output.py       tables and JSON
  cmd_*.py        one module per command group
  cmd_ssh.py      the SSH helpers ported from the original Bash script
legacy/cctl.sh    the previous Bash implementation, kept for reference
docs/             cloudlab.md, ssh.md, tunnels.md
tests/            pytest suite; CloudLab is tested against a fake Portal API
```

## Status

Read-only commands (`nodes`, `leases`, `servers`, `images`, `keys`, `status`,
`config check`) are exercised against both CHI@UC and CHI@TACC. The SSH helpers are a
direct port of the original Bash script's remote scripts. Lease creation and renewal,
server creation, floating IP attachment, `up` and `down` were developed against the API
documentation and `--dry-run`, but have not yet been run end to end with a credential that
has the required Blazar roles. On CloudLab, `config check`, `leases create / show / list / delete`, `servers`, `status`,
`down` and `reservations search` have been run against the live portal (one m510 node,
created, logged into over SSH, terminated). `leases renew`, `servers reboot`,
`reservations create / delete`, `config refresh-token` and scheduled starts are covered
only by tests that use a fake API server. Two things the API does not tell you: why an
experiment failed (open its status page in the portal) and how many nodes are free
(`reservations search` reports the earliest reservable slot, not current availability). Please open an issue if something misbehaves.

## Releasing

```sh
uv run --group dev pytest       # tests
uv build                        # dist/cctl_cli-X.Y.Z{.tar.gz,-py3-none-any.whl}
uv publish                      # asks for a PyPI API token; or publish a GitHub release
```

Bump `__version__` in `src/cctl_cli/__init__.py` and add an entry to
[CHANGELOG.md](https://github.com/xjtuwxg/cctl/blob/main/CHANGELOG.md) first. Publishing a GitHub release runs
[.github/workflows/publish.yml](https://github.com/xjtuwxg/cctl/blob/main/.github/workflows/publish.yml), which uploads through PyPI
trusted publishing once the project is registered there (see the comment in that file).
