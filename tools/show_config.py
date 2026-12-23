"""Show the SR Linux configuration of a VPN request. Nothing is sent to a router.

Usage: python tools/show_config.py examples/cust-a.json [--compare]
--compare: compare with the configuration written by hand in lab/configs/.
Exit code: 0 if everything is correct, 1 otherwise.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from controller.checks import check_service  # noqa: E402
from controller.model import InvalidRequest, load_model, read_service  # noqa: E402
from controller.srlinux import to_cli, translate  # noqa: E402

VNI = 100  # the first number that the controller gives


def main(arguments: list[str]) -> int:
    files = [argument for argument in arguments if argument != "--compare"]
    if len(files) != 1:
        print(__doc__)
        return 1
    try:
        service = read_service(load_model(), json.loads(Path(files[0]).read_text(encoding="utf-8")))
        inventory = json.loads((ROOT / "controller" / "inventory.json").read_text(encoding="utf-8"))
        check_service(service, inventory)
    except (InvalidRequest, ValueError, OSError) as err:
        print(f"INVALID: {err}")
        return 1
    different = False
    for pe, config in translate(service, VNI).items():
        lines = to_cli(config)
        if "--compare" not in arguments:
            print(f"# {pe}", *lines, "", sep="\n")
            continue
        by_hand = (ROOT / "lab" / "configs" / f"{pe}.cli").read_text(encoding="utf-8").splitlines()
        missing = [line for line in lines if line not in by_hand]
        different = different or bool(missing)
        print(f"{pe}: {len(lines) - len(missing)} of {len(lines)} lines are in lab/configs/{pe}.cli")
        for line in missing:
            print(f"  not in the file: {line}")
    return 1 if different else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
