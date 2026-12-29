"""Apify Actor: Interval-accurate Binance vs Hyperliquid funding traps & spreads."""
import json
import os
import time
import urllib.request


def _get_json(url: str, data: bytes | None = None, timeout: int = 10):
    hdrs = {"User-Agent": "PerpFundingTraps-Actor/1.0"}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


def run_scan(min_oi_musd: float = 10.0) -> dict:
    finfo = _get_json("https://fapi.binance.com/fapi/v1/fundingInfo")
    intervals = {x["symbol"]: int(x["fundingIntervalHours"]) for x in finfo}
    b_prem = _get_json("https://fapi.binance.com/fapi/v1/premiumIndex")
    b_map = {}
    traps = []
    for x in b_prem:
        s = x["symbol"]
        if not s.endswith("USDT"):
            continue
        ih = intervals.get(s, 8)
        r = float(x["lastFundingRate"])
        ann = r * (24 / ih) * 365 * 100
        b_map[s[:-4]] = {"sym": s, "ih": ih, "apr_pct": round(ann, 2)}
        if ih < 8 or abs(ann) >= 100:
            traps.append({"venue": "binance", "symbol": s, "interval_h": ih, "apr_pct": round(ann, 1)})

    hl = _get_json("https://api.hyperliquid.xyz/info", data=json.dumps({"type": "metaAndAssetCtxs"}).encode())
    spreads = []
    for u, c in zip(hl[0]["universe"], hl[1]):
        name = u["name"]
        mark = float(c.get("markPx", 0) or 0)
        oi_musd = (float(c.get("openInterest", 0) or 0) * mark) / 1e6
        if oi_musd < min_oi_musd:
            continue
        mapped = "1000" + name[1:] if name.startswith("k") and len(name) > 1 and name[1].isupper() else name
        if mapped in b_map:
            hl_apr = float(c.get("funding", 0) or 0) * 24 * 365 * 100
            bn = b_map[mapped]
            diff = bn["apr_pct"] - hl_apr
            spreads.append({
                "pair": mapped,
                "long_venue": "hyperliquid" if diff > 0 else "binance",
                "short_venue": "binance" if diff > 0 else "hyperliquid",
                "spread_apr_pct": round(abs(diff), 2),
                "hl_apr_pct": round(hl_apr, 2),
                "bn_apr_pct": bn["apr_pct"],
                "bn_interval_h": bn["ih"],
                "hl_oi_musd": round(oi_musd, 1),
            })

    return {
        "ts_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "traps_count": len(traps),
        "traps": sorted(traps, key=lambda t: abs(t["apr_pct"]), reverse=True)[:20],
        "top_spreads": sorted(spreads, key=lambda s: s["spread_apr_pct"], reverse=True)[:15],
        "disclaimer": "Public market data only. Not investment advice.",
    }


def main() -> None:
    if os.environ.get("APIFY_IS_AT_HOME") == "1":
        import asyncio
        from apify import Actor

        async def _run() -> None:
            async with Actor:
                inp = await Actor.get_input() or {}
                await Actor.push_data(run_scan(float(inp.get("minOiMusd", 10.0))))

        asyncio.run(_run())
    else:
        print(json.dumps(run_scan(), indent=2))


if __name__ == "__main__":
    main()
