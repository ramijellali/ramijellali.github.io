"""Bills the same deals twice: with a plain retrying agent, and with this runtime. Same fault rates for both."""
import argparse, json, random
from .runtime import Runtime
from .systems import CRM, Crash, Finance, Flaky, Permanent, Transient
from .workflows import RevenueAgent


def world(n, seed, faults):
    rng, crm, fin = random.Random(seed), CRM(), Finance()
    for i in range(n):
        crm.db.execute("INSERT INTO deals VALUES(?,?,?,'won',NULL,?)", (f"D{i}", f"C{i % 200}", rng.randint(5_000, 900_000), int(rng.random() < .03)))
    net = random.Random(seed + 1)
    return crm, fin, Flaky(crm, net, **faults), Flaky(fin, net, **faults)


def plain(crm, fin, n):
    """What many first versions do: check the stage, call the APIs in order, retry on errors, restart after a crash."""
    def tried(fn, *a):
        for _ in range(5):
            try: return fn(*a)
            except Transient: pass
        raise Transient()
    for i in range(n):
        for _ in range(20):
            try:
                d = tried(crm.get_deal, f"D{i}")
                if d["stage"] == "won":
                    inv = tried(fin.create_invoice, d["customer"], d["amount_cents"], d["id"])["invoice_id"]
                    tried(crm.update_deal, d["id"], "invoiced", str(inv))
                    tried(crm.add_note, d["id"], f"Invoice {inv} created")
                break
            except Permanent: break
            except (Transient, Crash): continue


def safe(crm, fin, n):
    rt = Runtime(sleep=lambda s: None)
    agent = RevenueAgent(crm, fin, rt)
    for i in range(n):
        try: agent.bill_deal(f"D{i}")
        except Crash: pass
    for _ in range(200):
        if not rt.open_runs(): break
        try: agent.sweep()
        except Crash: pass
    return len(rt.open_runs())


def score(crm, fin):
    wrong = double = missing_note = extra_cents = 0
    for d in crm.db.execute("SELECT * FROM deals").fetchall():
        live = fin.db.execute("SELECT * FROM invoices WHERE deal_id=? AND status='open'", (d["id"],)).fetchall()
        notes = crm.db.execute("SELECT COUNT(*) FROM notes WHERE deal_id=?", (d["id"],)).fetchone()[0]
        extra_cents += max(0, sum(i["amount_cents"] for i in live) - (0 if d["locked"] else d["amount_cents"]))
        double += len(live) > 1
        good = (not live and d["stage"] == "won" and notes == 0) if d["locked"] else (
            len(live) == 1 and live[0]["amount_cents"] == d["amount_cents"] and d["stage"] == "invoiced" and d["invoice_id"] == str(live[0]["id"]) and notes == 1)
        wrong += not good
    return {"wrong_deals": wrong, "billed_twice": double, "overbilled_usd": round(extra_cents / 100)}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("-n", type=int, default=2000); ap.add_argument("--seeds", type=int, default=5)
    a = ap.parse_args(); faults = dict(lost_request=.05, lost_reply=.05, crash=.01); out = {"deals_per_seed": a.n, "faults": faults, "runs": []}
    for seed in range(a.seeds):
        c, f, fc, ff = world(a.n, seed, faults); plain(fc, ff, a.n); p = score(c, f)
        c, f, fc, ff = world(a.n, seed, faults); left = safe(fc, ff, a.n); s = score(c, f)
        out["runs"].append({"seed": seed, "plain": p, "runtime": {**s, "unfinished": left}})
    t = a.n * a.seeds
    out["wrong_deals_pct"] = {k: round(100 * sum(r[k]["wrong_deals"] for r in out["runs"]) / t, 2) for k in ("plain", "runtime")}
    json.dump(out, open("results.json", "w"), indent=1); print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
