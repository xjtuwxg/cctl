from datetime import timedelta

import pytest

from cctl_cli import __version__, cli
from cctl_cli.config import parse_openrc, site_slug
from cctl_cli.errors import CctlError
from cctl_cli.timeutil import from_blazar, parse_duration


def test_version_flag(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--version"])
    assert capsys.readouterr().out.strip() == f"cctl {__version__}"


def test_durations():
    assert parse_duration("90m") == timedelta(minutes=90)
    assert parse_duration("2") == timedelta(hours=2)
    assert parse_duration("1w") == timedelta(weeks=1)
    with pytest.raises(CctlError):
        parse_duration("soon")


def test_dates_from_both_apis():
    assert from_blazar("2026-09-07T20:55:00.000000").hour == 20
    assert from_blazar("2026-09-07T20:55:00Z").tzinfo is not None
    assert from_blazar(None) is None


def test_openrc_is_parsed_not_sourced(tmp_path):
    rc = tmp_path / "uc.sh"
    rc.write_text('export OS_AUTH_URL="https://chi.uc.chameleoncloud.org:5000/v3"\n'
                  "export OS_REGION_NAME='CHI@UC' # comment\nrm -rf /tmp/never\n")
    env = parse_openrc(rc)
    assert env == {"OS_AUTH_URL": "https://chi.uc.chameleoncloud.org:5000/v3", "OS_REGION_NAME": "CHI@UC"}
    assert site_slug(env["OS_AUTH_URL"], "") == "uc"
    assert site_slug("https://kvm.tacc.chameleoncloud.org:5000/v3", "") == "kvm"


def _uc(name):
    from pathlib import Path

    from cctl_cli.config import Profile

    return Profile(name=name, path=Path(f"{name}.sh"),
                   env={"OS_AUTH_URL": "https://chi.uc.chameleoncloud.org:5000/v3", "OS_REGION_NAME": "CHI@UC"})


def test_site_name_wins_over_slug():
    from cctl_cli.config import select_profiles

    uc, other = _uc("uc"), _uc("app-cred-uc-unrestricted-openrc")
    assert select_profiles([other, uc], "uc") == [uc]
    assert select_profiles([other, uc], "app-cred-uc-unrestricted-openrc") == [other]
    assert select_profiles([other, uc], "UC") == [uc]


def test_slug_selects_every_profile_on_the_site():
    from cctl_cli.config import select_profiles

    a, b = _uc("uc-a"), _uc("uc-b")
    assert select_profiles([a, b], "uc") == [a, b]
    with pytest.raises(CctlError):
        select_profiles([a, b], "tacc")
