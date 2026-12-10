# coinmarketcap: crypto prices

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
- Not used: the keyless public API (`/public-api/...`); its terms are not
  checked yet (byte5ai/palaia-finance#10).
- Symbols are not unique on CoinMarketCap (`BTC` matches 14 coins); the
  adapter picks the active coin with the best rank and says so in a warning.
- Notice in every result: data under the owner's key, not to be passed on.
- Limits the add-on keeps: 50 calls a minute; answers are reused for 60
  seconds (CoinMarketCap refreshes every 60 seconds).
