"""Tests of the SQLite storage."""
from controller.store import VNI_RANGE, Store


def test_vni_is_reused_after_a_delete(tmp_path):
    store = Store(str(tmp_path / "test.db"))
    assert store.add({"vpn-id": "a"}) == 100
    assert store.add({"vpn-id": "b"}) == 101
    store.delete("a")
    assert store.add({"vpn-id": "c"}) == 100


def test_no_vni_left(tmp_path, monkeypatch):
    monkeypatch.setattr("controller.store.VNI_RANGE", VNI_RANGE[:1])
    store = Store(str(tmp_path / "test.db"))
    assert store.add({"vpn-id": "a"}) == 100
    assert store.add({"vpn-id": "b"}) is None
    assert store.get("b") is None
