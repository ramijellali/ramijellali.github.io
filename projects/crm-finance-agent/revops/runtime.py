"""Runs an agent's actions so that each one happens once, can resume after a crash, and is undone when the job can't finish."""
from __future__ import annotations
import json, sqlite3, time
from .systems import Permanent, Transient

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, state TEXT NOT NULL, detail TEXT, approved_by TEXT);
CREATE TABLE IF NOT EXISTS steps(run TEXT, name TEXT, state TEXT NOT NULL, result TEXT, PRIMARY KEY(run, name));
CREATE TABLE IF NOT EXISTS audit(n INTEGER PRIMARY KEY, at REAL, run TEXT, event TEXT, detail TEXT);
"""


class NeedsHuman(Exception):
    """A rule says a person has to decide."""


class Run:
    def __init__(self, rt: "Runtime", run_id: str):
        self.rt, self.id, self.undo = rt, run_id, []

    @property
    def approved(self) -> bool:
        return bool(self.rt.get(self.id)["approved_by"])

    def step(self, name, call, find=None, undo=None):
        """call(key) performs the action. find(key) looks for it when an earlier attempt may have gone through."""
        key, db = f"{self.id}:{name}", self.rt.db
        row = db.execute("SELECT * FROM steps WHERE run=? AND name=?", (self.id, name)).fetchone()
        if row and row["state"] == "done":
            result = json.loads(row["result"])
        else:
            uncertain = bool(row)               # we started this before and never saw the answer
            db.execute("INSERT OR IGNORE INTO steps VALUES(?,?,'started',NULL)", (self.id, name))
            for attempt in range(self.rt.attempts):
                try:
                    result = (find(key) if find and uncertain else None) or call(key)
                    break
                except Transient as e:
                    uncertain = True
                    self.rt.log(self.id, "retry", step=name, why=str(e))
                    self.rt.sleep(2 ** attempt / 10)
            else:
                raise Transient(f"{name} kept failing")
            db.execute("UPDATE steps SET state='done', result=? WHERE run=? AND name=?", (json.dumps(result), self.id, name))
            self.rt.log(self.id, "done", step=name)
        if undo:
            self.undo.append((name, lambda: undo(result)))
        return result


class Runtime:
    def __init__(self, path=":memory:", attempts=5, sleep=time.sleep):
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.attempts, self.sleep = attempts, sleep

    def log(self, run, event, **detail):
        self.db.execute("INSERT INTO audit(at,run,event,detail) VALUES(?,?,?,?)", (time.time(), run, event, json.dumps(detail)))

    def get(self, run_id):
        row = self.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def _set(self, run_id, state, detail=""):
        self.db.execute("UPDATE runs SET state=?, detail=? WHERE id=?", (state, detail, run_id))
        self.log(run_id, state, detail=detail)
        return self.get(run_id)

    def execute(self, run_id, workflow):
        """Safe to call again at any time: finished runs return their result, unfinished ones carry on."""
        self.db.execute("INSERT OR IGNORE INTO runs(id,state) VALUES(?,'running')", (run_id,))
        now = self.get(run_id)
        if now["state"] in ("done", "failed") or (now["state"] == "waiting" and not now["approved_by"]):
            return now
        run = Run(self, run_id)
        try:
            return self._set(run_id, "done", workflow(run) or "")
        except NeedsHuman as e:
            return self._set(run_id, "waiting", str(e))
        except Transient as e:
            return self._set(run_id, "running", str(e))     # still open: the next sweep resumes it
        except Permanent as e:
            try:
                for name, undo in reversed(run.undo):
                    run.step("undo " + name, lambda _key, undo=undo: undo())
            except Transient as again:
                return self._set(run_id, "running", str(again))
            return self._set(run_id, "failed", str(e))

    def approve(self, run_id, person):
        """For staff only. It is never offered to the agent as a tool."""
        if self.db.execute("UPDATE runs SET approved_by=? WHERE id=? AND state='waiting'", (person, run_id)).rowcount != 1:
            raise KeyError("No run is waiting with that id")
        self.log(run_id, "approved", by=person)

    def open_runs(self):
        return [r["id"] for r in self.db.execute("SELECT id FROM runs WHERE state='running'")]
