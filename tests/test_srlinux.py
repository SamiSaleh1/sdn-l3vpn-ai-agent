"""Tests of the translation to SR Linux."""
import json
from copy import deepcopy
from pathlib import Path

import pytest

from controller.model import SERVICE
from controller.srlinux import state_paths, to_cli, translate

ROOT = Path(__file__).resolve().parent.parent


def load(name: str) -> dict:
    return json.loads((ROOT / "examples" / f"{name}.json").read_text(encoding="utf-8"))[SERVICE][0]


@pytest.mark.parametrize("pe", ["pe1", "pe2"])
def test_same_as_the_configuration_written_by_hand(pe):
    by_hand = (ROOT / "lab" / "configs" / f"{pe}.cli").read_text(encoding="utf-8").splitlines()
    # The VPN part starts at the customer port. The lines before it are the core network.
    vpn_part = by_hand[by_hand.index("set / interface ethernet-1/1 admin-state enable"):]
    assert sorted(to_cli(translate(load("cust-a"), 100)[pe])) == sorted(vpn_part)


def test_static_routes():
    lines = to_cli(translate(load("cust-a-static"), 100)["pe1"])
    assert "set / network-instance cust-a-static static-routes route 172.16.1.0/24 next-hop-group customer" in lines
    assert (
        "set / network-instance cust-a-static next-hop-groups group customer nexthop 1 ip-address 192.168.1.2" in lines
    )
    assert not [line for line in lines if " protocols bgp " in line or "routing-policy" in line]


def test_vni_name_and_targets_come_from_the_service():
    service = deepcopy(load("cust-a"))
    service["vpn-id"] = "cust-b"
    profile = service["vpn-instance-profiles"]["vpn-instance-profile"][0]
    profile["rd-suffix"] = 7
    profile["address-family"][0]["vpn-targets"]["vpn-target"] = [
        {"id": 1, "route-targets": [{"route-target": "0:65000:8"}], "route-target-type": "import"},
        {"id": 2, "route-targets": [{"route-target": "1:10.0.0.9:9"}], "route-target-type": "export"},
    ]
    lines = to_cli(translate(service, 123)["pe2"])
    vpn = "set / network-instance cust-b protocols bgp-vpn bgp-instance 1"
    assert f"{vpn} route-distinguisher rd 10.0.0.3:7" in lines
    assert f"{vpn} route-target import-rt target:65000:8" in lines
    assert f"{vpn} route-target export-rt target:10.0.0.9:9" in lines
    assert "set / tunnel-interface vxlan1 vxlan-interface 123 ingress vni 123" in lines
    assert not [line for line in lines if "cust-a" in line]


def test_state_paths():
    assert state_paths(load("cust-a"))["pe2"] == [
        "/network-instance[name=cust-a]/oper-state",
        "/network-instance[name=cust-a]/protocols/bgp/neighbor[peer-address=192.168.2.2]/session-state",
    ]
    assert state_paths(load("cust-a-static"))["pe1"] == ["/network-instance[name=cust-a-static]/oper-state"]
