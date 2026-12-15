# Policy schema

The active policy is a typed, validated, **versioned** record (`policy_version` table; versions are immutable). Version 1 is the code default. A change creates version N+1; nothing is edited in place and earlier trades/reports are never rewritten (changes are prospective).

| Field | Default | Valid range | Changeable by email | Notes |
|---|---|---|---|---|
| `max_position_pct` | 10 | (0, 10] | yes (lower only in effect) | Per-stock cap. Lowering it triggers cancel/revalidate of unfilled entries and rebalancing of positions over the new cap. |
| `target_position_pct` | 8 | (0, cap] | yes | Lowered automatically to the cap if the cap drops below it (stated in the acknowledgement). |
| `cash_reserve_pct` | 5 | [1, 90] | yes | Cash that must remain after buys. |
| `max_hold_days` | 3 | [1, 3] | yes (shorter only) | Sessions, entry session = day 1. Applies to open positions from the change onward. |
| `daily_loss_halt_pct` | 2 | >= 0 | yes | Blocks new entries after a loss of this size in a day. Exits continue. |
| `stop_loss_pct` / `take_profit_pct` | 0 (off) | >= 0 | yes | 0 disables. |
| `paused` | false | bool | yes ("pause new entries" / "resume buying") | Blocks new entries only; exits always run. |
| `blocked_symbols` | empty | tickers | yes ("avoid TSLA") | |
| `allowed_symbols` | empty (no restriction) | tickers | yes ("only trade AAPL, MSFT") | |
| `slippage_buffer_pct`, `max_quote_age_s`, `max_spread_pct`, `max_limit_over_ask_pct` | 0.2 / 30 / 0.5 / 0.5 | >= 0 | no | Operator-only (code). |
| `entries_enabled` | false | bool | **never** | Operator switch (`ENTRIES_ENABLED`). Not part of a stored/emailed policy. Stop-ship default is off. |

## Immutable (cannot be changed by any email or policy)
Paper account only; broker endpoint and key checks; report recipient; 3-session maximum hold; 10% per-stock ceiling; no margin; long only; no extended hours; flat by the 18 Dec close. An email asking for any of these is **refused whole** and acknowledged with the reason.

## Who can change policy
Only a message whose `From` is exactly `squad_1@pg27.mesaschool.co` **and** whose receiving provider reports `dkim=pass` (aligned) and `dmarc=pass` in a trusted `Authentication-Results` header. The `From` header or display name alone is never enough. Without provider authentication evidence the mail is quarantined and an incident is raised.

## How an email becomes a change
1. Verified sender, not auto-generated, not forwarded/quoted.
2. Deterministic parser (no LLM) reads only the phrasings below; quoted lines and signatures are ignored; the subject line is context only.
3. Ambiguity (number without `%`, money amounts, two different values, unclear effective time, several changes in one sentence) -> **no change**, a clarification reply.
4. Immutable or out-of-bounds request -> **no change**, a refusal reply (the whole email is refused, never partly applied).
5. Valid -> validated against the policy ranges, written atomically as a new version with old/new values, sender evidence and content hash. A change that alters nothing is a no-op (no new version).
6. Pending entries are revalidated; over-cap positions are reduced; an acknowledgement is queued.

Effective time: now, or the next session open if the email says "tomorrow" / "next session". Other dates or times -> clarification.

### Understood phrasings (examples; see `tests/test_phase_c.py`)
- "Reduce the per-stock position cap to 5%." / "Set the maximum position size per stock to 6.5 percent"
- "Keep a cash reserve of 15%"
- "Hold positions for no more than 2 days"
- "Lower the daily loss halt to 1.5%" / "Add a stop-loss of 3%" / "Use a take profit of 4%"
- "Make the target position size 6%"
- "Pause new entries" / "Resume buying"
- "Avoid TSLA and AMD" / "Only trade AAPL, MSFT"

Anything else becomes a clarification request. This is deliberate: a wrong guess would change the policy.
