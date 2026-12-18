"""CloudLab provider against a fake Portal API (no network)."""

import json

import pytest

from cctl_cli import cli
from cctl_cli.cloudlab import CloudLabSite
from cctl_cli.config import load_profiles

EXP = {
    "id": "11111111-2222-3333-4444-555555555555", "name": "exp1", "project": "proj", "creator": "alice",
    "profile_name": "small-lan", "profile_project": "PortalProfiles", "status": "ready",
    "created_at": "2026-12-18T10:00:00Z", "started_at": "2026-12-18T10:05:00Z", "expires_at": "2099-01-01T00:00:00Z",
    "bindings": {"nodeCount": "2", "phystype": "d430"}, "url": "https://www.cloudlab.us/status.php?uuid=1",
    "aggregates": {"urn:publicid:IDN+emulab.net+authority+cm": {
        "urn": "urn:publicid:IDN+emulab.net+authority+cm", "name": "emulab", "status": "ready",
        "nodes": [{"urn": "urn:n0", "client_id": "node0", "hostname": "pc1.emulab.net", "ipv4": "155.98.36.1", "status": "ready"},
                  {"urn": "urn:n1", "client_id": "node1", "hostname": "pc2.emulab.net", "ipv4": "155.98.36.2", "status": "ready"}]}},
}


class Resp:
    def __init__(self, status=200, data=None):
        self.status_code, self._data = status, data
        self.content = b"" if data is None else json.dumps(data).encode()
        self.text = self.content.decode()

    def json(self):
        if self._data is None:
            raise ValueError
        return self._data


class FakeHTTP:
    def __init__(self):
        self.calls, self.headers = [], {}
        self.routes = {
            ("GET", "/experiments"): Resp(200, {"experiments": [EXP]}),
            ("GET", f"/experiments/{EXP['id']}"): Resp(200, EXP),
            ("POST", "/experiments"): Resp(201, dict(EXP, name="new", status="created", aggregates={})),
            ("PUT", f"/experiments/{EXP['id']}"): Resp(200, dict(EXP, expires_at="2099-02-01T00:00:00Z")),
            ("DELETE", f"/experiments/{EXP['id']}"): Resp(204),
            ("GET", "/tokens/this"): Resp(200, {"user": "alice", "role": "user", "expires_at": "2099-01-01T00:00:00Z"}),
            ("POST", "/resgroups/search"): Resp(200, {"start_at": "2099-01-01T00:00:00Z", "expires_at": "2099-01-02T00:00:00Z"}),
        }

    def request(self, method, url, params=None, json=None, headers=None, timeout=None):
        path = url.split(":43794", 1)[1]
        self.calls.append({"method": method, "path": path, "params": params, "json": json, "headers": headers})
        return self.routes.get((method, path), Resp(404, {"code": 404, "error": "No such thing"}))


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    (tmp_path / "cloudlab.toml").write_text('provider = "cloudlab"\nproject = "proj"\n')
    (tmp_path / "cloudlab.token").write_text("secret-token\n")
    (tmp_path / "config.toml").write_text('[defaults]\nimage = "CC-Ubuntu24.04"\n')
    monkeypatch.delenv("CCTL_CONFIG_DIR", raising=False)
    http = FakeHTTP()
    monkeypatch.setattr(CloudLabSite, "http", http)

    def _run(*argv):
        rc = cli.main(["--config-dir", str(tmp_path), *argv])
        out = capsys.readouterr()
        return rc, out.out, out.err

    _run.http = http
    _run.dir = tmp_path
    return _run


def test_profile_loading(run):
    (p,) = load_profiles(run.dir)  # config.toml is not a site
    assert (p.name, p.kind, p.slug, p.settings["project"]) == ("cloudlab", "cloudlab", "cloudlab", "proj")


def test_token_file_and_header(tmp_path):
    (tmp_path / "cl.toml").write_text('provider = "cloudlab"\ntoken_file = "t.json"\n')
    (tmp_path / "t.json").write_text('{"token": "abc"}')
    site = CloudLabSite(load_profiles(tmp_path)[0])
    assert site.http.headers["X-Api-Token"] == "abc"


def test_leases_and_status(run):
    rc, out, _ = run("leases", "--json")
    (lease,) = json.loads(out)
    assert rc == 0 and lease["name"] == "exp1" and lease["site"] == "cloudlab"
    assert lease["node_type"] == "d430" and lease["resources"].startswith("2x d430")
    assert lease["end"].startswith("2099-01-01")

    rc, out, _ = run("status", "--json")
    data = json.loads(out)
    assert [s["name"] for s in data["servers"]] == ["exp1:node0", "exp1:node1"]
    assert data["servers"][0]["ssh"] == "alice@pc1.emulab.net"
    assert data["servers"][0]["floating_ip"] == "155.98.36.1"


def test_up_dry_run_maps_flags(run):
    rc, out, _ = run("up", "-s", "cloudlab", "-t", "d430", "-c", "2", "-d", "90m", "-n", "exp2",
                     "-i", "UBUNTU24-64-STD", "--param", "linkSpeed=0", "--dry-run", "--json")
    req = json.loads(out)["request"]
    assert rc == 0
    assert req == {
        "name": "exp2", "project": "proj", "profile_name": "small-lan", "profile_project": "PortalProfiles",
        "duration": 2,  # 90 minutes rounds up to whole hours
        "bindings": {"phystype": "d430", "nodeCount": "2", "linkSpeed": "0",
                     "osImage": "urn:publicid:IDN+emulab.net+image+emulab-ops//UBUNTU24-64-STD"},
    }
    assert not run.http.calls  # dry run talks to nobody


def test_create_does_not_send_chameleon_default_image(run):
    rc, out, _ = run("leases", "create", "-s", "cloudlab", "-t", "m510", "-n", "new", "--json")
    post = next(c for c in run.http.calls if c["method"] == "POST")
    assert rc == 0 and post["path"] == "/experiments"
    assert post["json"]["bindings"] == {"phystype": "m510", "nodeCount": "1"}
    assert "duration" not in post["json"] and "start_at" not in post["json"]
    assert json.loads(out)["name"] == "new"


def test_chameleon_only_flags_rejected(run):
    rc, _, err = run("leases", "create", "-s", "cloudlab", "-t", "d430", "--fip", "1", "--json")
    assert rc == 1 and "--fip" in json.loads(err)["error"]


def test_renew_extends_experiment(run):
    rc, out, _ = run("leases", "renew", "exp1", "--until", "2099-02-01 00:00", "--reason", "paper deadline", "--json")
    put = next(c for c in run.http.calls if c["method"] == "PUT")
    assert rc == 0 and put["json"]["reason"] == "paper deadline" and put["json"]["expires_at"].startswith("2099-0")
    assert json.loads(out)[0]["end"].startswith("2099-02-01")


def test_down_needs_yes_then_terminates(run):
    rc, _, err = run("down", "exp1", "--json")
    assert rc == 1 and "--yes" in err
    assert not [c for c in run.http.calls if c["method"] == "DELETE"]
    rc, out, _ = run("down", "exp1", "-y", "--json")
    assert rc == 0 and json.loads(out)["lease"] == EXP["id"]
    assert [c["path"] for c in run.http.calls if c["method"] == "DELETE"] == [f"/experiments/{EXP['id']}"]


def test_reboot_node(run):
    run.http.routes[("POST", f"/experiments/{EXP['id']}/node/node1/reboot")] = Resp(200, {"client_id": "node1"})
    rc, _, _ = run("servers", "reboot", "exp1:node1")
    assert rc == 0
    assert run.http.calls[-1]["path"] == f"/experiments/{EXP['id']}/node/node1/reboot"


def test_chameleon_only_commands_explain(run):
    rc, _, err = run("ips", "--json")
    assert rc == 1 and "chameleon" in json.loads(err)["error"]
    rc, _, err = run("servers", "create", "-s", "cloudlab", "--json")
    assert rc == 1 and "cctl up" in json.loads(err)["hint"]


def test_errors_map_to_exit_codes(run):
    run.http.routes[("GET", "/experiments")] = Resp(401, {"error": "Token has been revoked"})
    rc, _, err = run("leases", "--json")
    assert "revoked" in err  # listing degrades to a warning per site
    rc, _, err = run("leases", "show", "nope", "--json")
    assert rc == 4


def test_reservation_search_and_create_dry_run(run):
    rc, out, _ = run("reservations", "search", "-t", "d430", "-c", "4", "--cluster", "emulab", "-d", "2d", "--json")
    call = run.http.calls[-1]
    assert rc == 0 and call["params"] == {"duration": 48}
    assert call["json"]["nodetypes"]["nodetypes"] == [
        {"urn": "urn:publicid:IDN+emulab.net+authority+cm", "nodetype": "d430", "count": 4}]
    assert json.loads(out)["start"].startswith("2099-01-01")

    n = len(run.http.calls)
    rc, out, _ = run("reservations", "create", "-t", "d430", "--cluster", "emulab", "-d", "1d",
                     "--reason", "class demo", "--dry-run", "--json")
    assert rc == 0 and json.loads(out)["request"]["reason"] == "class demo" and len(run.http.calls) == n


def test_config_check(run):
    rc, out, _ = run("config", "check", "--json")
    (row,) = json.loads(out)
    assert rc == 0 and row["user"] == "alice" and row["api"] == "ok" and row["experiments"] == 1


def test_refresh_token_rewrites_file(run):
    run.http.routes[("PUT", "/tokens/this/refresh")] = Resp(201, {"token": "fresh", "expires_at": "2099-03-01T00:00:00Z"})
    rc, _, _ = run("config", "refresh-token", "--json")
    path = run.dir / "cloudlab.token"
    assert rc == 0 and path.read_text() == "fresh\n" and (path.stat().st_mode & 0o777) == 0o600


MANIFEST = """<rspec xmlns="http://www.geni.net/resources/rspec/3" xmlns:emulab="http://www.protogeni.net/resources/rspec/ext/emulab/1" type="manifest">
  <node client_id="node0" component_id="urn:publicid:IDN+utah.cloudlab.us+node+ms1026">
    <sliver_type name="raw-pc"/><hardware_type name="m510"/>
    <emulab:vnode name="ms1026" hardware_type="m510"/>
    <host name="node0.exp1.proj-PG0.utah.cloudlab.us" ipv4="128.110.217.141"/>
    <services><login authentication="ssh-keys" hostname="ms1026.utah.cloudlab.us" port="22" username="alice"/>
              <login authentication="ssh-keys" hostname="ms1026.utah.cloudlab.us" port="22" username="bob"/></services>
  </node>
</rspec>"""


def test_placeholder_hosts_are_filled_from_manifest(run):
    """The live API answers '<notyet>' for hostname/ipv4; the manifest has the truth."""
    urn = "urn:publicid:IDN+utah.cloudlab.us+authority+cm"
    exp = dict(EXP, bindings={"nodeCount": "1"}, aggregates={urn: {"urn": urn, "name": None, "status": "ready", "nodes": [
        {"urn": urn, "client_id": "node0", "hostname": "<notyet>", "ipv4": "<notyet>", "status": "ready"}]}})
    run.http.routes[("GET", "/experiments")] = Resp(200, {"experiments": [exp]})
    run.http.routes[("GET", f"/experiments/{EXP['id']}/manifests")] = Resp(200, {urn: MANIFEST})
    rc, out, _ = run("servers", "--json")
    (row,) = json.loads(out)
    assert rc == 0 and row["ssh"] == "alice@ms1026.utah.cloudlab.us"
    assert (row["floating_ip"], row["flavor"], row["cluster"]) == ("128.110.217.141", "m510", "utah")


def test_placeholder_without_manifest_gives_no_address(run):
    urn = "urn:publicid:IDN+utah.cloudlab.us+authority+cm"
    exp = dict(EXP, aggregates={urn: {"urn": urn, "nodes": [{"client_id": "node0", "hostname": "<notyet>", "ipv4": "<notyet>"}]}})
    run.http.routes[("GET", "/experiments")] = Resp(200, {"experiments": [exp]})
    rc, out, _ = run("servers", "--json")
    (row,) = json.loads(out)
    assert rc == 0 and row["floating_ip"] is None and row["hostname"] is None and row["ssh"] is None
