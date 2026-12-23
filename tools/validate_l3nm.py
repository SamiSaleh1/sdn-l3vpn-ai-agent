"""Check L3VPN requests (JSON) against the RFC 9182 subset in yang/.

Usage: python tools/validate_l3nm.py examples/cust-a.json [more files]
Exit code: 0 if every file is valid, 1 otherwise.
"""
import json
import sys
from pathlib import Path

from yangson import DataModel
from yangson.enumerations import ContentType, ValidationScope
from yangson.exceptions import YangsonException

YANG_DIR = Path(__file__).resolve().parent.parent / "yang"


def load_model() -> DataModel:
    return DataModel.from_file(str(YANG_DIR / "yang-library.json"), [str(YANG_DIR)])


def check(model: DataModel, request: dict) -> None:
    """Raise a YangsonException if the request is not valid."""
    instance = model.from_raw(request)
    # ContentType.config refuses read-only fields such as oper-status.
    instance.validate(ValidationScope.all, ContentType.config)


def main(files: list[str]) -> int:
    if not files:
        print(__doc__)
        return 1
    model = load_model()
    failed = False
    for name in files:
        try:
            check(model, json.loads(Path(name).read_text(encoding="utf-8")))
            print(f"VALID    {name}")
        except (YangsonException, ValueError, OSError) as err:
            failed = True
            print(f"INVALID  {name}\n         {type(err).__name__}: {err}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
