"""Ask Fahali before Freqtrade opens a position.

    class Guarded(FahaliGuardMixin, YourStrategy):
        pass

Only a plain yes (CLEAR) lets the order go. A refusal, a yes with limits, no answer in
time, or anything unexpected means no order. Exits are never asked about.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fahali_guard import FahaliClearanceBlockedError, FahaliGuard

logger = logging.getLogger(__name__)

DOLLARS = frozenset({"USD", "USDT", "USDC", "FDUSD", "TUSD", "BUSD", "DAI"})
MODES_WITHOUT_ORDERS = frozenset({"backtest", "hyperopt", "webserver", "plot", "edge", "util_exchange", "util_no_exchange"})
SETTINGS_NO_LONGER_USED = ("fahali_fail_closed", "fahali_timeout_sec", "fahali_api_url", "fahali_fetcher")


@dataclass(frozen=True)
class ClearanceDecision:
    allowed: bool
    verdict: str
    reason: str
    token_id: str = ""


class FahaliGuardMixin:
    """Put it before your strategy. Your strategy's own confirm_trade_entry still counts."""

    config: dict[str, Any]  # set by Freqtrade
    fahali_api_key: str = ""  # empty: read the FAHALI_API_KEY environment variable
    fahali_venue: str = ""  # empty: the exchange named in your Freqtrade config
    fahali_base_url: str = "https://mcp.fahaliai.com"
    fahali_timeout_s: float = 5.0  # per request; a yes takes two requests
    fahali_max_slippage_bps: int = 50
    fahali_wait_after_no_s: float = 900.0  # then ask again about the same pair and direction
    fahali_wait_after_silence_s: float = 60.0  # no answer at all: ask about no pair for this long
    last_fahali_decision: ClearanceDecision | None = None

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if cls.confirm_trade_entry is not FahaliGuardMixin.confirm_trade_entry:
            raise TypeError(
                f"{cls.__name__}: another confirm_trade_entry would switch Fahali off. Leave your strategy as it is "
                f"and put FahaliGuardMixin first: class Guarded(FahaliGuardMixin, YourStrategy)"
            )
        for name in SETTINGS_NO_LONGER_USED:
            if hasattr(cls, name):
                logger.warning("%s sets %s, which no longer does anything. See the README.", cls.__name__, name)

    def load_params_from_file(self) -> dict[str, Any]:
        """Freqtrade looks for tuned settings by file name, so it would miss the ones beside your strategy."""
        params = super().load_params_from_file()
        for parent in type(self).__mro__[1:]:
            source = getattr(sys.modules.get(parent.__module__), "__file__", None)
            tuned = Path(source).with_suffix(".json") if source else None
            if params or tuned is None or not tuned.is_file():
                continue
            found = json.loads(tuned.read_text(encoding="utf-8"))
            if found.get("strategy_name") == parent.__name__:
                logger.info("Using the tuned settings of %s from %s", parent.__name__, tuned)
                params = found
        return params

    def confirm_trade_entry(
        self,
        pair: str,
        order_type: str,
        amount: float,
        rate: float,
        time_in_force: str,
        current_time: Any,
        entry_tag: str | None,
        side: str,
        **kwargs: Any,
    ) -> bool:
        try:
            strategys_own_check = getattr(super(), "confirm_trade_entry", None)
            if strategys_own_check is not None and not strategys_own_check(
                pair=pair, order_type=order_type, amount=amount, rate=rate, time_in_force=time_in_force,
                current_time=current_time, entry_tag=entry_tag, side=side, **kwargs,
            ):
                return False
            if self._fahali_run_mode() in MODES_WITHOUT_ORDERS:
                return True
            return self._fahali_says_yes(pair, side, amount, rate)
        except Exception:
            # Freqtrade takes a crash in here as a yes, so nothing may get out.
            logger.exception("No order for %s %s: the check itself failed", pair, side)
            return False

    def evaluate_fahali_clearance(self, pair: str, side: str, amount: float, rate: float) -> ClearanceDecision:
        """Ask Fahali about one order. Whatever goes wrong is a no."""
        try:
            return self._ask_fahali(pair, side, float(amount) * float(rate))
        except FahaliClearanceBlockedError as refusal:
            verdict = "NO_ANSWER" if refusal.code == "FAIL_CLOSED_NETWORK_ERROR" else refusal.verdict
            return ClearanceDecision(False, verdict, str(refusal), refusal.jti or "")
        except Exception as error:
            return ClearanceDecision(False, "NO_ANSWER", f"{type(error).__name__}: {error}")

    def _ask_fahali(self, pair: str, side: str, size: float) -> ClearanceDecision:
        base, _, quote = pair.split(":")[0].upper().partition("/")
        if quote not in DOLLARS:
            return ClearanceDecision(False, "NOT_ASKED", f"{pair} is not priced in dollars, so the size in dollars is unknown")
        guard = FahaliGuard(
            api_key=self.fahali_api_key or os.getenv("FAHALI_API_KEY", ""),
            base_url=self.fahali_base_url,
            timeout_s=self.fahali_timeout_s,
        )
        answer = guard.clear_order(
            venue=self.fahali_venue or self.config["exchange"]["name"],
            asset_class="crypto",
            symbols=[base + quote],
            side=side,
            notional_usd=round(size, 2),
            max_slippage_bps=self.fahali_max_slippage_bps,
        )
        if answer.constrained:
            return ClearanceDecision(
                False,
                answer.verdict,
                f"allowed only up to ${answer.approved_notional_usd:,.0f}, spread over at least "
                f"{answer.min_twap_minutes} minutes, and Freqtrade sends one order at once",
                answer.jti,
            )
        if answer.verdict != "CLEAR":
            return ClearanceDecision(False, answer.verdict, "an answer this guard does not know", answer.jti)
        if answer.sandbox and self._fahali_run_mode() != "dry_run":
            return ClearanceDecision(False, "TRIAL_KEY", "a trial key is for dry runs; live trading needs an ordinary key", answer.jti)
        return ClearanceDecision(True, answer.verdict, "cleared", answer.jti)

    def _fahali_says_yes(self, pair: str, side: str, amount: float, rate: float) -> bool:
        waits = self.__dict__.setdefault("_fahali_waits", {})
        for question in ((pair, side), "any pair"):
            until, earlier = waits.get(question, (0.0, None))
            if time.monotonic() < until:
                self.last_fahali_decision = earlier
                return False
        decision = self.evaluate_fahali_clearance(pair, side, amount, rate)
        self.last_fahali_decision = decision
        if decision.allowed:
            logger.info("Fahali cleared %s %s (token %s)", pair, side, decision.token_id)
            return True
        # Freqtrade handles exits in this same loop. When Fahali is silent, waiting once is enough.
        silent = decision.verdict == "NO_ANSWER"
        wait_s = self.fahali_wait_after_silence_s if silent else self.fahali_wait_after_no_s
        waits["any pair" if silent else (pair, side)] = (time.monotonic() + wait_s, decision)
        logger.warning(
            "No order for %s %s. Fahali: %s, %s. Next question about %s in %.0f s.",
            pair, side, decision.verdict, decision.reason, "any pair" if silent else "this trade", wait_s,
        )
        return False

    def _fahali_run_mode(self) -> str:
        mode = self.config.get("runmode", "")
        return str(getattr(mode, "value", mode))
