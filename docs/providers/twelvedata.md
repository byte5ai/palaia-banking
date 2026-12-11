# twelvedata: stock and ETF prices and daily history

- Interface: `https://api.twelvedata.com` (`/symbol_search`, `/quote`,
  `/time_series` with `interval=1day`) with the owner's key in the header
  `Authorization: apikey <key>`, so the key is never part of a URL.
  Instruments are addressed by symbol or ISIN plus the ISO MIC
  (`mic_code`); Cboe Europe listings carry their own MIC (for example BCXE).
- Used for: `search_instrument`, `quote`, `history` (daily bars,
  split-adjusted), and `indicators` on securities.
- Terms: [Terms of Use](https://twelvedata.com/terms), last updated
  2026-11-28. The licence covers "Internal Use", meaning "use solely for
  Customer's internal business purposes and not for redistribution or external
  commercial purposes" (1); an "Authorized User" includes "computerized
  systems expressly authorized by Customer" (1). Forbidden among others:
  "(g) Store or cache Data beyond permitted timeframes specified in the
  Documentation" and "(l) Use Free Tier data for commercial purposes" (2.3).
  No clause on AI or machine use, no attribution required; redistribution
  only with a redistribution add-on (2.2(e)).
- Result (checked 2026-12-11): **allowed with conditions, for personal,
  non-commercial use**. The documentation names no storage timeframe and
  recommends caching ("Cache responses for frequently accessed data", in
  the [introduction](https://twelvedata.com/docs/introduction)). Under rule
  3g of the plan the restrictive reading applies: cache only, no permanent
  price history. Every result says so in `metadata.extras.storage_allowed`
  (`false`), the same way as CoinMarketCap's keyless prices.
- Plan licence types (pricing page, read 2026-12-11; the terms tie display
  and non-display use to the "Subscription Tier", 2.2(b) and (d), and point
  to the pricing page for the breakdown, 2.4):
  - Basic (free): "Data may be used internally for testing, evaluation, or
    development purposes only. The data cannot be displayed to users, shared
    externally, or used in production systems."
  - Grow: "View-only access for internal use within your applications and
    dashboards. The data may be displayed but cannot be programmatically
    processed, stored, transformed, or redistributed." Pro adds to Grow.
  - Ultra: "Use the data internally for programmatic processing, analysis,
    system integration, and internal display."

  Taken literally, only Ultra covers an AI that processes the prices
  (indicators, valuations); Basic covers testing only. These limits are shown
  to the owner on activation (the setting's description and `coverage`).
- Notice in every result: data under the owner's own Twelve Data plan, for
  internal use only, not to be passed on, not to be stored beyond a short
  cache.
- Units: Twelve Data marks pence as "GBp" and South African cents as "ZAc"
  (seen in its symbol search, 2026-12-11); other listings carry their ISO
  code, also on London. The adapter takes that notation as given.
- Limits: the free Basic plan allows 8 API credits a minute and 800 a day
  (reset at midnight UTC) and has US stocks, forex and crypto only; European
  exchanges (Xetra, Frankfurt, Stuttgart, London, Euronext) come with Grow at
  end of day, current Cboe Europe prices through a data add-on. Each search,
  quote or daily history costs 1 credit. The add-on keeps to 8 calls a minute
  and reuses answers in memory for a minute; error answers are not reused.
  Error codes (400, 401, 403, 404, 429) are mapped to the add-on's own
  messages; Twelve Data's message text is not passed on.
