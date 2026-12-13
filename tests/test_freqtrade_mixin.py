import pytest
from fahali_guard_mixin import FahaliGuardMixin


class DummyStrategy(FahaliGuardMixin):
    pass


def test_blocks_long_entry_on_hedge_and_logs_verify_url():
    strat = DummyStrategy()
    strat.fahali_fetcher = lambda payload, timeout: {
        "verdict": "HEDGE",
        "receipt_hash": "a" * 64,
    }
    ok = strat.confirm_trade_entry("BTC/USDT", "limit", 0.5, 90000.0, "GTC", None, None, "long")
    assert ok is False
    assert strat.last_fahali_decision.verdict == "HEDGE"
    assert strat.last_fahali_decision.verify_url == f"https://fahaliai.com/verify/{'a' * 64}"


def test_allows_long_entry_on_proceed():
    strat = DummyStrategy()
    strat.fahali_fetcher = lambda payload, timeout: {
        "remediationAction": "PROCEED_WITH_SIGNED_FRCT",
        "receiptHash": "b" * 64,
    }
    ok = strat.confirm_trade_entry("ETH/USDT", "limit", 2.0, 3200.0, "GTC", None, None, "long")
    assert ok is True
    assert strat.last_fahali_decision.allowed is True


def test_timeout_respects_fail_open_and_fail_closed():
    def boom(payload, timeout):
        raise TimeoutError("450ms budget exceeded")

    strat_open = DummyStrategy()
    strat_open.fahali_fail_closed = False
    strat_open.fahali_fetcher = boom
    assert strat_open.confirm_trade_entry("SOL/USDT", "market", 10.0, 180.0, "GTC", None, None, "long") is True

    strat_closed = DummyStrategy()
    strat_closed.fahali_fail_closed = True
    strat_closed.fahali_fetcher = boom
    assert strat_closed.confirm_trade_entry("SOL/USDT", "market", 10.0, 180.0, "GTC", None, None, "long") is False
