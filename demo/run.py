"""Offline, synthetic teaching model. Not a client for any live service."""

import hashlib
import json
import sqlite3
from pathlib import Path

SUBJECT = "robot-standby-lamp"
COLORS = {"blue", "green", "amber", "red"}
SOURCES = {
    "owner": "fictional-owner",
    "assistant": "fictional-assistant",
    "document": "fictional-reference",
    "guest": "fictional-guest",
}
KINDS = {"trial", "inference", "decision", "reference", "correction"}
FIELDS = {"id", "actor", "kind", "color", "target", "version"}


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def fixture():
    return json.loads(Path(__file__).with_name("cases.json").read_text(encoding="utf-8"))


class Model:
    """One isolated in-memory SQLite database; callers supply typed fixture rows."""

    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.executescript("""
            PRAGMA foreign_keys = ON;
            CREATE TABLE events (
              id TEXT PRIMARY KEY, actor TEXT NOT NULL, source TEXT NOT NULL,
              kind TEXT NOT NULL, color TEXT NOT NULL,
              pending INTEGER NOT NULL CHECK (pending IN (0, 1))
            );
            CREATE TABLE knowledge (
              event_id TEXT PRIMARY KEY REFERENCES events(id),
              state TEXT NOT NULL CHECK (state IN ('candidate','needs_review'))
            );
            CREATE TABLE decisions (
              version INTEGER PRIMARY KEY, color TEXT NOT NULL,
              event_id TEXT NOT NULL UNIQUE REFERENCES events(id)
            );
            CREATE TABLE receipts (
              id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, result TEXT NOT NULL
            );
        """)

    def close(self):
        self.db.close()

    def current(self):
        row = self.db.execute(
            """SELECT d.color, d.version, d.event_id, e.source
               FROM decisions d JOIN events e ON e.id = d.event_id
               ORDER BY d.version DESC LIMIT 1"""
        ).fetchone()
        return dict(zip(("color", "version", "event_id", "source"), row)) if row else None

    def history(self):
        return self.db.execute(
            "SELECT version,color,event_id FROM decisions ORDER BY version"
        ).fetchall()

    def counts(self):
        return (
            self.db.execute("SELECT COUNT(*) FROM events").fetchone()[0],
            self.db.execute("SELECT COUNT(*) FROM knowledge").fetchone()[0],
            self.db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0],
            self.db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0],
        )

    def pending_count(self):
        return self.db.execute("SELECT COUNT(*) FROM events WHERE pending=1").fetchone()[0]

    @staticmethod
    def _fingerprint(entry):
        return hashlib.sha256(canonical(entry).encode("utf-8")).hexdigest()

    @staticmethod
    def _valid(entry):
        return (
            isinstance(entry, dict)
            and set(entry) == FIELDS
            and isinstance(entry["id"], str)
            and entry["id"].startswith("demo-")
            and len(entry["id"]) <= 32
            and isinstance(entry["actor"], str)
            and entry["actor"] in SOURCES
            and isinstance(entry["kind"], str)
            and entry["kind"] in KINDS
            and isinstance(entry["color"], str)
            and entry["color"] in COLORS
            and entry["target"] == SUBJECT
            and (entry["version"] is None or
                 (type(entry["version"]) is int and entry["version"] >= 1))
            and ((entry["kind"] == "correction") == (entry["version"] is not None))
        )

    def check_receipt(self, entry):
        """Match the original request without sending it again; no write."""
        if not self._valid(entry):
            return {"status": "invalid_input"}
        row = self.db.execute(
            "SELECT fingerprint,result FROM receipts WHERE id=?", (entry["id"],)
        ).fetchone()
        if row is None:
            return {"status": "unconfirmed"}
        if row[0] != self._fingerprint(entry):
            return {"status": "id_conflict"}
        return json.loads(row[1])

    def submit(self, entry):
        if not self._valid(entry):
            return {"status": "invalid_input"}
        # Each event/derived row/receipt commits as a single local transaction.
        # BEGIN IMMEDIATE is not a real multi-user or distributed test.
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            receipt = self.check_receipt(entry)
            if receipt["status"] != "unconfirmed":
                return receipt
            kind, actor, color, rid = (
                entry["kind"], entry["actor"], entry["color"], entry["id"]
            )
            present = self.current()
            if kind in {"decision", "correction"} and actor != "owner":
                outcome = "unauthorized"
            elif kind == "decision" and present is not None:
                outcome = "explicit_correction_required"
            elif kind == "correction" and (
                present is None or present["version"] != entry["version"]
            ):
                outcome = "version_conflict"
            else:
                self.db.execute(
                    "INSERT INTO events VALUES (?,?,?,?,?,1)",
                    (rid, actor, SOURCES[actor], kind, color),
                )
                if kind in {"decision", "correction"}:
                    self.db.execute(
                        "INSERT INTO decisions VALUES (?,?,?)",
                        (1 if present is None else present["version"] + 1, color, rid),
                    )
                    outcome = "decision_saved" if kind == "decision" else "correction_saved"
                elif kind == "reference" and present and present["color"] != color:
                    self.db.execute("INSERT INTO knowledge VALUES (?,?)", (rid, "needs_review"))
                    outcome = "needs_review"
                else:
                    self.db.execute("INSERT INTO knowledge VALUES (?,?)", (rid, "candidate"))
                    outcome = "candidate"
            receipt = {"status": outcome, "request_id": rid}
            self.db.execute(
                "INSERT INTO receipts VALUES (?,?,?)",
                (rid, self._fingerprint(entry), canonical(receipt)),
            )
            return receipt

    def review(self):
        """Close this fixture batch's pending bookkeeping; never promote candidates."""
        with self.db:
            return self.db.execute("UPDATE events SET pending=0 WHERE pending=1").rowcount


def run_cases(cases=None):
    """Return comparable rows from one synthetic run. No I/O except its fixture."""
    model, baseline, traces = Model(), None, []
    lost = None
    try:
        for case in fixture() if cases is None else cases:
            outcomes = []
            for op in case["ops"]:
                action = op["action"]
                if action == "review":
                    outcomes.append(f"reviewed:{model.review()}")
                elif action == "receipt_lookup":
                    if lost != op["entry"]:
                        raise ValueError("receipt lookup must match the lost request")
                    outcomes.append("lookup:" + model.check_receipt(op["entry"])["status"])
                elif action in {"submit", "lost_response"}:
                    entry = op["entry"]
                    # Intentionally naive comparator: no source, permission, or validation.
                    baseline = entry["color"]
                    if action == "lost_response":
                        model.submit(entry)
                        lost = entry
                        outcomes.append("unconfirmed")
                    else:
                        outcomes.append(model.submit(entry)["status"])
                else:
                    raise ValueError("unknown demo action")
            current = model.current()
            traces.append({
                "case": case["case"],
                "outcome": ",".join(outcomes),
                "decision": "undecided" if current is None else
                f"{current['color']}(v{current['version']})",
                "baseline": baseline or "undecided",
                "pending": model.pending_count(),
                "source": "-" if current is None else current["event_id"],
            })
        return traces
    finally:
        model.close()


def main():
    print("case | result | decision | latest-color | pending | evidence")
    for row in run_cases():
        print(" | ".join(str(row[key]) for key in (
            "case", "outcome", "decision", "baseline", "pending", "source"
        )))


if __name__ == "__main__":
    main()
