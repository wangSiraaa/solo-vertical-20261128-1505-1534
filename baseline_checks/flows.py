"""外部资金与新添份数不计入行情损益。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from decimal import Decimal

from rebalance_desk.scenarios import run_cashflow_separation_demo

flow = run_cashflow_separation_demo()
price = Decimal(flow["market_price_pnl"])
cash = Decimal(flow["external_cash_flow"])
position = Decimal(flow["external_position_value"])
drag = Decimal(flow["transaction_drag"])
assert (price, cash, position) == (Decimal("10500"), Decimal("80000"), Decimal("99000"))
assert Decimal(flow["nav_change"]) == price + cash + position - drag
print("Paper valuation, external cash and contributed shares reconcile separately.")
