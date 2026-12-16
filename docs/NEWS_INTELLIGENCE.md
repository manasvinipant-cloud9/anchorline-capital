# News Intelligence layer

Adds multi-source news ingestion, rule-based event classification, observed price reactions and a read-only **News Intelligence Centre**
(`/news`) on top of the existing pipeline. It changes **nothing** in the broker integration, order execution, risk limits, policy, scoring
threshold (0.70) or the entries switch. News and LLM text remain untrusted data.

## Data flow
```
sources (EDGAR, PR Newswire, provider adapters)  ->  NewsItem  ->  Ingestor (existing checks, ticker mapping, clustering)
   -> news_meta (summary, language, related tickers, provider category/sentiment)   -> news_class (rule-based category, importance, scope)
   -> SignalEngine (unchanged scoring) -> signal + signal_evidence (primary / corroborating / context articles)
   -> event_reaction (observed price/volume around publication)  -> dashboard
```
* `news_providers.py` - adapter base class + Alpaca News, Benzinga, Massive, Finnhub, Alpha Vantage, Quartr (placeholder). Official APIs only,
  GET only, https + allow-listed host per adapter, timeouts, 2 retries on network/5xx, 429/401/403 recorded without retry, key in a header (Alpha
  Vantage accepts it only in the query string; URLs are never logged), HTML stripped, summaries capped at 600 chars, no full article stored.
* Aggregated items carry `original_publisher`, so the existing logic treats them as **syndicated copies and never as independent confirmation**.
* `news_classify.py` - deterministic rules for 15 categories (+ "other"); records the matched phrases; `confirmed_by_issuer` only for SEC filings and
  issuer releases without hedging words, otherwise `unverified`. A category is not a forecast.
* `price_reaction.py` - minute bars from Alpaca's market-data API (read-only, existing keys). Computes price before, +15/+60 min move, SPY move,
  excess, IEX volume ratio, time to a 0.5% move and a label (moved before / after / no notable move). Missing data is `pending` or
  `insufficient_data`, never zero. These are associations, not proof of cause.
* `news_intel_store.py` - additive tables (`news_meta, provider_run, news_class, event_reaction, signal_evidence`); existing tables untouched.
* `ui_news.py` - overview, filterable feed, pipeline, provider comparison, event detail, ticker view. Source evidence and AI interpretation are in
  separate, labelled boxes. Unknown values show "Not recorded".

## Turning a provider on (host environment only; never paste keys into chat, GitHub or a page)
| Provider | Flag | Key variable |
|---|---|---|
| Alpaca News (Benzinga) | `NEWS_ALPACA_ENABLED=true` | existing `ALPACA_KEY_ID`, `ALPACA_SECRET_KEY` |
| Benzinga direct | `NEWS_BENZINGA_ENABLED=true` | `BENZINGA_API_KEY` |
| Massive | `NEWS_MASSIVE_ENABLED=true` | `MASSIVE_API_KEY` |
| Finnhub | `NEWS_FINNHUB_ENABLED=true` | `FINNHUB_API_KEY` |
| Alpha Vantage | `NEWS_ALPHA_VANTAGE_ENABLED=true` | `ALPHA_VANTAGE_API_KEY` |
| Quartr | `NEWS_QUARTR_ENABLED=true` | `QUARTR_API_KEY` (placeholder; never calls the API) |

Providers also need `NEWS_ENABLED=true` (existing). A provider with its flag on but no key shows **NOT CONFIGURED** and makes no network call.
**Read `docs/NEWS_PROVIDER_EVALUATION.md` first**: several providers forbid showing their data on a shared dashboard.
`NEWS_REACTIONS_ENABLED` (default true) controls the read-only price-reaction job.

## Cost accounting
Each provider poll records the number of API calls (measured). The price of a call is not assumed, so the cost is stored as `unknown` and
shown as "Unknown (price not recorded)", never as zero.

## Running locally
Tests: `.venv/bin/python -m pytest -q -p no:cacheprovider` (mocked responses only). Synthetic dashboard demo:
`PYTHONPATH=src:tests .venv/bin/python scripts/ui_demo.py --state full --port 8765` then open `http://127.0.0.1:8765/login` (demo tokens are in the script).
The live worker needs a restart to load this code (new tables are created automatically, additively).
