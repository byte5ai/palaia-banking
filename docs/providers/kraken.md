# kraken: crypto prices and history

- Interface: `https://api.kraken.com/0/public` (`Ticker`, `OHLC`); no key.
- Used for: `crypto_quote`, `crypto_history`, and `indicators` on coins.
- Terms: Kraken's API documentation says permission is needed only for
  "non-personal commercial use" of the public market data.
- Result (checked 2026-12-10): **allowed for personal use**. Only pairs traded
  on Kraken; OHLC returns the most recent 720 bars per interval.
- Notice in every result: Kraken public market data, for personal use.
- Limits the add-on keeps: one call a second.
