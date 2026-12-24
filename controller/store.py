"""Store the VPN services in a SQLite file."""
import json
import sqlite3
from contextlib import closing

VNI_RANGE = range(100, 200)


class Store:
    def __init__(self, path: str) -> None:
        self.path = path
        with closing(self._connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS vpn_service ("
                " vpn_id TEXT PRIMARY KEY,"
                " vni INTEGER NOT NULL UNIQUE,"
                " body TEXT NOT NULL)"
            )

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def all(self) -> list[dict]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT * FROM vpn_service ORDER BY vpn_id").fetchall()
        return [{**row, "body": json.loads(row["body"])} for row in map(dict, rows)]

    def get(self, vpn_id: str) -> dict | None:
        return next((row for row in self.all() if row["vpn_id"] == vpn_id), None)

    def add(self, service: dict) -> int | None:
        """Save a service and return its VNI, or None if no VNI is free."""
        used = {row["vni"] for row in self.all()}
        vni = next((number for number in VNI_RANGE if number not in used), None)
        if vni is not None:
            with closing(self._connect()) as db, db:
                db.execute(
                    "INSERT INTO vpn_service VALUES (?, ?, ?)",
                    (service["vpn-id"], vni, json.dumps(service)),
                )
        return vni

    def update(self, service: dict) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE vpn_service SET body = ? WHERE vpn_id = ?", (json.dumps(service), service["vpn-id"])
            )

    def delete(self, vpn_id: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM vpn_service WHERE vpn_id = ?", (vpn_id,))
