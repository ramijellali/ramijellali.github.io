"""MCP server, so any LLM can use the two jobs as tools. Run: python -m revops.mcp_server"""
from mcp.server.mcpserver import MCPServer
from .runtime import Runtime
from .systems import CRM, Finance
from .workflows import RevenueAgent


def build(agent: RevenueAgent) -> MCPServer:
    server = MCPServer("revenue-ops", instructions="Use the tools for billing and payments. If a run is 'waiting', say that a person has to approve it.")

    @server.tool()
    def bill_deal(deal_id: str) -> dict:
        """Invoice a won deal and update the CRM. Safe to call again."""
        return agent.bill_deal(deal_id)

    @server.tool()
    def match_payment(payment_id: str) -> dict:
        """Match a payment to its invoice and mark the deal paid. Safe to call again."""
        return agent.match_payment(payment_id)

    @server.tool()
    def run_status(run_id: str) -> dict:
        """Check a job, for example 'bill:D42'."""
        return agent.rt.get(run_id) or {"state": "unknown"}

    return server


if __name__ == "__main__":
    build(RevenueAgent(CRM(), Finance(), Runtime("runs.db"))).run()     # swap in adapters for your CRM and accounting API
