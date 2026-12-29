# Perp Funding Interval Traps & Cross-Venue Spread Radar

Interval-accurate (`1h` / `4h` / `8h`) perpetual futures funding rate scanner comparing Binance (`fundingInfo` + `premiumIndex`) against Hyperliquid live OI and funding.

- Flags annualized funding traps where 1h/4h intervals cause 2x–8x mispricing vs naive 8h assumptions.
- Zero API keys required (uses public read-only exchange endpoints).
- Free 30-day validation pilot built from `ai-autonomous-revenue-engine`.
