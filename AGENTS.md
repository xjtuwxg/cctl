# Driving cctl from an agent

`cctl` (PyPI package `cctl-cli`) controls Chameleon Cloud and CloudLab and is designed to be
called by an LLM agent. Rules of the road:

1. **Always pass `--json`.** Data goes to stdout as JSON; progress and warnings go to stderr.
   Errors are `{"error": "...", "hint": "..."}` on stderr with a non-zero exit code:
   `1` generic, `3` policy denied (credential problem), `4` not found, `5` ambiguous name.
2. **Destructive commands need `-y`** (`leases delete`, `servers delete`, `down`,
   `ips release`). Without a TTY and without `-y` they refuse.
3. **Use `--dry-run` first** on `leases create`, `servers create` and `up` to show the exact
   request, then run it for real.
4. **Name things.** Pass `-n NAME` to `up` so the lease and server share a name; `down NAME`
   then removes both.
5. **Pick a site explicitly** (`-s uc` / `-s tacc` / `-s cloudlab`) for anything that creates
   resources. Read commands default to all sites.

## Recipes

Find hardware that is free for 2 days, GPU only:

```sh
cctl nodes --gpu --free -d 2d --json
```

Per-node availability for one type (shows `busy_until` / `next_free`):

```sh
cctl nodes list -t gpu_a100_pcie -d 2d --json
```

Reserve + deploy + public IP, wait until SSH is reachable (10–20 min on bare metal):

```sh
cctl up -s uc -t gpu_rtx_6000 -d 2d -n exp1 -k mykey -i CC-Ubuntu24.04 --json
# result: {"lease": {...}, "server": {..., "floating_ip": "192.5.87.x", "ssh": "cc@192.5.87.x"}}
```

Reserve for later (start in 2 hours, 1 day), no server yet:

```sh
cctl leases create -s uc -t compute_skylake --start +2h -d 1d -n later --json
cctl servers create -s uc --lease later -n later --wait --json   # once the lease is ACTIVE
```

Keep leases alive (run from cron / a scheduled agent):

```sh
cctl leases renew --all --within 36h -d 7d --json
```

Status, and what expires soon:

```sh
cctl status --json
```

Post-boot setup and checks over SSH:

```sh
cctl ssh cc@IP adduser --user me --pubkey ~/.ssh/id_ed25519.pub --no-password -y
cctl ssh me@IP gpu
cctl ssh me@IP run -- nvidia-smi
```

Tear down:

```sh
cctl down exp1 -y --json
```

## CloudLab sites

A site whose `provider` is `cloudlab` (see `cctl config list --json`) uses the same commands;
a lease is an experiment and a server is one of its nodes (`EXPERIMENT:NODE`).

```sh
cctl up -s cloudlab -t c220g5 -c 2 -d 16h -n exp1 --dry-run --json   # shows the API request
cctl up -s cloudlab -t c220g5 -c 2 -d 16h -n exp1 --json
# result: {"lease": {...}, "server": {..., "ssh": "user@host"}, "servers": [...]}
cctl leases renew exp1 -d 1d --reason "runs still in progress" --json
cctl reservations search -s cloudlab -t d430 -c 4 --cluster emulab -d 2d --json
cctl down exp1 -y --json
```

- `leases create` on CloudLab already boots the nodes; add `--wait`, or use `up`, which also
  waits for SSH. There is no `servers create` step.
- A server row has `hostname`, `floating_ip` (the public IPv4) and `ssh` (`user@hostname`).
  Until the experiment is `ready` these are null.
- A request for hardware that is busy or not permitted is accepted and then turns `failed`
  within about a minute. The API gives no reason; tell the user to open the experiment's
  status page in the portal, and remove the failed experiment with `cctl down NAME -y`.
- There is no way to list free CloudLab hardware from the CLI. `reservations search`
  returns the earliest window that can be *reserved*, which is days ahead even for idle
  types, so do not read it as current availability. Ask the user which type to use, or
  point them at https://www.cloudlab.us/cluster-status.php.
- `nodes`, `ips`, `images`, `keys`, `servers create|delete|wait` are Chameleon only and exit
  with code 1 when pointed at a CloudLab site.
- Exit code 3 on CloudLab means the Portal API token is missing, expired or revoked: stop
  and ask the user to download a new one (`cctl config check` shows the expiry;
  `cctl config refresh-token -s cloudlab` renews a still-valid token).
- Long extensions are not granted automatically; the lease's `end` in the reply is what
  was actually granted.

More in [docs/cloudlab.md](docs/cloudlab.md).

## Things to know

- Lease dates in JSON are ISO-8601 UTC; `remaining` is a human string.
- `cctl config list --json` shows every site with its `provider` (`chameleon` or `cloudlab`).
- `nodes` merges Blazar's host list with Chameleon's public hardware catalogue
  (cached 24 h in `~/.cache/cctl/`); GPU model, RAM and CPU counts come from the catalogue.
- If `cctl config check` shows `BLAZAR LEASES: DENIED`, the application credential lacks
  the `reader` role or `unrestricted`. Stop and tell the user to recreate it; only
  read-only commands work meanwhile.
- `up` and `servers create` without `--no-ip` reuse a free floating IP in the project
  before allocating a new one.
