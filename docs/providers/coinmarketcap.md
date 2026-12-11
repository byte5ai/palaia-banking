# coinmarketcap: crypto prices

The adapter works in two modes: with the owner's key (keyed API), or without
one through the keyless public API. Every result says which in
`metadata.extras.coinmarketcap_keyless` and whether the price may be kept
(`metadata.extras.storage_allowed`: true with a key, false keyless).

- Interface: `GET https://pro-api.coinmarketcap.com/v3/cryptocurrency/quotes/latest`
  with the owner's key in `X-CMC_PRO_API_KEY`. The v2 endpoint is deprecated.
- Used for: `crypto_quote`.
- Terms: [API Terms of Use, Personal](https://pro.coinmarketcap.com/user-agreement-personal/)
  allow viewing, downloading and caching for one's own use; no
  redistribution, no sharing of the key, no commercial use, storage only as a
  cache. No clause on AI or machine use was found.
- Result (checked 2026-12-10): **allowed for personal use**.
- Note (2026-12-10): CoinMarketCap's pricing page now describes the free Basic
  plan with 15,000 call credits a month, 50 calls a minute and commercial use
  of latest data. The add-on keeps to the stricter personal terms until those
  terms are checked again.
- Plans: CoinMarketCap's OpenAPI spec lists `/v3/cryptocurrency/quotes/latest`
  for every plan from Basic up (the HTML reference page names only Growth and
  Enterprise; the spec is the more detailed source). `/v3/cryptocurrency/quotes/historical`
  is on Basic too (intraday 1 month, daily 1 year); the add-on does not use it yet.

## Keyless public API (checked 2026-12-10, used when no key is set)

- Interface: `https://pro-api.coinmarketcap.com/public-api` plus the keyed
  path, no key and no account; same answers as the keyed API (a live
  `quotes/latest` call answered identically shaped JSON). 35 endpoints, among
  them `/v3/cryptocurrency/quotes/latest`, `/v2/simple/price`,
  `/v2/tools/price-conversion` and DEX data; no price history for coins
  (`/v1/k-line/candles` covers DEX pools only). Rate limit: one pool per IP
  address, no number published; 429 means back off.
- Terms: the keyless OpenAPI spec names the website's
  [Terms of Use](https://coinmarketcap.com/legal/terms/) (last updated
  24 Nov 2025), not the API terms. They are written for the website and app:
  - personal, non-commercial use only, unless agreed separately (2.1);
  - no automated data gathering, and no downloading or storing of content,
    "unless expressly authorized by CMC" (5.1.04). CMC's own documentation of
    the keyless API authorises automated access expressly (checked
    2026-12-11, [Keyless Public API](https://coinmarketcap.com/api/documentation/pro-api-reference/keyless-public-api/)):
    it "gets authoritative crypto market data into a script, an agent, or a
    prototype", shows a polling script, says "Keyless calls run the same way
    at any scale" and offers the keyless OpenAPI file to load "into an SDK
    generator, Postman, or an AI agent". Storing is authorised nowhere, so the
    add-on does not store keyless data;
  - no aggregating content to make it available to third parties (5.1.02);
  - content may not be the basis of a financial product without CMC's written
    consent (disclaimer section);
  - no clause on AI or machine use of the data (the AI clause covers CMC's own
    AI features), no attribution required.
- Result: **allowed with conditions, for personal use**: one owner, no
  business use, nothing passed on, and no storage beyond answering the
  request. A short in-memory reuse is the same as answering the request;
  keeping prices (for example a portfolio's price history) is not covered,
  which the keyed personal terms do allow as a cache.
- Symbols are not unique on CoinMarketCap (`BTC` matches 14 coins); the
  adapter picks the active coin with the best rank and says so in a warning.
- Notice in every result: personal, non-commercial use, not to be passed on;
  keyless data may not be stored.
- Limits the add-on keeps: 50 calls a minute with a key, 20 keyless (its own
  choice; CoinMarketCap publishes no number for the keyless pool); answers
  are reused in memory for 60 seconds (CoinMarketCap refreshes every 60
  seconds).
