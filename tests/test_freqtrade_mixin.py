"""What the guard does with the answers Fahali's server really gives, asked the way Freqtrade asks."""
from __future__ import annotations

import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]
from fahali_guard_mixin import FahaliGuardMixin
from fahali_stub import FahaliStub


class IStrategy:
    """The part of Freqtrade's own strategy class that matters here: on its own it confirms every trade."""

    def __init__(self, runmode="live", exchange="binance"):
        self.config = {"runmode": runmode, "exchange": {"name": exchange}}

    def confirm_trade_entry(self, pair, order_type, amount, rate, time_in_force, current_time, entry_tag, side, **kwargs):
        return True


class Guarded(FahaliGuardMixin, IStrategy):
    fahali_api_key = "a-key"


def freqtrade_would_trade(strategy, pair="BTC/USDT", side="long", amount=0.05, rate=100_000.0) -> bool:
    """Freqtrade asks with keyword arguments, and if the strategy crashes it goes ahead (default_retval=True)."""
    try:
        return strategy.confirm_trade_entry(
            pair=pair, order_type="limit", amount=amount, rate=rate, time_in_force="GTC",
            current_time=datetime.now(timezone.utc), entry_tag=None, side=side,
        )
    except Exception:
        return True


def guarded(fahali, runmode="live", **settings):
    strategy = Guarded(runmode)
    strategy.fahali_base_url = fahali.url
    for name, value in settings.items():
        setattr(strategy, name, value)
    return strategy


@pytest.mark.parametrize("answer, trades", [
    ("clear", True),
    ("clear_with_limits", False),
    ("blocked", False),
    ("feeds_down", False),
    ("over_the_firms_limit", False),
    ("wrong_key", False),
    ("what_the_old_freqtrade_bot_sent", False),
    ({}, False),
    ({"clearance": {"verdict": "SOMETHING_NEW"}}, False),
    ({"verdict": "CLEAR"}, False),
])
@pytest.mark.parametrize("side", ["long", "short"])
def test_only_a_plain_yes_opens_a_trade(answer, trades, side):
    with FahaliStub(answer) as fahali:
        assert freqtrade_would_trade(guarded(fahali), side=side) is trades


def test_it_sends_what_the_server_needs():
    with FahaliStub("clear") as fahali:
        assert freqtrade_would_trade(guarded(fahali), pair="BTC/USDT:USDT", side="short", amount=0.05, rate=100_000)
    sent = fahali.asked[0]
    assert {k: sent[k] for k in ("venue", "asset_class", "symbols", "side", "max_notional_usd", "max_slippage_bps")} == {
        "venue": "binance", "asset_class": "crypto", "symbols": ["BTCUSDT"], "side": "short",
        "max_notional_usd": 5000.0, "max_slippage_bps": 50,
    }
    assert fahali.keys == ["Bearer a-key"]


def test_no_trade_when_the_server_is_too_slow():
    with FahaliStub("clear", wait_s=2.0) as fahali:
        started = time.monotonic()
        assert freqtrade_would_trade(guarded(fahali, fahali_timeout_s=0.3)) is False
        assert time.monotonic() - started < 1.5


def test_no_trade_when_the_server_is_away():
    with FahaliStub("clear") as fahali:
        strategy = guarded(fahali)
    assert freqtrade_would_trade(strategy) is False
    assert strategy.last_fahali_decision.verdict == "NO_ANSWER"


def test_no_trade_without_a_key(monkeypatch):
    monkeypatch.delenv("FAHALI_API_KEY", raising=False)
    with FahaliStub("clear") as fahali:
        assert freqtrade_would_trade(guarded(fahali, fahali_api_key="")) is False
    assert fahali.asked == []


def test_the_key_can_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("FAHALI_API_KEY", "key-from-the-environment")
    with FahaliStub("clear") as fahali:
        assert freqtrade_would_trade(guarded(fahali, fahali_api_key="")) is True
    assert fahali.keys == ["Bearer key-from-the-environment"]


def test_a_trial_key_works_in_a_dry_run_but_not_with_real_money():
    with FahaliStub("trial_key_clear") as fahali:
        assert freqtrade_would_trade(guarded(fahali, runmode="dry_run")) is True
        live = guarded(fahali, runmode="live")
        assert freqtrade_would_trade(live) is False
    assert live.last_fahali_decision.verdict == "TRIAL_KEY"


@pytest.mark.parametrize("runmode", ["backtest", "hyperopt", "webserver"])
def test_a_backtest_never_asks(runmode):
    with FahaliStub("blocked") as fahali:
        assert freqtrade_would_trade(guarded(fahali, runmode=runmode)) is True
    assert fahali.asked == []


@pytest.mark.parametrize("pair", ["ETH/BTC", "BTC/EUR", "BTCUSDT"])
def test_no_trade_when_the_size_in_dollars_is_unknown(pair):
    with FahaliStub("clear") as fahali:
        assert freqtrade_would_trade(guarded(fahali), pair=pair) is False
    assert fahali.asked == []


def test_after_a_no_it_waits_before_asking_about_the_same_trade_again():
    with FahaliStub("blocked") as fahali:
        strategy = guarded(fahali, fahali_wait_after_no_s=0.4)
        for _ in range(5):
            assert freqtrade_would_trade(strategy) is False
        assert len(fahali.asked) == 1
        assert freqtrade_would_trade(strategy, side="short") is False
        assert freqtrade_would_trade(strategy, pair="ETH/USDT") is False
        assert len(fahali.asked) == 3
        fahali.answer = "clear"
        time.sleep(0.5)
        assert freqtrade_would_trade(strategy) is True


def test_when_fahali_is_silent_freqtrade_waits_once_and_not_once_per_pair():
    """Freqtrade handles exits in the same loop, so every second spent waiting delays them."""
    pairs = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "ADA/USDT", "DOGE/USDT"]
    with FahaliStub("clear", wait_s=5.0) as fahali:
        strategy = guarded(fahali, fahali_timeout_s=0.5, fahali_wait_after_silence_s=0.6)
        started = time.monotonic()
        assert not any([freqtrade_would_trade(strategy, pair=pair) for pair in pairs])
        assert time.monotonic() - started < 1.0
        assert len(fahali.asked) == 1
        fahali.wait_s = 0
        time.sleep(0.7)
        assert all([freqtrade_would_trade(strategy, pair=pair) for pair in pairs])


def test_a_yes_is_used_once():
    with FahaliStub("clear") as fahali:
        strategy = guarded(fahali)
        assert freqtrade_would_trade(strategy) is True
        fahali.answer = "blocked"
        assert freqtrade_would_trade(strategy) is False


def test_the_strategys_own_check_still_counts():
    class Careful(IStrategy):
        def confirm_trade_entry(self, pair, order_type, amount, rate, time_in_force, current_time, entry_tag, **kwargs):
            return pair != "DOGE/USDT"

    class Both(FahaliGuardMixin, Careful):
        fahali_api_key = "a-key"

    with FahaliStub("clear") as fahali:
        strategy = Both()
        strategy.fahali_base_url = fahali.url
        assert freqtrade_would_trade(strategy, pair="DOGE/USDT") is False
        assert freqtrade_would_trade(strategy, pair="BTC/USDT") is True


def test_no_trade_when_the_strategys_own_check_crashes():
    class Broken(IStrategy):
        def confirm_trade_entry(self, **kwargs):
            raise KeyError("rsi")

    class Both(FahaliGuardMixin, Broken):
        fahali_api_key = "a-key"

    with FahaliStub("clear") as fahali:
        strategy = Both()
        strategy.fahali_base_url = fahali.url
        assert freqtrade_would_trade(strategy) is False


def test_the_wrong_order_of_classes_is_refused_at_start():
    with pytest.raises(TypeError, match="FahaliGuardMixin first"):
        class Backwards(IStrategy, FahaliGuardMixin):
            pass


def test_a_strategy_that_would_skip_the_check_is_refused_at_start():
    with pytest.raises(TypeError, match="FahaliGuardMixin first"):
        class Skips(FahaliGuardMixin, IStrategy):
            def confirm_trade_entry(self, pair, **kwargs):
                return True


@pytest.mark.parametrize("own_file, stoploss", [(None, -0.05), ("GuardedByFile", -0.02)])
def test_your_strategys_tuned_settings_still_count(tmp_path, monkeypatch, own_file, stoploss):
    """Freqtrade looks for them in a file named after the strategy's own file."""
    def settings(name, value):
        return json.dumps({"strategy_name": name, "params": {"stoploss": {"stoploss": value}}})

    (tmp_path / "tuned_strategy.py").write_text("class TunedStrategy:\n    def load_params_from_file(self): return self.beside_its_own_file\n")
    (tmp_path / "tuned_strategy.json").write_text(settings("TunedStrategy", -0.05))
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "tuned_strategy", raising=False)
    from tuned_strategy import TunedStrategy

    class GuardedByFile(FahaliGuardMixin, TunedStrategy):
        beside_its_own_file = json.loads(settings(own_file, -0.02)) if own_file else {}

    assert GuardedByFile().load_params_from_file()["params"]["stoploss"]["stoploss"] == stoploss


def test_settings_tuned_for_another_strategy_are_not_used(tmp_path, monkeypatch):
    (tmp_path / "shared_file.py").write_text("class Mine:\n    def load_params_from_file(self): return {}\n")
    (tmp_path / "shared_file.json").write_text(json.dumps({"strategy_name": "Theirs", "params": {}}))
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "shared_file", raising=False)
    from shared_file import Mine

    class GuardedMine(FahaliGuardMixin, Mine): ...

    assert GuardedMine().load_params_from_file() == {}


def test_the_old_switch_that_let_trades_through_does_nothing_and_says_so(caplog):
    with caplog.at_level(logging.WARNING):
        class Old(FahaliGuardMixin, IStrategy):
            fahali_api_key = "a-key"
            fahali_fail_closed = False
    assert "fahali_fail_closed" in caplog.text

    with FahaliStub("clear") as fahali:
        strategy = Old()
        strategy.fahali_base_url = fahali.url
    assert freqtrade_would_trade(strategy) is False


def test_the_log_says_why(caplog):
    with FahaliStub("blocked") as fahali, caplog.at_level(logging.INFO):
        strategy = guarded(fahali)
        freqtrade_would_trade(strategy)
    assert "BTC/USDT long" in caplog.text and "CONTAGION_ALERT" in caplog.text
    assert strategy.last_fahali_decision.token_id.startswith("frct_")
    assert "a-key" not in caplog.text


def test_a_yes_with_limits_says_what_would_have_been_allowed():
    with FahaliStub("clear_with_limits") as fahali:
        strategy = guarded(fahali)
        freqtrade_would_trade(strategy)
    assert "$2,500" in strategy.last_fahali_decision.reason and "15 minutes" in strategy.last_fahali_decision.reason
