# News provider evaluation (research read 16 Dec 2026)

Everything below comes from the providers' own public documentation, pricing and terms pages, read on 16 Dec 2026. No page showed a
"last updated" date unless noted. Where a page did not say something, this document says **"not stated"** rather than guessing. Prices and
terms change: re-check before paying or relying on any line here. This is not legal advice; for licence questions, ask the provider in writing.

Anchorline context: a class pilot on a paper-trading account, reports to faculty, and a **read-only dashboard reachable by an open link**.
That last fact matters most for licensing: several providers forbid showing their data to other people.

## Summary and recommendation

| Provider | Access | Cost found | Can this project use it now? | Recommendation |
|---|---|---|---|---|
| SEC EDGAR (already integrated) | Free, no key | Free | Yes. Primary evidence for 8-K filings | **Keep.** Fair access: 10 requests/s, declared User-Agent |
| PR Newswire public RSS (already integrated) | Free RSS | Free | Terms bar storing/redistribution without written consent; RSS terms not stated | **Keep with caution** (stores only link, extracted fields and a short excerpt). Ask PR Newswire for written permission before any wider use |
| Alpaca News API (Benzinga-sourced) | Same Alpaca keys already used | Whether news is included in the free plan is **not stated** on the pages read | Probably, with existing keys; verify with one real request | **Integrate first (optional switch).** No new vendor, no new key |
| Finnhub | Self-serve key | Free: 60 calls/min, 1 year of company news. Paid plan $3,500/month | Free key works for company news. Terms: personal use only; no sharing data or derived results with third parties without written approval | **Optional, research only.** Do not enable on the open-link dashboard until Finnhub approves in writing |
| Massive (formerly Polygon.io) | Self-serve key | Stocks Basic free (5 calls/min, news "updates hourly", 2 years history); Starter $29, Developer $79, Advanced $199/month; Benzinga add-on $99/month | Free tier fine for personal tests. Individual terms: personal, non-commercial use only; showing data to other viewers likely needs a Business plan (price not stated) | **Optional.** Free tier only for research; ask Massive before showing its data on the dashboard |
| Benzinga (direct) | Key from their developer dashboard | Pricing, trial and rate limits **not stated** (marketing pages blocked our fetch). Licensing is by contact | Not without a licence conversation | **Human research only** (contact licensing). Alpaca or Massive already carry Benzinga |
| Alpha Vantage | Self-serve key | Free: 25 requests/day. Premium from $49.99/month (75 req/min). News function is labelled **premium** in the docs; free access to it not confirmed | Free key is too small to be useful, and terms bar commercial use that lets others access the data | **Not worth the cost** for this pilot (revisit only if premium is wanted for sentiment) |
| Quartr | Sales-led contract; no public price | Not published | No. Internal-use terms bar displaying data and "systematically caching"; redistribution is a separate higher tier | **Human research only.** Adapter is a placeholder that never calls the API |

Bottom line: **integrate immediately** the already-working EDGAR and PR Newswire plus the Alpaca News adapter (switch off by default); keep
Finnhub and Massive as **optional** research sources; **Benzinga direct and Quartr are human-research-only**; Alpha Vantage is **not worth the
cost** right now. None of the paid tiers is needed for the pilot, and none is enabled.

## Provider detail

### Alpaca News API (Benzinga-sourced)
- Endpoint `GET https://data.alpaca.markets/v1beta1/news`; headers `APCA-API-KEY-ID` and `APCA-API-SECRET-KEY`. Params: `symbols`, `start`, `end`, `limit` (1-50, default 10), `sort`, `include_content`, `exclude_contentless`, `page_token`.
- Fields: `id, headline, author, created_at, updated_at, summary, content (HTML), images, symbols, source, url`. No sentiment field. Without real-time feed access the default window is 15 minutes delayed.
- Alpaca states the news is provided by Benzinga. History from 2015 (per its docs/search summary; forum reports gaps).
- Market-data plans (docs): Basic free, 200 calls/min; Algo Trader Plus $99/month, 10,000 calls/min. The plan table does **not** say whether news is included, and redistribution terms are **not stated**.
- Adapter treats a 401/403 as "check credential or plan" and records it; it does not hide it.

### Finnhub
- `GET https://finnhub.io/api/v1/company-news?symbol=&from=&to=` (all required; North American companies). Free tier: "1 year of historical news and new updates". `GET /news?category=general|forex|crypto|merger` with `minId`.
- Fields: `category, datetime (UNIX), headline, id, image, related, source, summary, url`. Summary only; no full text. Auth: `token` query or `X-Finnhub-Token` header.
- Limits: free 60 calls/min; global 30 calls/s; HTTP 429 when exceeded. Candles (`/stock/candle`) and news-sentiment are **premium**.
- Pricing page: Free $0; All-In-One $3,500/month billed annually; no middle tier shown. Latency: US quote described as real-time; US tick data end-of-day.
- Terms: plans are "strictly for personal use"; no redistribution or sharing of data "or derived results" with any third party without written approval. A shared dashboard looks like sharing.

### Massive (formerly Polygon.io)
- Ticker news `GET https://api.massive.com/v2/reference/news`: params `ticker, published_utc(.gte...), order, sort, limit (max 1000)`; `next_url` pagination. Fields: `id, title, author, description, article_url, image_url, published_utc (RFC 3339 UTC), tickers, keywords, publisher{name,...}, insights[{ticker, sentiment, sentiment_reasoning}]`. In all Stocks plans including free; "updates hourly" (not real time). Free history 2 years.
- Rate limit: free 5 requests/min (HTTP 429 beyond); paid plans no request limit. Bars: free is end-of-day; Starter/Developer 15-min delayed; Advanced real-time ($199/month, "individual use only").
- Benzinga partner dataset on Massive: `GET /benzinga/v2/news`, $99/month, real time, history to 2009; no sentiment field.
- Terms: Individuals plan: "solely for your own personal, non-commercial, and non-business purposes"; storage/display/redistribution rules deferred to the Market Data Terms, **not reviewed**. Businesses plan: internal storage allowed, display to authorised users in own product, no feed redistribution. Confirm with support@massive.com.

### Benzinga (direct)
- `GET https://api.benzinga.com/api/v2/news`; `Authorization: token <key>` (or `token` query). Params include `pageSize` (max 100), `publishedSince`, `tickers` (max 50), `displayOutput`. Fields: `id, url, title, teaser, body (HTML), author, created, updated (RFC 2822, e.g. -0400), channels, stocks, tags, importance_rank`. No sentiment.
- Key creation is self-serve; pricing, trial, rate limits and redistribution terms are **not stated** in the docs and the marketing pages returned 403 to our fetcher. Licensing contact is by email/phone.

### Alpha Vantage
- `GET https://www.alphavantage.co/query?function=NEWS_SENTIMENT` with `tickers, topics, time_from/time_to (YYYYMMDDTHHMM), sort, limit (to 1000), apikey` (key in the query string only). Docs mark the function premium; the `demo` key returned only an informational message. Powered by GDELT per the docs.
- Fields: `title, url, time_published, authors, summary, source, source_domain, topics, overall_sentiment_score/label, ticker_sentiment[]`. No article id. Provider-supplied sentiment (bearish <= -0.35, bullish >= 0.35).
- Free 25 requests/day. Premium $49.99 (75/min) to $249.99 (1,200/min) per month; a second set of tiers at $499-$2,499 is shown without explanation. Rate-limit and premium errors arrive as HTTP 200 with an "Information" key.
- Terms (PDF, partly recoverable): free/personal licence not for commercial use that lets others access the data; commercial users go to premium@alphavantage.co.

### Quartr
- Public API exists but is sales-led ("Contact sales / Book demo"); keys are created in the Quartr Portal after a plan exists; price not published. Header `x-api-key`; default 50 requests/s. Data: companies, events, documents, transcripts, audio, reports, slide decks.
- Terms read: API Internal Use (US 2026:1) allows internal research only; derived works may be shared if no continuous verbatim excerpt exceeds 250 words and verbatim is under 20%; bars displaying/publishing data, "systematically cache", building a database/archive beyond purpose, AI/ML training. A separate Redistribution tier requires a Quartr logo/URL and monthly usage reports. Consumer web/app terms bar robots and scrapers, so **no scraping**.
- Base URL and endpoints were not verified from the pages read, so the adapter is a **placeholder that never makes a request**.

### SEC EDGAR (kept)
- 10 requests/second per user regardless of machine count; declare a User-Agent with a contact; the SEC may block abusive IPs. Storing/redisplaying: not stated on the pages read. Free.

### PR Newswire (kept, caution)
- Terms of Use (last updated 1 Sep 2023): bar robots/scrapers, "database storage and retrieval", republishing without written consent, and AI training. RSS is not addressed on the terms page. The existing source follows the narrowest reading (issuer matched only by feed contributor, stores link, extracted fields and a short excerpt) and its own docstring records that the terms were not read when it was written; this research is the first reading. **Recommendation:** get written permission from PR Newswire's content distribution group before relying on it beyond the pilot.

## What is and is not verified in this build
- Verified by tests with mocked responses shaped like each provider's documentation. **No real provider call was made**, because no key was available to this session and none was requested.
- Alpaca bars endpoint shape (used for price reactions) comes from Alpaca's public docs and is not verified against a live response in this session.
- Costs: calls are counted; the price of a call is never assumed, so cost shows as "Unknown" until a plan price is entered.

## Licensing safeguard to decide before enabling any licensed provider
The hosted open-link dashboard is built from a copy of the database that includes stored article summaries. Finnhub, Massive (individual), Alpha Vantage and Quartr terms restrict showing their data to other people. Until the owner decides, **leave those providers off**, or exclude their summaries from the published snapshot. This build does not change snapshot redaction.
