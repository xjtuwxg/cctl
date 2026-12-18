"""cctl config: show/validate the site profiles."""

from __future__ import annotations

from .cloud import POLICY_HINT, run_parallel
from .errors import PolicyDenied


def register(sub, parents):
    p = sub.add_parser("config", parents=parents, help="show or validate site profiles (RC files)")
    s = p.add_subparsers(dest="subcommand", metavar="<action>")
    s.required = True

    a = s.add_parser("list", parents=parents, help="list configured sites")
    a.set_defaults(func=cmd_list)
    a = s.add_parser("path", parents=parents, help="print the config directory")
    a.set_defaults(func=cmd_path)
    a = s.add_parser("check", parents=parents, help="authenticate against each site and verify Blazar access")
    a.set_defaults(func=cmd_check)
    a = s.add_parser("refresh-token", parents=parents,
                     help="CloudLab: swap the Portal API token for a fresh one before it expires")
    a.set_defaults(func=cmd_refresh_token)


def cmd_path(ctx, args):
    print(ctx.config_dir)


def cmd_list(ctx, args):
    rows = [{
        "site": p.name, "provider": p.kind, "slug": p.slug, "region": p.region, "auth": p.auth_type,
        "auth_url": p.auth_url or p.settings.get("portal_url"), "file": str(p.path),
    } for p in ctx.profiles]
    d = ctx.defaults
    if not ctx.out.as_json:
        ctx.out.info(f"config dir: {ctx.config_dir}  defaults: site={d.site or '-'} image={d.image} key={d.key_name or '-'} network={d.network}")
    ctx.out.rows(rows, [("site", "SITE"), ("provider", "PROVIDER"), ("slug", "SLUG"), ("region", "REGION"), ("auth", "AUTH"),
                        ("file", "FILE")])


def cmd_refresh_token(ctx, args):
    site = ctx.one_site(kind="cloudlab")
    result = site.refresh_token()
    ctx.out.info(f"{site.name}: new token written to {result['token_file']}")
    ctx.out.obj(result)


def _check_cloudlab(ctx, sites) -> tuple[list[dict], int]:
    from datetime import timedelta

    from .timeutil import from_blazar, now_utc

    def probe(site):
        info = site.token_info()
        info["experiments"] = len(site.list_experiments())
        return info

    rows, problems = [], 0
    for site, info, err in run_parallel(sites, probe):
        if err:
            rows.append({"site": site.name, "provider": "cloudlab", "user": "-", "project": site.project,
                         "api": f"FAIL: {err}"[:100]})
            problems += 1
            continue
        info["api"] = "ok"
        exp = from_blazar(info.get("expires"))
        if exp and exp - now_utc() < timedelta(days=7):
            info["api"] = "ok, TOKEN EXPIRES SOON"
            ctx.out.warn(f"{site.name}: token expires {info['expires']}; run 'cctl config refresh-token -s {site.name}'")
        rows.append(info)
    return rows, problems


def cmd_check(ctx, args):
    every = ctx.sites()
    sites = [s for s in every if s.kind == "chameleon"]
    cl_rows, cl_problems = _check_cloudlab(ctx, [s for s in every if s.kind == "cloudlab"])

    def probe(site):
        info = site.token_info()
        info["nova"] = "ok"
        try:
            site.conn.compute.servers(limit=1)
        except Exception as exc:  # noqa: BLE001
            info["nova"] = f"FAIL: {exc}"[:80]
        try:
            site.call(lambda: site.blazar.lease.list(), "lease list")
            info["blazar_leases"] = "ok"
        except PolicyDenied:
            info["blazar_leases"] = "DENIED (needs reader role / unrestricted)"
        except Exception as exc:  # noqa: BLE001
            info["blazar_leases"] = f"FAIL: {exc}"[:80]
        try:
            site.call(lambda: site.blazar.host.list(), "host list")
            info["blazar_hosts"] = "ok"
        except Exception as exc:  # noqa: BLE001
            info["blazar_hosts"] = f"FAIL: {exc}"[:80]
        return info

    rows = []
    problems = 0
    for site, info, err in run_parallel(sites, probe):
        if err:
            rows.append({"site": site.name, "user": "-", "project": "-", "roles": "-", "restricted": "-",
                         "nova": f"AUTH FAIL: {err}"[:80], "blazar_leases": "-", "blazar_hosts": "-"})
            problems += 1
            continue
        if "reader" not in info["roles"] or info.get("restricted") or "ok" not in str(info["blazar_leases"]):
            problems += 1
        rows.append(info)
    cham_cols = [("site", "SITE"), ("user", "USER"), ("project", "PROJECT"), ("roles", "ROLES"),
                 ("restricted", "RESTRICTED"), ("nova", "NOVA"), ("blazar_hosts", "BLAZAR HOSTS"),
                 ("blazar_leases", "BLAZAR LEASES")]
    cl_cols = [("site", "SITE"), ("user", "USER"), ("project", "PROJECT"), ("roles", "ROLE"),
               ("expires", "TOKEN EXPIRES"), ("experiments", "EXPERIMENTS"), ("api", "PORTAL API")]
    if ctx.out.as_json:
        ctx.out.obj(rows + cl_rows)
    else:
        if rows or not cl_rows:
            ctx.out.rows(rows, cham_cols, title="chameleon" if cl_rows else None)
        if cl_rows:
            if rows:
                print()
            ctx.out.rows(cl_rows, cl_cols, title="cloudlab" if rows else None)
    if problems and not ctx.out.as_json:
        ctx.out.warn(POLICY_HINT)
    return 2 if problems or cl_problems else 0
