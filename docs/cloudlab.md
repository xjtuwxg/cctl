# CloudLab

`cctl` drives [CloudLab](https://www.cloudlab.us/) through its
[Portal API](https://gitlab.flux.utah.edu/emulab/portal-api), a REST interface that can
start, extend and terminate experiments, reboot nodes and manage advance reservations.
The same client works for other portals that run the Emulab software (Powder, Emulab):
set `portal_url` and use `provider = "powder"` or `"emulab"`.

## Setup

1. Log in at <https://www.cloudlab.us>. You need an account that belongs to a project.
2. Click your name (top right) → **Portal API Token**. A token file is downloaded.
3. Save it as `~/.config/cctl/cloudlab.token` and `chmod 600` it. The token is not
   encrypted: whoever has the file can run experiments as you.
4. Create `~/.config/cctl/cloudlab.toml`:

   ```toml
   provider = "cloudlab"
   project = "MyProject"            # your CloudLab project
   token_file = "cloudlab.token"    # relative to this directory, or absolute
   ```

5. Check it:

   ```sh
   cctl config check
   ```

   ```
   SITE      USER    PROJECT    ROLE  TOKEN EXPIRES         EXPERIMENTS  PORTAL API
   cloudlab  alice   MyProject  user  2027-02-13T14:26:07Z  0            ok
   ```

The file name without `.toml` is the site name for `-s`. Optional keys:

| Key | Default | Meaning |
| --- | --- | --- |
| `portal_url` | `https://boss.emulab.net:43794` | API endpoint |
| `profile` | `PortalProfiles/small-lan` | profile used by `up` / `leases create` |
| `ssh_user` | the experiment's creator | user shown in the `ssh` column |
| `group` | none | project subgroup |
| `token` | none | the token inline, instead of `token_file` |

A token is valid for a limited time and you can hold one at a time. `config check` warns
when it expires within a week; `cctl config refresh-token -s cloudlab` exchanges a
still-valid token for a new one and rewrites the token file. An expired token has to be
downloaded again from the portal.

## How CloudLab maps onto cctl

CloudLab has no separate "reserve" and "launch" steps. You start an *experiment* from a
*profile*; the experiment allocates the nodes, boots them, and holds them until it expires.

| cctl word | CloudLab |
| --- | --- |
| lease | an experiment: it has a start, an expiry, and it owns the nodes |
| server | one node of an experiment, named `EXPERIMENT:NODE` (for example `exp1:node0`) |
| `-t TYPE` | hardware type, passed to the profile as the `phystype` parameter |
| `-c N` | number of nodes, the `nodeCount` parameter |
| `-i IMAGE` | the `osImage` parameter; a bare name such as `UBUNTU24-64-STD` is expanded to `urn:publicid:IDN+emulab.net+image+emulab-ops//UBUNTU24-64-STD` |
| `-d 16h` | experiment length in whole hours, rounded up; omit it for the portal's default |
| `--start +2h` | schedule the experiment instead of starting it now |
| `-k FILE` | an extra SSH public key file for this experiment (your account keys are always installed) |

`--param KEY=VALUE` (repeatable) sets any other profile parameter, and
`--profile PROJECT/NAME` selects another profile. `-t`, `-c` and `-i` only make sense for
profiles that have `phystype`, `nodeCount` and `osImage` parameters, as `small-lan` does.

## Typical session

```sh
cctl up -s cloudlab -t m510 -c 1 -d 4h -n exp1 --dry-run   # show the API request
cctl up -s cloudlab -t m510 -c 1 -d 4h -n exp1             # ~2-10 min until ready
# ...
# ssh alice@ms1026.utah.cloudlab.us

cctl status                                   # experiments and nodes, with expiry
cctl servers                                  # nodes with hostname, IP and ssh target
cctl ssh alice@ms1026.utah.cloudlab.us run -- nproc
cctl leases renew exp1 -d 1d --reason "runs still in progress"
cctl servers reboot exp1:node0                # --hard power-cycles
cctl down exp1                                # terminate, nodes are wiped
```

`leases create` does the same as `up` without waiting (add `--wait` to wait for `ready`).
`leases show NAME` prints the experiment and its nodes; with `--json` it returns the
portal's full record. `leases delete NAME` and `down NAME` both terminate the experiment.

Experiment names are limited by the portal to letters, digits and hyphens, and they
should be short. The default name is `cctl-MMDD-HHMM`.

## Extending an experiment

```sh
cctl leases renew exp1 -d 2d --reason "need two more days for the evaluation"
cctl leases renew --all --within 6h -d 1d     # everything that ends within 6 hours
```

Short extensions are granted automatically. Longer ones are reviewed by CloudLab staff,
who read `--reason`, so say what the time is for. The `end` in the reply is what was
actually granted, which can be less than you asked for.

## Finding hardware

`cctl nodes` lists Chameleon hardware only. The Portal API has no inventory or
availability endpoint, so for CloudLab use the portal while logged in:

- [Cluster Status](https://www.cloudlab.us/cluster-status.php): nodes in use and free,
  per type and cluster. A value such as `18 (0)` means 18 nodes are idle but none of them
  is available to you, because they are covered by other people's reservations.
- [Hardware](https://docs.cloudlab.us/hardware.html): what each type is (CPU, RAM, GPU).

Two things to know before you pick a type:

- Some types are restricted to certain projects. Asking for one fails with
  "you are only allowed to use 0" even when nodes are idle. Ask CloudLab support to enable
  the type for your project.
- GPU types are scarce and usually reserved days ahead. Reserve them in advance.

## Advance reservations

```sh
cctl reservations search -s cloudlab -t c240g5 -c 1 --cluster wisc -d 16h
cctl reservations create -s cloudlab -t c240g5 -c 1 --cluster wisc -d 16h \
     --start '2026-12-21 10:00' --reason "GPU runs for the camera-ready" --dry-run
cctl reservations                    # list
cctl reservations delete ID
```

`--cluster` is `utah`, `wisc`, `clemson`, `apt`, `emulab`, `mass`, or a full
`urn:publicid:IDN+...+authority+cm`. A reservation guarantees that the nodes are free
during the window; you still start the experiment yourself with `up` once it begins.

`search` answers "when is the earliest window in which this can be reserved", which is
not the same as "is it free right now": the portal does not hand out reservations that
start immediately, so even an idle type reports a start a few days ahead.

## When an experiment fails

A request for hardware that is not available is accepted, moves to `provisioning`, and
turns `failed` within a minute. The API does not return the reason. Open the experiment's
status page in the portal (Experiments → the experiment) to read it; the usual causes
are no free node of that type, or a type your project may not use. A failed experiment
stays listed until it expires, so remove it:

```sh
cctl down exp1 -y
```

## Not available on CloudLab

| Command | Why |
| --- | --- |
| `nodes` | no inventory in the API, see [Finding hardware](#finding-hardware) |
| `servers create`, `servers delete`, `servers wait` | an experiment boots and frees its own nodes; use `up` / `down` |
| `ips` | nodes come with a public address |
| `images`, `keys` | images are profile parameters; SSH keys are managed in your portal account |

With `-s all` (the default for read commands) these skip CloudLab sites. Pointed at a
CloudLab site only, they stop with an explanation and exit code 1.

## Exit codes

Same as for Chameleon: `1` generic, `3` credential problem (token missing, expired or
revoked), `4` not found, `5` ambiguous name.
