"""Check L3VPN requests (JSON) against the RFC 9182 subset in yang/.

Usage: python tools/validate_l3nm.py examples/cust-a.json [more files]
Exit code: 0 if every file is valid, 1 otherwise.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from controller.model import InvalidRequest, load_model, read_service  # noqa: E402


def main(files: list[str]) -> int:
    if not files:
        print(__doc__)
        return 1
    model = load_model()
    failed = False
    for name in files:
        try:
            read_service(model, json.loads(Path(name).read_text(encoding="utf-8")))
            print(f"VALID    {name}")
        except (InvalidRequest, ValueError, OSError) as err:
            failed = True
            print(f"INVALID  {name}\n         {err}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
