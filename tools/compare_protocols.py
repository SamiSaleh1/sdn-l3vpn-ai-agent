"""Write and read the description of a customer port with NETCONF and with gNMI.

Usage: python tools/compare_protocols.py examples/cust-a.json pe1
Needs SDN_PASSWORD, and the file known_hosts (see docs/netconf-gnmi.md).
The port keeps the description of the request at the end.
"""
import json
import statistics
import sys
import time
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from controller import gnmi, netconf  # noqa: E402
from controller.checks import accesses, check_service  # noqa: E402
from controller.gnmi import RouterError  # noqa: E402
from controller.model import InvalidRequest, load_model, read_service  # noqa: E402

TIMES = 5


def timed(action: Callable, *arguments: str) -> tuple[object, float]:
    start = time.perf_counter()
    return action(*arguments), time.perf_counter() - start


def compare(address: str, interface: str, final_text: str) -> bool:
    path = f"/interface[name={interface}]/description"
    write = {
        "NETCONF": lambda text: netconf.set_description(address, interface, text),
        "gNMI": lambda text: gnmi.send(address, replace={path: text}),
    }
    read = {
        "NETCONF": lambda: netconf.read_description(address, interface),
        "gNMI": lambda: next(iter(gnmi.read(address, [path], config_only=True)), None),
    }
    same = True
    durations = {(name, action): [] for name in write for action in ("write", "read")}
    for number in range(1, TIMES + 1):
        for name in write:
            text = f"test {number} written with {name}"
            durations[name, "write"].append(timed(write[name], text)[1])
            for reader in read:
                value, seconds = timed(read[reader])
                durations[reader, "read"].append(seconds)
                if value != text:
                    same = False
                    print(f"DIFFERENT  written: {text!r}  read with {reader}: {value!r}")
    print(f"\n{'':8} {'write':>8} {'read':>8}   (median, in seconds, connection included)")
    for name in write:
        medians = [statistics.median(durations[name, action]) for action in ("write", "read")]
        print(f"{name:8} {medians[0]:8.2f} {medians[1]:8.2f}")
    write["NETCONF"](final_text)
    print(f"\nFinal description, written with NETCONF, read with gNMI: {read['gNMI']()!r}")
    return same and read["gNMI"]() == final_text


def main(arguments: list[str]) -> int:
    if len(arguments) != 2:
        print(__doc__)
        return 1
    file, pe = arguments
    try:
        service = read_service(load_model(), json.loads(Path(file).read_text(encoding="utf-8")))
        inventory = json.loads((ROOT / "controller" / "inventory.json").read_text(encoding="utf-8"))
        check_service(service, inventory)
        port = next((access for name, access in accesses(service) if name == pe), None)
        if port is None:
            print(f"The request does not use {pe}")
            return 1
        text = f"{service.get('customer-name', service['vpn-id'])} - {port.get('description', port['id'])}"
        same = compare(inventory[pe]["address"], port["interface-id"], text)
    except (InvalidRequest, RouterError, ValueError, OSError) as err:
        print(f"ERROR: {err}")
        return 1
    print("Both protocols read the same values." if same else "The protocols do not agree.")
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
