"""CloudLab side of `leases create`, `up`, `down`, plus `cctl reservations`.

On CloudLab a lease is an experiment: creating it allocates and boots the nodes,
so there is no separate `servers create` step.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from .cloud import run_parallel
from .cloudlab import CLUSTERS, cluster_urn, experiment_as_lease, hours, iso, node_rows
from .errors import CctlError
from .leases import LEASE_COLUMNS, lease_row
from .output import fmt_dt
from .servers import SERVER_COLUMNS, wait_ssh
from .timeutil import from_blazar, now_utc, parse_duration, parse_when

IMAGE_URN_PREFIX = "urn:publicid:IDN+emulab.net+image+emulab-ops//"
RESGROUP_COLUMNS = [("site", "SITE"), ("id", "ID"), ("project", "PROJECT"), ("resources", "RESOURCES"),
                    ("status", "STATUS"), ("start", "START"), ("end", "END"), ("reason", "REASON")]
_URN_NAMES = {urn: name for name, urn in CLUSTERS.items()}


def add_experiment_args(a):
    g = a.add_argument_group("CloudLab only")
    g.add_argument("--project", help="CloudLab project (default: `project` in the site's .toml)")
    g.add_argument("--profile", help="profile as PROJECT/NAME (default: PortalProfiles/small-lan)")
    g.add_argument("--param", action="append", default=[], metavar="KEY=VALUE",
                   help="profile parameter (binding), repeatable, e.g. --param linkSpeed=10000000")


# -- experiments as leases -------------------------------------------------

def plan_experiment(ctx, site, args) -> dict:
    """Translate the lease/server flags into a Portal API experiment request."""
    for flag, value in (("--node", args.node), ("--properties", args.properties), ("--fip", args.fip),
                        ("--before-end", args.before_end)):
        if value:
            raise CctlError(f"{flag} is a Chameleon option and has no CloudLab equivalent")
    project = args.project or site.project
    if not project:
        raise CctlError("CloudLab needs a project: pass --project NAME",
                        hint=f"or set `project = \"...\"` in {site.profile.path}")
    profile = args.profile or site.default_profile
    if "/" not in profile:
        raise CctlError(f"bad --profile '{profile}': use PROJECT/NAME, e.g. PortalProfiles/small-lan")
    profile_project, profile_name = profile.split("/", 1)

    bindings: dict[str, str] = {}
    if args.node_type:
        bindings["phystype"] = args.node_type
    if args.count != 1 or profile == site.default_profile:
        bindings["nodeCount"] = str(args.count)
    image = getattr(args, "image", None)
    if image:
        bindings["osImage"] = image if image.startswith("urn:") or image == "default" else IMAGE_URN_PREFIX + image
    for item in args.param:
        if "=" not in item:
            raise CctlError(f"bad --param '{item}': use KEY=VALUE")
        k, v = item.split("=", 1)
        bindings[k.strip()] = v

    body: dict = {
        "name": args.name or f"cctl-{now_utc().astimezone().strftime('%m%d-%H%M')}",
        "project": project,
        "profile_name": profile_name,
        "profile_project": profile_project,
    }
    if site.group:
        body["group"] = site.group
    start = parse_when(args.start)
    scheduled = str(args.start).strip().lower() not in ("", "now")
    if scheduled:
        body["start_at"] = iso(start)
    # Without -d/--end the portal applies its own default length (16 h at the time of writing).
    if args.end:
        end = parse_when(args.end)
        if end <= start:
            raise CctlError("lease end must be after its start")
        body["duration"] = hours((end - start).total_seconds())
    elif args.duration:
        body["duration"] = hours(parse_duration(args.duration).total_seconds())
    if bindings:
        body["bindings"] = bindings
    key = getattr(args, "key", None)
    if key:
        path = Path(key).expanduser()
        if not path.is_file():
            raise CctlError(f"on CloudLab -k/--key takes a public key file, and '{key}' is not a file",
                            hint="omit it to use the SSH keys of your CloudLab account")
        body["sshpubkey"] = path.read_text().strip()
    return body


def _result(site, exp) -> dict:
    rows = node_rows(site, exp)
    return {"lease": lease_row(site, experiment_as_lease(exp)), "server": rows[0] if rows else None, "servers": rows}


def _print(ctx, result, both: bool) -> None:
    if ctx.out.as_json:
        ctx.out.obj(result if both else result["lease"])
        return
    ctx.out.rows([result["lease"]], LEASE_COLUMNS, title="lease" if both else None)
    if both:
        print()
        ctx.out.rows(result["servers"], SERVER_COLUMNS, title="servers")
        for r in result["servers"]:
            if r.get("ssh"):
                print(f"\nssh {r['ssh']}")
                break


def create(ctx, site, args, *, wait: bool, with_servers: bool) -> int:
    """`leases create` (with_servers=False) and `up` (wait=True, with_servers=True)."""
    body = plan_experiment(ctx, site, args)
    if args.dry_run:
        ctx.out.obj({"site": site.name, "provider": "cloudlab", "request": dict(body, sshpubkey="<key>") if "sshpubkey" in body else body})
        return 0
    ctx.out.info(f"{site.name}: creating experiment '{body['name']}' in project {body['project']} "
                 f"({body['profile_project']}/{body['profile_name']})")
    exp = site.create_experiment(body)
    exp_id = exp.get("id") or f"{body['project']},{body['name']}"
    if wait and "start_at" not in body:
        exp = site.wait_experiment(exp_id, timeout=max(args.timeout, 1800), log=ctx.out.info)
        rows = node_rows(site, exp)
        addr = next((r.get("hostname") or r.get("floating_ip") for r in rows if r.get("hostname") or r.get("floating_ip")), None)
        if with_servers and addr:
            wait_ssh(addr, timeout=600, log=ctx.out.info)
    elif wait:
        ctx.out.info(f"experiment is scheduled for {body['start_at']}; not waiting")
    _print(ctx, _result(site, exp), both=with_servers)
    return 0


def down(ctx, site, lease, args) -> int:
    name = lease.get("name") or lease["id"]
    if not ctx.confirm(f"Terminate experiment '{name}' on {site.name}? All its nodes are released and their disks wiped."):
        return 1
    site.terminate_experiment(lease["id"])
    ctx.out.info(f"terminated experiment {name}")
    if ctx.out.as_json:
        ctx.out.obj({"site": site.name, "lease": lease["id"], "servers": [], "released_ips": []})
    return 0


# -- reservation groups ------------------------------------------------------

def register(sub, parents):
    p = sub.add_parser("reservations", parents=parents,
                       help="CloudLab advance reservations: list, search a free slot, create, delete")
    s = p.add_subparsers(dest="subcommand", metavar="<action>")
    p.set_defaults(func=cmd_list)
    a = s.add_parser("list", parents=parents, help="reservation groups of your projects (default)")
    a.set_defaults(func=cmd_list)

    a = s.add_parser("search", parents=parents, help="earliest slot in which N nodes of a type are free")
    _resgroup_args(a)
    a.set_defaults(func=cmd_search)

    a = s.add_parser("create", parents=parents, help="reserve N nodes of a type on one cluster")
    _resgroup_args(a)
    a.add_argument("--reason", required=True, help="why you need it (read by CloudLab staff when approval is needed)")
    a.add_argument("--start", default="now", help="now (default), +2h, or 'YYYY-MM-DD HH:MM' local")
    a.add_argument("--dry-run", action="store_true", help="print the request, create nothing")
    a.set_defaults(func=cmd_create)

    a = s.add_parser("delete", parents=parents, help="delete a reservation group")
    a.add_argument("reservation", help="reservation group id")
    a.set_defaults(func=cmd_delete)


def _resgroup_args(a):
    a.add_argument("-t", "--type", dest="node_type", required=True, help="hardware type, e.g. d430, c220g5, m510")
    a.add_argument("-c", "--count", type=int, default=1, help="number of nodes (default 1)")
    a.add_argument("--cluster", required=True, help="cluster: " + ", ".join(CLUSTERS) + ", or a full URN")
    a.add_argument("-d", "--duration", required=True, help="length: 6h, 3d, 1w")
    a.add_argument("--project", help="CloudLab project (default: `project` in the site's .toml)")


def _resgroup_row(site, g: dict) -> dict:
    types = (g.get("nodetypes") or {})
    types = types.get("nodetypes", []) if isinstance(types, dict) else types
    parts = [f"{t.get('count')}x {t.get('nodetype')}@{_URN_NAMES.get(t.get('urn'), t.get('urn'))}" for t in types]
    start, end = from_blazar(g.get("start_at")), from_blazar(g.get("expires_at"))
    now = now_utc()
    if any(t.get("error") for t in types):
        status = "ERROR"
    elif types and not all(t.get("approved_at") for t in types):
        status = "PENDING APPROVAL"
    elif end and end <= now:
        status = "EXPIRED"
    elif start and start > now:
        status = "SCHEDULED"
    else:
        status = "ACTIVE"
    return {"site": site.name, "id": g.get("id"), "project": g.get("project"), "resources": "; ".join(parts),
            "status": status, "start": start, "end": end, "reason": g.get("reason"), "creator": g.get("creator")}


def _resgroup_body(site, args) -> tuple[dict, int]:
    project = args.project or site.project
    if not project:
        raise CctlError("CloudLab needs a project: pass --project NAME",
                        hint=f"or set `project = \"...\"` in {site.profile.path}")
    body = {"project": project,
            "nodetypes": {"nodetypes": [{"urn": cluster_urn(args.cluster), "nodetype": args.node_type, "count": args.count}]}}
    if site.group:
        body["group"] = site.group
    return body, hours(parse_duration(args.duration).total_seconds())


def cmd_list(ctx, args):
    rows = []
    for site, groups, err in run_parallel(ctx.sites(kind="cloudlab"), lambda s: s.list_resgroups()):
        if err:
            ctx.out.warn(f"{site.name}: {err}")
            continue
        rows.extend(_resgroup_row(site, g) for g in groups)
    ctx.out.rows(rows, RESGROUP_COLUMNS)


def cmd_search(ctx, args):
    site = ctx.one_site(kind="cloudlab")
    body, dur = _resgroup_body(site, args)
    found = site.search_resgroup(body, dur) or {}
    start, end = from_blazar(found.get("start_at")), from_blazar(found.get("expires_at"))
    ctx.out.obj({"site": site.name, "node_type": args.node_type, "count": args.count, "cluster": args.cluster,
                 "hours": dur, "start": start, "end": end,
                 "starts_in": None if not start else str(max(start - now_utc(), timedelta(0)))})


def cmd_create(ctx, args):
    site = ctx.one_site(kind="cloudlab")
    body, dur = _resgroup_body(site, args)
    body["reason"] = args.reason
    if str(args.start).strip().lower() not in ("", "now"):
        body["start_at"] = iso(parse_when(args.start))
    if args.dry_run:
        ctx.out.obj({"site": site.name, "provider": "cloudlab", "duration_hours": dur, "request": body})
        return 0
    ctx.out.info(f"{site.name}: reserving {args.count}x {args.node_type} on {args.cluster} for {dur}h "
                 f"from {fmt_dt(parse_when(args.start))}")
    group = site.create_resgroup(body, dur)
    if ctx.out.as_json:
        ctx.out.obj(dict(group, site=site.name))
    else:
        ctx.out.rows([_resgroup_row(site, group)], RESGROUP_COLUMNS)
    return 0


def cmd_delete(ctx, args):
    site = ctx.one_site(kind="cloudlab")
    if not ctx.confirm(f"Delete reservation group {args.reservation} on {site.name}?"):
        return 1
    site.delete_resgroup(args.reservation)
    ctx.out.info(f"deleted reservation group {args.reservation}")
    if ctx.out.as_json:
        ctx.out.obj({"deleted": args.reservation, "site": site.name})
