"""The two jobs the agent can do across the CRM and the accounting system."""
from __future__ import annotations
from dataclasses import dataclass
from .runtime import NeedsHuman, Runtime
from .systems import Permanent


@dataclass
class Policy:
    invoice_limit_cents: int = 1_000_000        # above $10,000, a person approves


class RevenueAgent:
    def __init__(self, crm, finance, runtime: Runtime, policy: Policy | None = None):
        self.crm, self.fin, self.rt, self.policy = crm, finance, runtime, policy or Policy()

    def bill_deal(self, deal_id: str) -> dict:
        """Won deal -> one invoice -> CRM updated -> note on the deal."""
        def work(run):
            deal = run.step("read deal", lambda _: self.crm.get_deal(deal_id))
            if deal["stage"] != "won":
                raise Permanent(f"Deal is '{deal['stage']}', not won")
            if deal["amount_cents"] <= 0:
                raise Permanent("Deal has no amount")
            if deal["amount_cents"] > self.policy.invoice_limit_cents and not run.approved:
                raise NeedsHuman("Invoice is above the limit")
            inv = run.step("create invoice",
                           lambda key: self.fin.create_invoice(deal["customer"], deal["amount_cents"], deal_id, key=key),
                           undo=lambda r: self.fin.void_invoice(r["invoice_id"]))["invoice_id"]
            run.step("update deal", lambda _: self.crm.update_deal(deal_id, "invoiced", str(inv)))
            run.step("add note", lambda key: self.crm.add_note(deal_id, f"Invoice {inv} created", ref=key), find=self.crm.find_note)
            return f"invoice {inv}"
        return self.rt.execute(f"bill:{deal_id}", work)

    def match_payment(self, payment_id: str) -> dict:
        """Payment -> the one open invoice it fits -> CRM marked paid. Unclear matches go to a person."""
        def work(run):
            pay = run.step("read payment", lambda _: self.fin.get_payment(payment_id))
            fits = run.step("find invoice", lambda _: {"ids": self.fin.open_invoices(pay["customer"], pay["amount_cents"])})["ids"]
            if len(fits) != 1:
                raise Permanent(f"{len(fits)} invoices fit this payment, so a person should match it")
            run.step("apply payment", lambda _: self.fin.apply_payment(payment_id, fits[0]))
            deal = run.step("find deal", lambda _: {"deal": self.crm.find_deal_by_invoice(str(fits[0]))})["deal"]
            if deal:
                run.step("mark paid", lambda _: self.crm.update_deal(deal["id"], "paid", str(fits[0])))
            return f"invoice {fits[0]} paid"
        return self.rt.execute(f"pay:{payment_id}", work)

    def sweep(self):
        """Resume whatever a crash or an outage left open. Run it on a timer."""
        for run_id in self.rt.open_runs():
            kind, _, ref = run_id.partition(":")
            (self.bill_deal if kind == "bill" else self.match_payment)(ref)
