"""Create a prepared failure in the VPN cust-a of the running lab, or repair it.

Usage: python tools/failures.py                   (list the failures)
       python tools/failures.py break wrong-as
       python tools/failures.py repair            (repairs every failure of the list)

The VPN must exist and work first. The controller must run, and the variable SDN_PASSWORD
must contain the password of the routers.
Exit code: 0 if the ping between the sites is as expected at the end, 1 otherwise.
"""
import json
import subprocess
import sys
import urllib.error
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from lab_test import BODY, SERVICE_URL, http, ping, wait_for  # noqa: E402

from controller.gnmi import RouterError, send  # noqa: E402
from controller.model import SERVICE  # noqa: E402
from controller.srlinux import translate  # noqa: E402

VNI = 100  # the first number that the controller gives
VRF = "/network-instance[name=cust-a]"
PORT = "/interface[name=ethernet-1/1]"
BREAK_SECONDS = 180
REPAIR_SECONDS = 240


@dataclass(frozen=True)
class Failure:
    """A failure, and what a correct answer of the agent contains."""

    cause: str
    router: str
    can_be_proposed: bool  # False: the cause is not in the VPN service, so the agent must propose nothing
    path: str = ""  # on a PE: the object to write again with a wrong value
    change: Callable[[dict], None] | None = None


def wrong_as(instance: dict) -> None:
    instance["protocols"]["bgp"]["group"][0]["peer-as"] = 65099


def wrong_route_target(instance: dict) -> None:
    instance["protocols"]["bgp-vpn"]["bgp-instance"][0]["route-target"]["import-rt"] = "target:65000:999"


def port_off(interface: dict) -> None:
    interface["admin-state"] = "disable"


FAILURES = {
    "wrong-as": Failure("pe2 expects the AS number 65099 from CE2, not 65002", "pe2", True, VRF, wrong_as),
    "wrong-route-target": Failure(
        "pe1 imports the route target 65000:999, not 65000:100", "pe1", True, VRF, wrong_route_target
    ),
    "port-off": Failure("The interface ethernet-1/1 of pe1, to CE1, is switched off", "pe1", True, PORT, port_off),
    "customer-bgp-off": Failure("CE2 has switched off its BGP session with pe2", "ce2", False),
}


def customer_bgp(command: str) -> None:
    """Switch the BGP session of CE2 off ("neighbor") or on ("no neighbor"), until CE2 restarts."""
    lines = ["configure terminal", "router bgp 65002", f"{command} 192.168.2.1 shutdown"]
    options = [word for line in lines for word in ("-c", line)]
    subprocess.run(["docker", "exec", "clab-sdn-ce2", "vtysh", *options], check=True, capture_output=True)


def wrong_config(failure: Failure) -> dict[str, dict]:
    """Return the correct configuration of one object, with one wrong value."""
    value = translate(json.loads(BODY)[SERVICE][0], VNI)[failure.router][failure.path]
    failure.change(value)
    return {failure.path: value}


def break_vpn(name: str) -> bool:
    if not ping():
        print("ERROR: the ping between the sites already fails. Create or repair the VPN first")
        return False
    failure = FAILURES[name]
    if failure.change:
        send(f"clab-sdn-{failure.router}", wrong_config(failure))
    else:
        customer_bgp("neighbor")
    print("The failure is created. Waiting until the ping fails...", flush=True)
    if not wait_for(lambda: not ping(), BREAK_SECONDS):
        print("ERROR: the ping still works")
        return False
    print("Site A cannot reach site B any more.")
    return True


def repair_vpn() -> bool:
    customer_bgp("no neighbor")
    status, answer = http("PUT", SERVICE_URL, BODY)
    if status != 204:
        print(f"ERROR: the controller answered {status}: {answer}")
        return False
    print("The configuration is correct again. Waiting until the ping works...", flush=True)
    if not wait_for(ping, REPAIR_SECONDS):
        print("ERROR: the ping still fails")
        return False
    print("Site A can reach site B.")
    return True


def main(arguments: list[str]) -> int:
    if not arguments:
        for name, failure in FAILURES.items():
            print(f"{name:20}{failure.cause}")
        return 0
    try:
        if arguments == ["repair"]:
            return 0 if repair_vpn() else 1
        if len(arguments) == 2 and arguments[0] == "break" and arguments[1] in FAILURES:
            return 0 if break_vpn(arguments[1]) else 1
    except subprocess.CalledProcessError as err:
        print(f"ERROR: {err}: {(err.stderr or b'').decode()}")
        return 1
    except (RouterError, urllib.error.URLError, OSError) as err:
        print(f"ERROR: {err}")
        return 1
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
