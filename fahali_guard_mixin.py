"""ENG-302: Drop-in Freqtrade pre-trade risk clearance mixin using Fahali FRCT v1."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

BLOCKING_ACTIONS = frozenset({
    "HEDGE",
    "REDUCE",
    "DEFEND",
    "RESIZE_AND_REISSUE",
    "ESCALATE_TO_CRO_OR_ABORT",
})


@dataclass(frozen=True)
class ClearanceDecision:
    allowed: bool
    verdict: str
    receipt_hash: str
    verify_url: str
    reason: str


class FahaliGuardMixin:
    """Mixin for Freqtrade IStrategy implementing confirm_trade_entry()."""

    fahali_api_url: str = os.getenv("FAHALI_CLEARANCE_URL", "https://mcp.fahaliai.com/v1/clearance/issue")
    fahali_api_key: str = os.getenv("FAHALI_API_KEY", "")
    fahali_timeout_sec: float = 0.45
    fahali_fail_closed: bool = False
    fahali_fetcher: Optional[Callable[[dict[str, Any], float], dict[str, Any]]] = None

    def _request_clearance(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.fahali_fetcher is not None:
            return self.fahali_fetcher(payload, self.fahali_timeout_sec)
        data = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.fahali_api_key:
            headers["Authorization"] = f"Bearer {self.fahali_api_key}"
        req = urllib.request.Request(self.fahali_api_url, data=data, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.fahali_timeout_sec) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def evaluate_fahali_clearance(self, pair: str, side: str, amount: float, rate: float) -> ClearanceDecision:
        symbol = pair.replace("/", "").replace(":USDT", "")
        payload = {
            "symbol": symbol,
            "side": side.upper(),
            "notional_usd": round(float(amount) * float(rate), 2),
        }
        try:
            res = self._request_clearance(payload)
        except Exception as exc:
            fallback_hash = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
            allowed = not self.fahali_fail_closed
            reason = f"Fahali timeout/error ({exc}); fail_{'closed' if self.fahali_fail_closed else 'open'}"
            return ClearanceDecision(
                allowed=allowed,
                verdict="ERROR_FALLBACK",
                receipt_hash=fallback_hash,
                verify_url=f"https://fahaliai.com/verify/{fallback_hash}",
                reason=reason,
            )

        verdict = str(
            res.get("remediationAction")
            or res.get("verdict")
            or res.get("posture")
            or "ALLOW"
        ).upper()
        receipt_hash = str(
            res.get("receipt_hash")
            or res.get("receiptHash")
            or hashlib.sha256(json.dumps(res, sort_keys=True).encode()).hexdigest()
        ).lower()
        verify_url = f"https://fahaliai.com/verify/{receipt_hash}"
        blocked = side.lower() == "long" and verdict in BLOCKING_ACTIONS
        logger.info(
            "Verified by Fahali · SHA-256 #%s -> %s (pair=%s verdict=%s allowed=%s)",
            receipt_hash[:12],
            verify_url,
            pair,
            verdict,
            not blocked,
        )
        return ClearanceDecision(
            allowed=not blocked,
            verdict=verdict,
            receipt_hash=receipt_hash,
            verify_url=verify_url,
            reason=f"Fahali verdict={verdict}",
        )

    def confirm_trade_entry(
        self,
        pair: str,
        order_type: str,
        amount: float,
        rate: float,
        time_in_force: str,
        current_time: Any,
        entry_tag: Optional[str],
        side: str,
        **kwargs: Any,
    ) -> bool:
        decision = self.evaluate_fahali_clearance(pair=pair, side=side, amount=amount, rate=rate)
        self.last_fahali_decision = decision
        return decision.allowed
