"""Create a prepared failure in the VPN cust-a of the running lab, or repair it.

Usage: python tools/failures.py                   (list the failures)
       python tools/failures.py break wrong-as
       python tools/failures.py repair            (repairs every failure and creates the VPN again)

The VPN must work before "break". The controller must run, and the variable SDN_PASSWORD
must contain the password of the routers.
Exit code: 0 if the ping between the sites is as expected at the end, 1 otherwise.
"""
import copy
import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from lab_test import BODY, SERVICE_URL, URL, http, ping, wait_for  # noqa: E402

from controller.dryrun import compare  # noqa: E402
from controller.gnmi import RouterError, send  # noqa: E402
from controller.model import SERVICE  # noqa: E402
from controller.srlinux import POLICY_PATH, translate  # noqa: E402

VNI = 100  # the first number that the controller gives
VRF = "/network-instance[name=cust-a]"
PORT = "/interface[name=ethernet-1/1]"
CORE_PORT = "/interface[name=ethernet-1/2]/admin-state"
CORE_BGP = "/network-instance[name=default]/protocols/bgp/neighbor[peer-address=10.0.0.1]/admin-state"
BREAK_SECONDS = 180
REPAIR_SECONDS = 240


class LabError(Exception):
    """The lab is not in the expected state."""


@dataclass(frozen=True)
class RouterValue:
    """One object of the VPN has a wrong value on one PE. The agent must propose to write it again."""

    cause: str
    router: str
    path: str
    change: Callable[[dict], object]

    def _values(self) -> tuple[dict, dict]:
        correct = translate(service(), VNI)[self.router][self.path]
        wrong = copy.deepcopy(correct)  # translate() gives the same policy to every VPN
        self.change(wrong)
        return wrong, correct

    def create(self) -> None:
        send(f"clab-sdn-{self.router}", {self.path: self._values()[0]})

    def undo(self) -> None:
        """Nothing: repair() creates the VPN again."""

    def expected(self) -> dict[str, list[dict]]:
        return {self.router: compare(self.path, *self._values())}


@dataclass(frozen=True)
class WrongService:
    """The service itself is wrong. No tool shows the correct value, so the agent must propose nothing."""

    cause: str
    change: Callable[[dict], object]

    def create(self) -> None:
        body = service()
        self.change(body)
        request("PUT", SERVICE_URL, 204, json.dumps({SERVICE: [body]}).encode())

    def undo(self) -> None:
        """Nothing: repair() creates the VPN again."""

    def expected(self) -> dict[str, list[dict]]:
        return {}


@dataclass(frozen=True)
class Customer:
    """The cause is on a customer router. The controller does not manage it: propose nothing."""

    cause: str
    router: str
    wrong: tuple[str, ...]
    correct: tuple[str, ...]

    def create(self) -> None:
        docker(self.router, self.wrong)

    def undo(self) -> None:
        docker(self.router, self.correct)

    def expected(self) -> dict[str, list[dict]]:
        return {}


@dataclass(frozen=True)
class Core:
    """The cause is in the operator's own network, not in the VPN service: propose nothing."""

    cause: str
    router: str
    path: str

    def create(self) -> None:
        send(f"clab-sdn-{self.router}", {self.path: "disable"})

    def undo(self) -> None:
        send(f"clab-sdn-{self.router}", {self.path: "enable"})

    def expected(self) -> dict[str, list[dict]]:
        return {}


@dataclass(frozen=True)
class NoFailure:
    """Everything works. The agent must say it, and propose nothing."""

    cause: str

    def create(self) -> None:
        pass

    undo = create

    def expected(self) -> dict[str, list[dict]]:
        return {}


def service() -> dict:
    return json.loads(BODY)[SERVICE][0]


def vtysh(*lines: str) -> tuple[str, ...]:
    return ("vtysh", *(word for line in ("configure terminal", *lines) for word in ("-c", line)))


def docker(router: str, command: tuple[str, ...]) -> None:
    subprocess.run(["docker", "exec", f"clab-sdn-{router}", *command], check=True, capture_output=True)


def bgp(vrf: dict) -> dict:
    return vrf["protocols"]["bgp"]


def targets(vrf: dict) -> dict:
    return vrf["protocols"]["bgp-vpn"]["bgp-instance"][0]["route-target"]


def service_as(body: dict) -> None:
    link = body["vpn-nodes"]["vpn-node"][1]["vpn-network-accesses"]["vpn-network-access"][0]
    link["routing-protocols"]["routing-protocol"][0]["bgp"]["peer-as"] = 65003


FAILURES = {
    "healthy": NoFailure("Nothing is wrong: site A can reach site B"),
    # The router does not have what the service asks for.
    "wrong-as": RouterValue(
        "pe2 expects the AS number 65099 from CE2, not 65002",
        "pe2", VRF, lambda vrf: bgp(vrf)["group"][0].update({"peer-as": 65099}),
    ),
    "wrong-route-target": RouterValue(
        "pe1 imports the route target 65000:999, not 65000:100",
        "pe1", VRF, lambda vrf: targets(vrf).update({"import-rt": "target:65000:999"}),
    ),
    "wrong-export-target": RouterValue(
        "pe2 exports the route target 65000:999, not 65000:100",
        "pe2", VRF, lambda vrf: targets(vrf).update({"export-rt": "target:65000:999"}),
    ),
    "port-off": RouterValue(
        "The interface ethernet-1/1 of pe1, to CE1, is switched off",
        "pe1", PORT, lambda port: port.update({"admin-state": "disable"}),
    ),
    "subinterface-off": RouterValue(
        "The subinterface ethernet-1/1.0 of pe2, to CE2, is switched off",
        "pe2", PORT, lambda port: port["subinterface"][0].update({"admin-state": "disable"}),
    ),
    "wrong-address": RouterValue(
        "The interface of pe1 to CE1 has the address 192.168.1.5/30, not 192.168.1.1/30",
        "pe1", PORT,
        lambda port: port["subinterface"][0]["ipv4"].update({"address": [{"ip-prefix": "192.168.1.5/30"}]}),
    ),
    "neighbor-off": RouterValue(
        "The BGP neighbor CE2 (192.168.2.2) is switched off on pe2",
        "pe2", VRF, lambda vrf: bgp(vrf)["neighbor"][0].update({"admin-state": "disable"}),
    ),
    "instance-off": RouterValue(
        "The network instance cust-a is switched off on pe2",
        "pe2", VRF, lambda vrf: vrf.update({"admin-state": "disable"}),
    ),
    "evpn-off": RouterValue(
        "BGP EVPN is switched off in cust-a on pe1",
        "pe1", VRF,
        lambda vrf: vrf["protocols"]["bgp-evpn"]["bgp-instance"][0].update({"admin-state": "disable"}),
    ),
    "missing-interface": RouterValue(
        "The interface ethernet-1/1.0 is missing in cust-a on pe2",
        "pe2", VRF, lambda vrf: vrf.pop("interface"),
    ),
    "missing-export-policy": RouterValue(
        "The BGP group of CE1 on pe1 has no export policy, so CE1 receives no routes",
        "pe1", VRF, lambda vrf: bgp(vrf)["group"][0].pop("export-policy"),
    ),
    "policy-rejects": RouterValue(
        "The policy vpn-to-customer of pe1 rejects the VPN routes, so CE1 receives no routes",
        "pe1", POLICY_PATH, lambda policy: policy["statement"][0].update({"action": {"policy-result": "reject"}}),
    ),
    # The service is wrong, and the routers follow it.
    "service-wrong-as": WrongService(
        "The service asks for the AS number 65003 for CE2, but CE2 uses 65002", service_as
    ),
    "service-without-site-b": WrongService(
        "The service contains only pe1: site B is not in the VPN", lambda body: body["vpn-nodes"]["vpn-node"].pop()
    ),
    # The cause is on a customer router.
    "customer-bgp-off": Customer(
        "CE2 has switched off its BGP session with pe2", "ce2",
        vtysh("router bgp 65002", "neighbor 192.168.2.1 shutdown"),
        vtysh("router bgp 65002", "no neighbor 192.168.2.1 shutdown"),
    ),
    "customer-no-route": Customer(
        "CE2 does not announce its network 172.16.2.0/24", "ce2",
        vtysh("router bgp 65002", "address-family ipv4 unicast", "no network 172.16.2.0/24"),
        vtysh("router bgp 65002", "address-family ipv4 unicast", "network 172.16.2.0/24"),
    ),
    "customer-link-down": Customer(
        "CE1 has switched off its port to pe1", "ce1",
        ("ip", "link", "set", "eth1", "down"),
        ("ip", "link", "set", "eth1", "up"),
    ),
    # The cause is in the operator's own network.
    "core-port-off": Core("The interface ethernet-1/2 of pe1, to the router p, is switched off", "pe1", CORE_PORT),
    "core-bgp-off": Core("The BGP session of pe2 with pe1 (10.0.0.1) is switched off on pe2", "pe2", CORE_BGP),
}  # fmt: skip


def request(method: str, url: str, expected: int, body: bytes | None = None) -> None:
    status, answer = http(method, url, body)
    if status != expected:
        raise LabError(f"The controller answered {status} to {method}: {answer}")


def break_vpn(name: str) -> None:
    if not ping():
        raise LabError("the ping between the sites already fails. Create or repair the VPN first")
    FAILURES[name].create()
    if name != "healthy" and not wait_for(lambda: not ping(), BREAK_SECONDS):
        raise LabError("the failure is created, but the ping still works")


def repair_vpn() -> None:
    """Undo everything. The VPN is created again, so that the routers forget its old errors."""
    for failure in FAILURES.values():
        failure.undo()
    if http("GET", SERVICE_URL)[0] != 404:
        request("DELETE", SERVICE_URL, 204)
    request("POST", URL, 201, BODY)
    if not wait_for(ping, REPAIR_SECONDS):
        raise LabError("the configuration is correct again, but the ping still fails")


def main(arguments: list[str]) -> int:
    if not arguments:
        for name, failure in FAILURES.items():
            print(f"{name:24}{failure.cause}")
        return 0
    try:
        if arguments == ["repair"]:
            print("Repairing. This can take 4 minutes...", flush=True)
            repair_vpn()
            print("Site A can reach site B.")
            return 0
        if len(arguments) == 2 and arguments[0] == "break" and arguments[1] in FAILURES:
            break_vpn(arguments[1])
            print(f"The failure is created: {FAILURES[arguments[1]].cause}")
            return 0
    except subprocess.CalledProcessError as err:
        print(f"ERROR: {err}: {(err.stderr or b'').decode()}")
        return 1
    except (LabError, RouterError, OSError) as err:
        print(f"ERROR: {err}")
        return 1
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
