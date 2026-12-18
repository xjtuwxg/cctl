"""CloudLab (and other Emulab-portal testbeds such as Powder) through the Portal REST API.

API description: https://gitlab.flux.utah.edu/emulab/portal-api (openapi.json).
Authentication is a token downloaded from the web portal (your name, top right ->
"Portal API Token") and sent in the ``X-Api-Token`` header.

How CloudLab maps onto cctl's vocabulary:

* lease   -> experiment (it has a start, an expiry you extend, and it holds the nodes)
* server  -> one node of an experiment (public hostname, already deployed)
* reservation group -> ``cctl reservations`` (optional advance reservation, CloudLab only)

The helpers return Blazar-shaped dicts so `leases`, `status`, `renew` and `down`
treat both providers alike.
"""

from __future__ import annotations

import json
import math
import os
import time
from datetime import datetime, timezone
from functools import cached_property
from pathlib import Path
from typing import Any

from .config import Profile
from .errors import CctlError, NotFound, PolicyDenied

DEFAULT_PORTAL_URL = "https://boss.emulab.net:43794"
DEFAULT_PROFILE = "PortalProfiles/small-lan"
TOKEN_HINT = (
    "Log in to https://www.cloudlab.us, click your name (top right) -> 'Portal API Token', "
    "save the downloaded file next to the profile and point `token_file` at it. "
    "Tokens are valid for about two months; 'cctl config check' shows the expiry."
)

# Short names for `cctl reservations --cluster`. A full URN is accepted as well.
CLUSTERS = {
    "utah": "urn:publicid:IDN+utah.cloudlab.us+authority+cm",
    "wisc": "urn:publicid:IDN+wisc.cloudlab.us+authority+cm",
    "clemson": "urn:publicid:IDN+clemson.cloudlab.us+authority+cm",
    "apt": "urn:publicid:IDN+apt.emulab.net+authority+cm",
    "emulab": "urn:publicid:IDN+emulab.net+authority+cm",
    "mass": "urn:publicid:IDN+cloudlab.umass.edu+authority+cm",
}

_CLUSTER_NAMES = {urn: name for name, urn in CLUSTERS.items()}

FAILED_STATES = ("failed", "terminated", "terminating", "canceled", "cancelled")


def cluster_urn(name: str) -> str:
    if name.startswith("urn:"):
        return name
    try:
        return CLUSTERS[name.lower()]
    except KeyError:
        raise CctlError(f"unknown cluster '{name}'",
                        hint="known: " + ", ".join(CLUSTERS) + "; or pass a full urn:publicid:IDN+...+authority+cm")


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_token(profile: Profile) -> str:
    s = profile.settings
    if s.get("token"):
        return str(s["token"]).strip()
    path = Path(str(s.get("token_file") or f"{profile.name}.token")).expanduser()
    if not path.is_absolute():
        path = profile.path.parent / path
    if not path.exists():
        raise CctlError(f"profile '{profile.name}': token file not found: {path}", hint=TOKEN_HINT)
    text = path.read_text().strip()
    if text.startswith("{"):
        try:
            text = str(json.loads(text).get("token", "")).strip()
        except json.JSONDecodeError:
            pass
    if not text:
        raise CctlError(f"profile '{profile.name}': token file {path} is empty", hint=TOKEN_HINT)
    return text


def token_path(profile: Profile) -> Path | None:
    """Where the token lives on disk (None when it is inline in the profile)."""
    s = profile.settings
    if s.get("token"):
        return None
    path = Path(str(s.get("token_file") or f"{profile.name}.token")).expanduser()
    return path if path.is_absolute() else profile.path.parent / path


class CloudLabSite:
    kind = "cloudlab"

    def __init__(self, profile: Profile):
        profile.validate()
        self.profile = profile
        self.name = profile.name
        self.slug = profile.slug
        self.region = ""
        s = profile.settings
        self.url = str(s.get("portal_url") or DEFAULT_PORTAL_URL).rstrip("/")
        self.project = s.get("project")
        self.group = s.get("group")
        self.default_profile = str(s.get("profile") or DEFAULT_PROFILE)
        self.ssh_user = s.get("ssh_user")
        self.verify = s.get("verify_tls", True)

    def __repr__(self) -> str:
        return f"CloudLabSite({self.name})"

    # -- HTTP -------------------------------------------------------------
    @cached_property
    def http(self):
        import requests

        sess = requests.Session()
        sess.headers.update({"X-Api-Token": read_token(self.profile), "Accept": "application/json",
                             "User-Agent": "cctl"})
        sess.verify = self.verify
        return sess

    def request(self, method: str, path: str, *, params: dict | None = None, body: Any = None,
                elaborate: bool = False, what: str = "request") -> Any:
        headers = {"X-Api-Elaborate": "true"} if elaborate else {}
        params = {k: v for k, v in (params or {}).items() if v is not None} or None
        try:
            resp = self.http.request(method, self.url + path, params=params, json=body, headers=headers, timeout=120)
        except CctlError:
            raise
        except Exception as exc:  # noqa: BLE001 - connection errors, TLS, timeouts
            raise CctlError(f"{self.name}: {what} failed: {exc}") from exc
        if resp.status_code < 300:
            if resp.status_code == 204 or not resp.content:
                return None
            try:
                return resp.json()
            except ValueError:
                return resp.text
        try:
            data = resp.json()
            detail = data.get("error") or data.get("message") or data.get("detail") or json.dumps(data)
        except (ValueError, AttributeError):
            detail = (resp.text or "").strip()[:300]
        msg = f"{self.name}: {what} failed: HTTP {resp.status_code}: {detail}"
        if resp.status_code in (401, 403):
            raise PolicyDenied(msg, hint=TOKEN_HINT)
        if resp.status_code == 404:
            raise NotFound(msg)
        if resp.status_code == 429:
            raise CctlError(msg, hint="CloudLab is busy (load too high or too many experiments waiting); retry later")
        raise CctlError(msg)

    # -- identity ---------------------------------------------------------
    def token_info(self) -> dict[str, Any]:
        t = self.request("GET", "/tokens/this", what="token check") or {}
        return {"site": self.name, "provider": "cloudlab", "user": t.get("user"), "project": self.project,
                "roles": [t.get("role")] if t.get("role") else [], "scope": t.get("scope"),
                "expires": t.get("expires_at"), "issued": t.get("issued_at"), "portal": self.url}

    def refresh_token(self) -> dict[str, Any]:
        """Swap the token for a fresh one. The old token is revoked by the server,
        so the new one is written to disk before anything else can fail."""
        path = token_path(self.profile)
        if path is None:
            raise CctlError(f"{self.name}: token is inline in {self.profile.path}; move it to a token_file to refresh it")
        new = self.request("PUT", "/tokens/this/refresh", what="token refresh") or {}
        value = new.get("token")
        if not value:
            raise CctlError(f"{self.name}: token refresh returned no token: {new}")
        tmp = path.with_suffix(path.suffix + ".new")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(value + "\n")
        os.replace(tmp, path)
        self.http.headers["X-Api-Token"] = value
        return {"site": self.name, "token_file": str(path), "expires": new.get("expires_at")}

    # -- experiments ------------------------------------------------------
    def list_experiments(self, elaborate: bool = False) -> list[dict]:
        data = self.request("GET", "/experiments", elaborate=elaborate, what="experiment list") or {}
        return list(data.get("experiments", data) if isinstance(data, dict) else data)

    def get_experiment(self, exp_id: str) -> dict:
        exp = self.request("GET", f"/experiments/{exp_id}", elaborate=True, what=f"experiment get {exp_id}")
        return self.fill_hosts(exp)

    def fill_hosts(self, exp: dict) -> dict:
        """The experiment record carries '<notyet>' instead of node addresses; the
        real hostname, IP and hardware type are in the manifests. Fill them in."""
        nodes = [n for _, n in experiment_nodes(exp)]
        if not nodes or all(_real(n.get("hostname")) for n in nodes) or not exp.get("id"):
            return exp
        try:
            manifests = self.request("GET", f"/experiments/{exp['id']}/manifests", what="manifest get") or {}
        except CctlError:
            return exp
        found: dict[str, dict] = {}
        for xml in manifests.values() if isinstance(manifests, dict) else []:
            found.update(parse_manifest(xml))
        for n in nodes:
            info = found.get(n.get("client_id"))
            for key in ("hostname", "ipv4"):
                if not _real(n.get(key)):
                    n[key] = (info or {}).get(key)
            if info:
                n["hardware_type"] = info.get("hardware_type")
                n["fqdn"] = info.get("fqdn")
        return exp

    def create_experiment(self, body: dict) -> dict:
        return self.request("POST", "/experiments", body=body, what="experiment create")

    def extend_experiment(self, exp_id: str, expires_at: datetime, reason: str | None) -> dict:
        body = {"expires_at": iso(expires_at), "reason": reason or "extension requested through cctl"}
        return self.request("PUT", f"/experiments/{exp_id}", body=body, what="experiment extend")

    def terminate_experiment(self, exp_id: str) -> None:
        self.request("DELETE", f"/experiments/{exp_id}", what="experiment terminate")

    def node_action(self, exp_id: str, client_id: str, action: str) -> dict:
        return self.request("POST", f"/experiments/{exp_id}/node/{client_id}/{action}", what=f"node {action}")

    def wait_experiment(self, exp_id: str, timeout: int = 1800, interval: int = 20, log=None) -> dict:
        deadline = time.time() + timeout
        last = None
        while True:
            exp = self.get_experiment(exp_id)
            status = str(exp.get("status") or "").lower()
            if status != last and log:
                log(f"experiment {exp.get('name')} is {status or '?'}")
                last = status
            if status == "ready":
                return exp
            if status in FAILED_STATES:
                raise CctlError(f"experiment {exp.get('name')} ended in status {status}",
                                hint=f"details: {exp.get('url')}" if exp.get("url") else None)
            if time.time() > deadline:
                raise CctlError(f"timed out after {timeout}s waiting for experiment {exp.get('name')} (status {status})")
            time.sleep(interval)

    # -- cctl-shaped views --------------------------------------------------
    def list_leases(self) -> list[dict]:
        return [experiment_as_lease(e) for e in self.list_experiments()]

    def list_servers(self) -> list[dict]:
        rows = []
        for e in self.list_experiments(elaborate=True):
            if not experiment_nodes(e) and e.get("id"):
                try:
                    e = self.get_experiment(e["id"])
                except CctlError:
                    pass
            rows.extend(node_rows(self, self.fill_hosts(e)))
        return rows

    # -- reservation groups -------------------------------------------------
    def list_resgroups(self) -> list[dict]:
        data = self.request("GET", "/resgroups", elaborate=True, what="reservation list") or {}
        return list(data.get("resgroups", data) if isinstance(data, dict) else data)

    def create_resgroup(self, body: dict, hours: int | None) -> dict:
        return self.request("POST", "/resgroups", params={"duration": hours}, body=body, what="reservation create")

    def search_resgroup(self, body: dict, hours: int) -> dict:
        return self.request("POST", "/resgroups/search", params={"duration": hours}, body=body, what="reservation search")

    def delete_resgroup(self, resgroup_id: str) -> None:
        self.request("DELETE", f"/resgroups/{resgroup_id}", what="reservation delete")


# -- conversions ------------------------------------------------------------

def hours(seconds: float) -> int:
    """The API counts whole hours; round up so the user never gets less than asked."""
    return max(1, math.ceil(seconds / 3600))


def _real(value) -> bool:
    """False for missing values and for the API's '<notyet>' placeholder."""
    return bool(value) and not str(value).startswith("<")


def parse_manifest(xml: str) -> dict[str, dict]:
    """client_id -> {hostname, ipv4, fqdn, hardware_type} from a manifest rspec.
    `hostname` is the login host (the physical node), which is what ssh needs."""
    import html
    import xml.etree.ElementTree as ET

    if xml.lstrip().startswith("&lt;"):
        xml = html.unescape(xml)
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return {}
    out: dict[str, dict] = {}
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] != "node" or not node.get("client_id"):
            continue
        info: dict = {}
        for el in node.iter():
            tag = el.tag.rsplit("}", 1)[-1]
            if tag == "host":
                info["fqdn"], info["ipv4"] = el.get("name"), el.get("ipv4")
            elif tag == "login" and "hostname" not in info:
                info["hostname"] = el.get("hostname")
            elif tag == "hardware_type":
                info["hardware_type"] = el.get("name")
        info.setdefault("hostname", info.get("fqdn"))
        out[node.get("client_id")] = info
    return out


def experiment_nodes(exp: dict) -> list[tuple[dict, dict]]:
    """(aggregate, node) pairs. Aggregates are keyed by URN in the API."""
    aggs = exp.get("aggregates") or {}
    aggs = list(aggs.values()) if isinstance(aggs, dict) else list(aggs)
    return [(a, n) for a in aggs if isinstance(a, dict) for n in (a.get("nodes") or [])]


def experiment_as_lease(exp: dict) -> dict:
    b = exp.get("bindings") or {}
    typ = b.get("phystype") or None
    nodes = experiment_nodes(exp)
    count = b.get("nodeCount") or len(nodes) or None
    profile = "/".join(str(x) for x in (exp.get("profile_project"), exp.get("profile_name")) if x)
    what = f"{count or 1}x {typ}" if typ else (f"{count} node(s)" if count else "")
    resources = f"{what} [{profile}]".strip() if profile else what
    return {
        "id": exp.get("id"),
        "name": exp.get("name"),
        "status": exp.get("status"),
        "start_date": exp.get("started_at") or exp.get("start_at") or exp.get("created_at"),
        "end_date": exp.get("expires_at") or exp.get("stop_at"),
        "reservations": [],
        "project": exp.get("project"),
        "url": exp.get("url"),
        "_resources": resources or None,
        "_node_type": typ,
        "_source": "cloudlab",
    }


def node_rows(site: CloudLabSite, exp: dict) -> list[dict]:
    b = exp.get("bindings") or {}
    user = site.ssh_user or exp.get("creator")
    rows = []
    for agg, n in experiment_nodes(exp):
        host = n.get("hostname") if _real(n.get("hostname")) else None
        ip = n.get("ipv4") if _real(n.get("ipv4")) else None
        addr = host or ip
        rows.append({
            "site": site.name,
            "name": f"{exp.get('name')}:{n.get('client_id')}",
            "id": n.get("urn"),
            "status": n.get("status") or n.get("state"),
            "task_state": n.get("rawstate"),
            "floating_ip": ip,
            "floating_ips": [ip] if ip else [],
            "fixed_ip": None,
            "hostname": host,
            "image": b.get("osImage"),
            "image_id": None,
            "flavor": n.get("hardware_type") or b.get("phystype"),
            "key_name": None,
            "created": exp.get("created_at"),
            "ssh": f"{user}@{addr}" if user and addr else addr,
            "experiment": exp.get("name"),
            "experiment_id": exp.get("id"),
            "client_id": n.get("client_id"),
            "cluster": agg.get("name") or _CLUSTER_NAMES.get(agg.get("urn"), agg.get("urn")),
        })
    return rows
