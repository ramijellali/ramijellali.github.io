import asyncio, json, random
import pytest
from revops.bench import safe, score, world
from revops.mcp_server import build
from revops.runtime import Runtime
from revops.systems import CRM, Crash, Finance, Flaky, Transient
from revops.workflows import RevenueAgent


@pytest.fixture
def a():
    crm, fin = CRM(), Finance()
    crm.db.executemany("INSERT INTO deals VALUES(?,?,?,?,NULL,?)",
                       [("D1", "Acme", 50_000, "won", 0), ("D2", "Acme", 5_000_000, "won", 0), ("D3", "Beta", 7_000, "open", 0), ("D4", "Beta", 9_000, "won", 1)])
    return RevenueAgent(crm, fin, Runtime(sleep=lambda s: None))


def invoices(a, deal): return a.fin.db.execute("SELECT * FROM invoices WHERE deal_id=?", (deal,)).fetchall()


def test_bill_twice_makes_one_invoice(a):
    assert a.bill_deal("D1") == a.bill_deal("D1")
    assert len(invoices(a, "D1")) == 1 and a.crm.get_deal("D1")["stage"] == "invoiced"


def test_large_invoice_waits_for_a_person(a):
    assert a.bill_deal("D2")["state"] == "waiting" and not invoices(a, "D2")
    assert a.bill_deal("D2")["state"] == "waiting"
    a.rt.approve("bill:D2", "sam")
    assert a.bill_deal("D2")["state"] == "done" and len(invoices(a, "D2")) == 1


def test_open_deal_is_refused(a):
    assert a.bill_deal("D3")["state"] == "failed" and not invoices(a, "D3")


def test_locked_deal_voids_its_invoice(a):
    assert a.bill_deal("D4")["state"] == "failed"
    assert [i["status"] for i in invoices(a, "D4")] == ["void"]


def test_lost_reply_does_not_duplicate_a_note(a):
    real, n = a.crm.add_note, []
    def once(*args, **kw):
        r = real(*args, **kw); n.append(1)
        if len(n) == 1: raise Transient("reply timed out")
        return r
    a.crm.add_note = once
    assert a.bill_deal("D1")["state"] == "done"
    assert a.crm.db.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 1


def test_resumes_after_a_crash(a):
    real = a.crm.update_deal
    def die(*args): a.crm.update_deal = real; raise Crash()
    a.crm.update_deal = die
    with pytest.raises(Crash): a.bill_deal("D1")
    a.sweep()
    assert a.rt.get("bill:D1")["state"] == "done" and len(invoices(a, "D1")) == 1


def test_payment_closes_the_loop(a):
    a.bill_deal("D1")
    a.fin.db.execute("INSERT INTO payments VALUES('P1','Acme',50000,NULL)")
    assert a.match_payment("P1")["state"] == "done" and a.crm.get_deal("D1")["stage"] == "paid"


def test_unclear_payment_is_left_for_a_person(a):
    for _ in range(2): a.fin.create_invoice("Acme", 100, "X")
    a.fin.db.execute("INSERT INTO payments VALUES('P2','Acme',100,NULL)")
    assert a.match_payment("P2")["state"] == "failed" and a.fin.get_payment("P2")["invoice_id"] is None


def test_agent_has_no_approve_tool(a):
    from mcp import Client
    async def go():
        async with Client(build(a)) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            return names, json.loads((await c.call_tool("bill_deal", {"deal_id": "D1"})).content[0].text)
    names, r = asyncio.run(go())
    assert names == {"bill_deal", "match_payment", "run_status"} and r["state"] == "done"


@pytest.mark.parametrize("seed", range(4))
def test_heavy_faults_never_leave_a_wrong_deal(seed):
    crm, fin, fc, ff = world(300, seed, dict(lost_request=.2, lost_reply=.2, crash=.05))
    assert safe(fc, ff, 300) == 0
    assert score(crm, fin) == {"wrong_deals": 0, "billed_twice": 0, "overbilled_usd": 0}
