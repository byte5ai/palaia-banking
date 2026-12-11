# alphavantage: stock and ETF end-of-day prices and daily history

- Interface: `https://www.alphavantage.co/query` with the functions
  `SYMBOL_SEARCH`, `GLOBAL_QUOTE` and `TIME_SERIES_DAILY` and the owner's key
  as `apikey` (documentation read 2026-12-11).
- Used for: `search_instrument`, `quote`, `history` (daily bars), and
  `indicators` on securities. Not used: the economic-indicator and commodity
  functions, which also fall under the FRED® API terms (terms, section 20).
- Terms: the [Terms of Service](https://www.alphavantage.co/terms_of_service/)
  (undated) grant use "for personal, non-commercial use, unless you and Alpha
  Vantage have agreed otherwise in writing". Use counts as commercial if any
  of these applies:
  - a purpose "that goes beyond investment analysis, research, testing,
    monitoring, and any other activities that are private and individual in
    nature";
  - use "as or on behalf of a corporation, firm, partnership, trust or any
    other association and not as an individual";
  - use "as part of any type of commercial activity that allows individuals
    or entities other than User to access information directly or
    indirectly";
  - being "employed or have an active affiliation with a financial planning
    advisor, insurance company, investment advisor, investment bank, money
    manager, registered representative, securities broker-dealer".
  No clause on AI or machine use, on storing the data or on required notices
  was found.
- Result (checked 2026-12-11): **allowed for personal, non-commercial use**.
  One palaia installation serves its owner; a team or company installation,
  or an owner who works in the financial industry as listed above, needs
  Alpha Vantage's commercial agreement.
- Storage: the terms say nothing; under the restrictive reading (plan 3g)
  the add-on keeps answers in memory for five minutes only and builds no
  price history.
- Notice in every result: personal, non-commercial use only; quotes are
  end-of-day prices. The personal-use limits and the quota are shown when the
  key is entered (the setting's description).
- Limits: "25 API requests per day" with a free key
  ([support FAQ](https://www.alphavantage.co/support/)); a search, a quote or
  a daily history costs one call each, so the free key covers a few quotes,
  not a portfolio of a few dozen positions. The add-on keeps to five calls a
  minute (its own choice) and reuses answers for five minutes. The key never
  appears in the log.
- Data: `GLOBAL_QUOTE` "is updated at the end of each trading day for all
  users"; realtime and 15-minute delayed US data are premium, so the add-on
  reports the price as a close. `TIME_SERIES_DAILY` returns raw (unadjusted)
  bars; "compact returns only the latest 100 data points", the full series
  is premium, so the add-on asks for compact and warns (`history_limit`)
  when a requested start lies earlier. No ISIN lookup.
- Symbols: US listings have no suffix; the add-on maps the suffixes the
  documentation and its search answers show to MICs: `LON` (XLON), `DEX`
  (XETR), `FRK` (XFRA), `TRT` (XTSE), `TRV` (XTSX), `BSE` (XBOM), `SHH`
  (XSHG), `SHZ` (XSHE). Other suffixes appear in search results without a
  MIC and cannot be quoted.
- Units: London (`.LON`) pound listings are priced in pence; the search
  reports them as GBX (in one documentation example as GBP). London also
  lists lines in other currencies (USD, EUR). Quote and history carry no
  currency, so the add-on asks the search once per LON symbol: GBP or GBX
  means GBX, any other currency stays as reported.
- Errors: Alpha Vantage answers HTTP 200 with `Error Message` (unknown
  symbol, missing or invalid key), `Information` (daily limit, premium
  function, demo key) or `Note`. The add-on maps them to its own messages and
  never passes the service's text on. The support FAQ asks that a published
  library or wrapper "preserves the content of our JSON/CSV responses in both
  success and error cases"; the add-on is not such a wrapper and answers
  with its own messages, so no service text reaches the AI.
