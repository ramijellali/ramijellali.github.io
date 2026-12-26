# Revenue agent: CRM and accounting actions that happen once

An AI agent can call your CRM and your accounting API. The hard part is what happens when a call times out: did the invoice get created or not? This project gives an agent two jobs, billing a won deal and matching a payment, and keeps both systems correct through timeouts, lost replies and crashes.

## Result

10,000 simulated deals (five runs of 2,000). Each API call had a 5% chance of a lost request, 5% of a lost reply and 1% of a worker crash.

| | Deals left wrong | Deals billed twice |
|---|---|---|
| Plain agent that retries on errors | 14.0% | 602 |
| This runtime | 0% | 0 |

"Wrong" means a duplicate or missing invoice, a CRM record that doesn't match, or a duplicate note. The benchmark scripts the agent's decisions, so it measures the action layer, not a language model. Run `python -m revops.bench` to repeat it.

## How it works

- **Every step is written down before it runs**, so a crashed job resumes where it stopped.
- **Accounting calls carry an idempotency key.** The CRM has no such keys, so the runtime searches for the earlier action before it tries again.
- **If a later step is refused, earlier ones are undone.** A locked deal means its invoice is voided and the job is flagged.
- **People keep the big decisions.** Invoices above $10,000 wait for approval, and the agent has no tool to approve them.
- **Unclear matches go to a person.** A payment that fits two invoices is never guessed.

## Run it

    pip install -r requirements.txt
    python -m pytest -q                  # 13 tests
    python -m revops.bench
    python -m revops.mcp_server          # tools for any MCP-capable LLM

## Before real use

`systems.py` holds in-memory stand-ins. Replace them with adapters for your CRM and accounting API that raise `Transient` and `Permanent`. Run one worker per job id, and call `sweep()` on a timer.
