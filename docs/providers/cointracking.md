# cointracking: the owner's own crypto portfolio

- Interface: `POST https://cointracking.info/api/v1/` (`getBalance`,
  `getGains`), signed with the owner's key and secret (HMAC-SHA512 over the
  form body, increasing nonce).
- Used for: `crypto_portfolio`.
- Terms: the API returns the account owner's own data (trades, balances,
  gains), not general market prices; it needs the PRO plan or higher.
- Result (checked 2026-12-10): **allowed**; the data is the owner's own.
- Notice in every result: the owner's CoinTracking account; values and gains
  are CoinTracking's calculation.
- Limits: 20 calls an hour on PRO and EXPERT, 60 on UNLIMITED; CoinTracking
  blocks the account above that. The add-on keeps to 20 an hour and reuses
  each answer for ten minutes; a restart of the add-on resets its count, so
  restarts in quick succession can still reach CoinTracking's limit.
