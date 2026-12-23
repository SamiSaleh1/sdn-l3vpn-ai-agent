"""Every example must be accepted or refused as its folder says."""
import json
from pathlib import Path

import pytest

from controller.model import InvalidRequest, load_model, read_service

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
MODEL = load_model()

# Text that must appear in the error, so that each file is refused for its own reason.
REASONS = {
    "dhcp-addressing": "Only static addressing",
    "missing-ne-id": "expected 'ne-id'",
    "missing-peer-as": "expected 'peer-as'",
    "no-node": "too-few-elements",
    "read-only-status": "not-allowed: oper-status",
    "unknown-profile": "instance-required",
    "unsupported-hub-spoke": "Only the any-to-any topology",
    "unsupported-multihop": "multihop",
    "unsupported-ospf": "routing-protocol",
    "wrong-ip-address": "192.168.1.300",
}


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.json")), ids=lambda p: p.stem)
def test_valid(path):
    assert read_service(MODEL, load(path))["vpn-id"] == path.stem


@pytest.mark.parametrize("path", sorted((EXAMPLES / "invalid").glob("*.json")), ids=lambda p: p.stem)
def test_invalid(path):
    with pytest.raises(InvalidRequest) as err:
        read_service(MODEL, load(path))
    assert REASONS[path.stem] in str(err.value)
