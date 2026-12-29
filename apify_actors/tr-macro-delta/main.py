"""Apify Actor: TR Macro Delta (zero-config local fallback + Apify SDK compatible)."""
import hashlib
import json
import os
import re
import time
import urllib.request
import xml.etree.ElementTree as ET


def _get_bytes(url: str, timeout: int = 10) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "TRMacroDelta-Actor/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def run_snapshot(include_rg: bool = True, include_usdt_try: bool = True) -> dict:
    out = {
        "ts_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "tcmb": {},
        "resmi_gazete_items": [],
        "ecb": {},
        "usdt_try": {},
        "errors": [],
    }
    try:
        root = ET.fromstring(_get_bytes("https://www.tcmb.gov.tr/kurlar/today.xml"))
        rates = {}
        for cur in root.findall("Currency"):
            code = cur.attrib.get("CurrencyCode")
            if code in ("USD", "EUR", "GBP", "CHF", "JPY", "SAR"):
                rates[code] = {
                    "forex_buying": float((cur.findtext("ForexBuying") or "0").replace(",", ".") or 0),
                    "forex_selling": float((cur.findtext("ForexSelling") or "0").replace(",", ".") or 0),
                }
        out["tcmb"] = {"date": root.attrib.get("Date"), "source": "https://www.tcmb.gov.tr/kurlar/today.xml", "rates": rates}
    except Exception as exc:
        out["errors"].append(f"tcmb:{str(exc)[:100]}")

    if include_rg:
        try:
            html = _get_bytes("https://www.resmigazete.gov.tr/").decode("utf-8", errors="replace")
            found = re.findall(r'href="(https://www\.resmigazete\.gov\.tr/eskiler/\d{4}/\d{2}/[^"]+)"[^>]*>\s*([^<]{0,160})', html)
            seen = set()
            for href, title in found:
                if href in seen:
                    continue
                seen.add(href)
                out["resmi_gazete_items"].append({"url": href, "title_tr": re.sub(r"\s+", " ", title).strip() or href.split("/")[-1]})
                if len(out["resmi_gazete_items"]) >= 25:
                    break
        except Exception as exc:
            out["errors"].append(f"resmi_gazete:{str(exc)[:100]}")

    try:
        fx = json.loads(_get_bytes("https://api.frankfurter.app/latest?from=EUR&to=TRY,USD").decode("utf-8"))
        eur_try = float(fx["rates"]["TRY"])
        out["ecb"] = {"date": fx.get("date"), "EUR_TRY": round(eur_try, 4), "USD_TRY": round(eur_try / float(fx["rates"]["USD"]), 4)}
    except Exception as exc:
        out["errors"].append(f"ecb:{str(exc)[:100]}")

    if include_usdt_try:
        for venue, url in (
            ("binance", "https://api.binance.com/api/v3/ticker/bookTicker?symbol=USDTTRY"),
            ("btcturk", "https://api.btcturk.com/api/v2/ticker?pairSymbol=USDTTRY"),
        ):
            try:
                d = json.loads(_get_bytes(url).decode("utf-8"))
                if venue == "binance":
                    out["usdt_try"]["binance"] = {"bid": float(d["bidPrice"]), "ask": float(d["askPrice"])}
                else:
                    row = (d.get("data") or [{}])[0]
                    out["usdt_try"]["btcturk"] = {"bid": float(row["bid"]), "ask": float(row["ask"])}
            except Exception as exc:
                out["errors"].append(f"{venue}:{str(exc)[:80]}")
        if len(out["usdt_try"]) >= 2:
            min_ask = min(v["ask"] for v in out["usdt_try"].values())
            max_bid = max(v["bid"] for v in out["usdt_try"].values())
            out["max_usdt_try_spread_bps"] = round((max_bid / min_ask - 1) * 10000, 2)

    canonical = json.dumps({"tcmb": out["tcmb"], "rg": out["resmi_gazete_items"]}, sort_keys=True, ensure_ascii=False)
    out["revision_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
    return out


def main() -> None:
    if os.environ.get("APIFY_IS_AT_HOME") == "1":
        import asyncio
        from apify import Actor

        async def _run() -> None:
            async with Actor:
                inp = await Actor.get_input() or {}
                item = run_snapshot(inp.get("includeResmiGazete", True), inp.get("includeCryptoUsdtTry", True))
                await Actor.push_data(item)

        asyncio.run(_run())
    else:
        print(json.dumps(run_snapshot(), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
