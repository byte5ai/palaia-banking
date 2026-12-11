# massive: US stock and ETF closing prices and history

Massive was formerly Polygon.io.

- Interface: `https://api.massive.com` (`/v3/reference/tickers`,
  `/v2/aggs/ticker/{ticker}/prev`, `/v2/aggs/ticker/{ticker}/range/1/day/…`)
  with the owner's key as `Authorization: Bearer` header, so the key never
  appears in a URL. Only endpoints in the free Stocks Basic plan are used; the
  snapshot endpoints need Stocks Starter or higher.
- Used for: `search_instrument` (name, ticker, or a US ISIN through its
  CUSIP), `quote` (the previous trading day's close), `history` (daily bars;
  split-adjusted by default, which the result states as `basis:
  "split_adjusted"`; as traded, `basis: "as_traded"`, when the caller asks
  for it, as the portfolio's valuations on past days do), and `indicators` on
  US securities. US markets only.
- Terms: [Massive for Individuals Terms of Service](https://massive.com/legal/individuals-terms-of-service)
  (last updated 2026-11-24) and the
  [Market Data Terms of Service](https://massive.com/legal/market-data-terms-of-service)
  (last updated 2026-11-03), which govern the data itself.
  - Individuals terms §2: the right to use the services "solely for your own
    personal, non-commercial, and non-business purposes. You may use supported
    interfaces to build and run your own personal applications and analyses".
  - Individuals terms §7: "Third-Party Services include AI tools, agents,
    hosting providers and other services you choose to connect to the
    Services or use with Information. If you use one with Information, it may
    process the Information only on your behalf and within your rights under
    the Agreement. You are responsible for the services you connect and the
    permissions you give them, and you may not let them use Information for
    their own purposes or make it available to anyone else."
  - Market Data Terms §1: a licence "to access, download, store and use the
    Information included in your plan, add-ons and purchases, solely for your
    own personal, non-business and non-commercial use".
  - Market Data Terms §5(c): "a tool or service that processes Information
    only on your behalf, as described in Section 7 of the Terms, is not anyone
    else for this purpose, but it may not use the Information for its own
    purposes or make it available to others."
  - Market Data Terms §5(g): you may not "Use Information to train, fine-tune
    or distill an artificial-intelligence or machine-learning model unless
    expressly permitted and all applicable Third Party Provider requirements
    are satisfied, or permit an AI tool or other third-party service to use
    Information for its own purposes."
  - Market Data Terms §5(a): you may not "remove any trademarks transmitted
    with the Information".
  - Market Data Terms §3: where data requires Non-Professional eligibility,
    the user warrants it; "Personal use under the Terms and Non-Professional
    status under an exchange's rules are separate requirements."
  - When the licence ends, the data must be deleted "promptly, and in any
    event within thirty (30) days, including downloaded files, stored copies
    and caches", also by "any tool or service that holds it on your behalf".
- Result (checked 2026-12-11): **allowed with conditions**. One palaia
  installation serves its owner under the owner's own key; the add-on
  processes the data only on the owner's behalf and uses it for nothing of
  its own. Conditions for the owner: personal, non-commercial use only,
  Non-Professional status, and an AI provider that does not train on the
  owner's conversations (§5(g); turn that use off in the AI app). A team
  installation that shares results is not covered.
- Storage: allowed by the terms, but only until the licence ends; the data
  must then be deleted within 30 days, and the add-on cannot see when that
  happens. So the restrictive reading applies (plan 3g): every Massive result
  says `storage_allowed: false`, and nothing from Massive is written to disk.
  The portfolio keeps no Massive price as a last valuation price, no Massive
  name, FIGI, type or currency with an instrument (an instrument resolved
  through Massive is stored as the owner named it), and no Massive symbol of
  a watchlist instrument. Answers are kept in memory for a minute only, so
  nothing remains after the licence ends.
- Notice in every result: data under the owner's own Massive plan, for
  personal, non-commercial use; quotes are the previous trading day's close.
  Names and identifiers in the data are passed on as delivered. The
  conditions above are shown when the key is entered (the setting's
  description).
- Limits: the free Stocks Basic plan allows 5 calls a minute, end-of-day data
  (a trading day from 8:15 PM New York time) and two years of history; paid
  individual plans from 29 USD a month have no call limit. A quote or a daily
  history costs one call, a quote by ISIN one more. Massive answers a call
  over its limit with HTTP 429, which the add-on reports as quota used up and
  does not retry; it sets no lower limit of its own, so paid plans are not
  slowed down. Without an end date, `history` ends on the last day the free
  plan serves.
