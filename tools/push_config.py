"""Send a VPN request to one PE with gNMI, or remove it from this PE.

Usage: python tools/push_config.py examples/cust-a.json pe1 [--delete]
The variable SDN_PASSWORD must contain the password of the router.
Exit code: 0 if the router accepted the change, 1 otherwise.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from controller.checks import check_service  # noqa: E402
from controller.gnmi import RouterError, send  # noqa: E402
from controller.model import InvalidRequest, load_model, read_service  # noqa: E402
from controller.srlinux import paths_to_delete, translate  # noqa: E402

VNI = 100  # the first number that the controller gives


def main(arguments: list[str]) -> int:
    names = [argument for argument in arguments if argument != "--delete"]
    if len(names) != 2:
        print(__doc__)
        return 1
    file, pe = names
    try:
        service = read_service(load_model(), json.loads(Path(file).read_text(encoding="utf-8")))
        inventory = json.loads((ROOT / "controller" / "inventory.json").read_text(encoding="utf-8"))
        check_service(service, inventory)
        config = translate(service, VNI).get(pe)
        if config is None:
            print(f"The request does not use {pe}")
            return 1
        if "--delete" in arguments:
            replace, delete = {}, paths_to_delete(config)
        else:
            replace, delete = config, []
        for path in delete:
            print(f"delete   {path}")
        for path in replace:
            print(f"replace  {path}")
        send(inventory[pe]["address"], replace, delete)  # one router: no confirmation needed
    except (InvalidRequest, RouterError, ValueError, OSError) as err:
        print(f"ERROR: {err}")
        return 1
    print(f"{pe} accepted the change")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
