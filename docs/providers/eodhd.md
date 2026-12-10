# eodhd: stock and ETF prices and history

- Interface: `https://eodhd.com/api` (`/search`, `/real-time`, `/eod`,
  `/intraday`) with the owner's key as `api_token`.
- Used for: `search_instrument`, `quote`, `history`, and `indicators` on
  securities.
- Terms: [personal use](https://eodhd.com/help/personal-use) covers software
  that runs for the owner alone, including automated calculations, as long as
  neither data nor results are provided to anyone else. The key belongs to one
  person; managing other people's money or a business is commercial use.
- Result (checked 2026-12-10): **allowed for personal use**. One palaia
  installation serves its owner; a team installation that shares results
  needs EODHD's commercial licence.
- Notice in every result: data under the owner's own EODHD plan; delayed
  quotes lag 15-20 minutes. The personal-use limits are shown when the key
  is entered (the setting's description).
- Limits: the free plan allows 20 calls a day; the add-on keeps to 300 calls a
  minute and reuses answers for a minute. The key never appears in the log.
