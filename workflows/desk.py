"""One atomic reservation attempt against a disposable calendar."""

import json
import sqlite3
import sys


def reserve(db, slot, call, turn):
    with db:
        added = db.execute(
            "INSERT INTO bookings VALUES (?,?,?) ON CONFLICT(slot) DO NOTHING", (slot, call, turn)
        ).rowcount
    return added == 1


if __name__ == "__main__":
    req = json.load(sys.stdin)
    with sqlite3.connect("calendar.db", uri=False) as db:
        req["taken"] = not reserve(db, req["time"], req["id"], req["context"]["round"])
    print(json.dumps(req))
