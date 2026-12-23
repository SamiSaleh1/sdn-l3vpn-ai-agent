"""Full test of the VPN examples/cust-a.json on the running lab (about 5 minutes).

Usage, on the machine of the lab, while the controller runs in another window:
    python tools/lab_test.py
The variable SDN_PASSWORD must contain the password of the routers.
Exit code: 0 if every check passed, 1 otherwise.
"""
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from controller.api import SERVICES_URL  # noqa: E402
from controller.gnmi import CONNECT_SECONDS, ROLLBACK_SECONDS, RouterError, read  # noqa: E402
from controller.model import SERVICE  # noqa: E402
from controller.srlinux import paths_to_delete, translate  # noqa: E402

URL = f"http://127.0.0.1:8000{SERVICES_URL}"
BODY = (ROOT / "examples" / "cust-a.json").read_bytes()
SERVICE_URL = f"{URL}/vpn-service=cust-a"


class CheckFailed(Exception):
    pass


def check(name: str, passed: bool, detail: object = "") -> None:
    print(f"{'PASS' if passed else 'FAIL'}  {name}" + ("" if passed else f"  {detail}"), flush=True)
    if not passed:
        raise CheckFailed


def http(method: str, url: str, body: bytes | None = None) -> tuple[int, str]:
    request = urllib.request.Request(url, data=body, method=method)
    try:
        with urllib.request.urlopen(request, timeout=300) as answer:
            return answer.status, answer.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()


def ping() -> bool:
    """Ping from the site of CE1 to the site of CE2."""
    command = "docker exec clab-sdn-ce1 ping -c 3 -W 2 -I 172.16.1.1 172.16.2.1"
    return subprocess.run(command.split(), capture_output=True).returncode == 0


def wait_for(condition: Callable[[], bool], seconds: int) -> bool:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            return False
        time.sleep(3)
    return True


def is_up() -> bool:
    status, answer = http("GET", SERVICE_URL)
    return status == 200 and '"ietf-vpn-common:op-up"' in answer


def snapshot() -> dict[str, list]:
    """Read the parts of the PEs' configuration that the VPN uses."""
    inventory = json.loads((ROOT / "controller" / "inventory.json").read_text(encoding="utf-8"))
    config = translate(json.loads(BODY)[SERVICE][0], 100)

    def read_config(pe: str, path: str) -> list:
        address = inventory[pe]["address"]
        return read(address, [path], config_only=True, connect_seconds=CONNECT_SECONDS)

    return {pe: [read_config(pe, path) for path in paths_to_delete(config[pe])] for pe in config}


def run() -> None:
    status, answer = http("GET", URL)
    empty = status == 200 and json.loads(answer)["ietf-l3vpn-ntw:vpn-services"]["vpn-service"] == []
    check("The controller has no VPN at the start", empty, answer)
    check("The ping fails without a VPN", not ping(), "a VPN is already on the routers")
    before = snapshot()

    print("\n1. Create the VPN")
    start = time.monotonic()
    status, answer = http("POST", URL, BODY)
    check("The controller answers 201", status == 201, answer)
    check("The status becomes op-up", wait_for(is_up, 240), http("GET", SERVICE_URL)[1][-200:])
    check("The ping from CE1 to CE2 works", wait_for(ping, 60))
    print(f"      (working after {time.monotonic() - start:.0f} seconds)")
    time.sleep(max(0, start + ROLLBACK_SECONDS + 10 - time.monotonic()))
    check(f"The ping still works after {ROLLBACK_SECONDS} seconds: the change was confirmed", ping())

    print("\n2. Delete the VPN")
    status, answer = http("DELETE", SERVICE_URL)
    check("The controller answers 204", status == 204, answer)
    check("The controller does not know the VPN any more", http("GET", SERVICE_URL)[0] == 404)
    check("The ping fails", not ping())
    after = snapshot()
    check("Both PEs have the same configuration as before", after == before, f"{before} -> {after}")

    print("\n3. Create the VPN while PE2 does not answer")
    subprocess.run(["docker", "pause", "clab-sdn-pe2"], check=True, capture_output=True)
    try:
        status, answer = http("POST", URL, BODY)
    finally:
        subprocess.run(["docker", "unpause", "clab-sdn-pe2"], check=True, capture_output=True)
    check("The controller answers 500", status == 500 and "operation-failed" in answer, answer)
    check("The controller does not know the VPN", http("GET", SERVICE_URL)[0] == 404)
    after = snapshot()
    check("Both PEs have the same configuration as before", after == before, f"{before} -> {after}")


def main() -> int:
    try:
        run()
    except CheckFailed:
        print("\nThe test stopped at the first failure.")
        return 1
    except (RouterError, OSError, subprocess.CalledProcessError) as err:
        print(f"\nERROR: {err}")
        return 1
    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
