"""Read-only check of the Alpaca PAPER account. Places no orders. Prints no secrets."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from anchorline.alpaca_paper import AlpacaPaper  # noqa: E402
from anchorline.config import PaperGuardError, load_settings  # noqa: E402


def main() -> int:
    try:
        s = load_settings(require_keys=True)
    except PaperGuardError as e:
        print("REFUSED:", e)
        return 2
    b = AlpacaPaper(s, read_only=True)
    acct = b.get_account()
    print("account status:", acct.status)
    print("equity:", acct.equity, "cash:", acct.cash, "buying_power (not used):", acct.buying_power)
    print("positions:", len(b.get_positions()), "open orders:", len(b.list_open_orders()))
    clk = b.get_clock()
    print("broker clock:", clk.timestamp.isoformat(), "market open:", clk.is_open)
    return 0


if __name__ == "__main__":
    sys.exit(main())
