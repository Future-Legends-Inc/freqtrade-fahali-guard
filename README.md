# freqtrade-fahali-guard

Your Freqtrade bot asks [Fahali](https://fahaliai.com) before it opens a position. Unless the answer is a plain yes, the order is not sent.

> **If you downloaded this before 25 December 2026, please replace it.** The old version did not protect you. It could not get or read Fahali's answers, and with its default settings it let every trade through. It also logged "Verified by Fahali" with links that led nowhere. The replay notebook has been removed too: its trades were typed in by hand and did not match market prices, so please ignore its results.

## Set it up

1. Install the package where Freqtrade runs:

   ```bash
   pip install "fahali-guard>=1.1.0,<2"
   ```

   With Docker, add it to your own image: `RUN pip install --user "fahali-guard>=1.1.0,<2"`.

2. Copy `fahali_guard_mixin.py` into `user_data/strategies`.

3. In the same folder, add a file named `guarded.py`. Your own strategy stays as it is:

   ```python
   from fahali_guard_mixin import FahaliGuardMixin
   from my_strategy import MyStrategy


   class GuardedStrategy(FahaliGuardMixin, MyStrategy):
       pass
   ```

4. Start with a dry run on a trial key. It needs no sign-up, lasts 24 hours and answers 100 questions:

   ```bash
   python -c "from fahali_guard import FahaliGuard; print(FahaliGuard.mint_sandbox_key()['apiKey'])"
   ```

   Put the key in the `FAHALI_API_KEY` environment variable, then:

   ```bash
   freqtrade trade --strategy GuardedStrategy --dry-run
   ```

5. For live trading, get an ordinary key at [app.fahaliai.com/developer](https://app.fahaliai.com/developer). With real money the guard refuses a trial key.

If your strategy has its own `confirm_trade_entry`, it still counts: both have to say yes. Its tuned settings, in the `.json` file beside it, still count too.

## What it does with each answer

| Fahali answers | Your bot |
|---|---|
| `CLEAR` | opens the position |
| `CLEAR_WITH_CONSTRAINTS`: a smaller size, spread over time | opens nothing, because Freqtrade sends one order at once and can't keep to that |
| `BLOCK_ESCALATE` | opens nothing |
| no answer in time, a wrong key, an error, or an answer it doesn't know | opens nothing |

The log says why. After a no, the guard waits 15 minutes before it asks about the same pair and direction again. When Fahali doesn't answer at all, it asks about no pair for a minute.

Expect refusals. When coins fall together, Fahali can refuse most of them at once, and a yes with limits is common. It also refuses when many callers ask about the same coin within 15 minutes.

Fahali also emails the owner of an ordinary key about refused orders, at most once a day. In a workspace with a Risk Officer, that person hears about each new refused order instead. A trial key sends none.

## What it does not do

- It is asked only when a position is opened. Exits, and orders that add to an open position (`adjust_trade_position`), go ahead without a question.
- Freqtrade does nothing else while it waits for an answer. When Fahali is silent, that can delay an exit by about 10 seconds, at most once a minute. A stop-loss order on the exchange (`stoploss_on_exchange`) doesn't wait for Freqtrade.
- It is not asked in backtests or hyperopt. Fahali reads the market as it is now, so a backtest shows your strategy without this guard.
- It only checks pairs priced in dollars (USD, USDT, USDC and similar). It refuses others, such as ETH/BTC, because it can't tell their size in dollars.
- For a coin Fahali doesn't follow, the answer covers the market as a whole and your limits, not the coin itself.
- A yes is not a promise that the trade will work. Fahali only reads: it can't place orders or move money, and this is not investment advice.

## Settings

Set these on your `GuardedStrategy` class if you need to.

| Name | Default | Meaning |
|---|---|---|
| `fahali_api_key` | empty | Empty means: read `FAHALI_API_KEY` |
| `fahali_venue` | empty | Empty means: the exchange in your Freqtrade config |
| `fahali_timeout_s` | 5.0 | Seconds to wait for each request. A yes takes two |
| `fahali_max_slippage_bps` | 50 | The slippage you accept, in hundredths of a percent |
| `fahali_wait_after_no_s` | 900.0 | Seconds after a no before it asks about the same pair and direction again |
| `fahali_wait_after_silence_s` | 60.0 | Seconds without any question after Fahali didn't answer |

`fahali_fail_closed`, `fahali_timeout_sec`, `fahali_api_url` and `fahali_fetcher` from the old version no longer do anything. There is no switch that lets trades through without an answer.

A free key allows 100 questions a day. When they are used up, the answer is no.

## Tests

```bash
pip install -r requirements.txt pytest
python -m pytest
```

They run against a small web server on your computer that repeats answers recorded from a test copy of Fahali's server (`tests/answers.json`). The guard was also tried in dry runs of Freqtrade 2026.11.

MIT licence.
