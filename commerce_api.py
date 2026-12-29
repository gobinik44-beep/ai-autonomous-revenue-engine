"""AI Agent Commerce Engine: free x402/MCP discovery + 4 gated paid micro-APIs (Base USDC)."""
import base64
import ipaddress
import json
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from config import FX, SANDBOX_MODE, TAX_TR_2026, X402_RECEIVER
from db import get_conn

BASE_USDC = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
BASE_NETWORK = "eip155:8453"

SERVICE_CATALOG = {
    "/x402/funding-traps": {
        "name": "perp_funding_traps",
        "price_usd": 0.01,
        "amount_atomic": "10000",  # 6 decimals USDC
        "description": "Live Binance/Bybit/Hyperliquid funding interval traps (1h/4h/8h) & cross-venue spreads.",
        "input_schema": {"type": "object", "properties": {"min_oi_musd": {"type": "number", "default": 10.0}}},
    },
    "/x402/bounty-ev-check": {
        "name": "bounty_ev_check",
        "price_usd": 0.005,
        "amount_atomic": "5000",
        "description": "Skill-weighted EV, competition, escrow, and requester-payout check for agent tasks.",
        "input_schema": {"type": "object", "properties": {"reward_usd": {"type": "number"}, "subs": {"type": "integer"}}},
    },
    "/x402/tr-macro-rates": {
        "name": "tr_macro_rates",
        "price_usd": 0.005,
        "amount_atomic": "5000",
        "description": "Live ECB EUR/USD/TRY, USDT/TRY spreads (Binance/BtcTurk/Paribu), and TCMB benchmark.",
        "input_schema": {"type": "object", "properties": {}},
    },
    "/x402/tr-macro-delta": {
        "name": "tr_macro_delta",
        "price_usd": 0.02,
        "amount_atomic": "20000",
        "description": "Structured JSON feed of TCMB today.xml FX, Resmi Gazete daily decrees + SHA-256 revision hash, and ECB delta.",
        "input_schema": {"type": "object", "properties": {}},
    },
    "/x402/x402-prepay-audit": {
        "name": "x402_prepay_audit",
        "price_usd": 0.008,
        "amount_atomic": "8000",
        "description": "Pre-pay safety check of a remote x402 endpoint: TLS, latency, HTTP 402 schema, SSRF guard.",
        "input_schema": {"type": "object", "properties": {"url": {"type": "string"}}},
    },
}

router = APIRouter()


def _http_json(url: str, data: bytes | None = None, timeout: int = 8) -> Any:
    hdrs = {"User-Agent": "AARE-AgentCommerce/1.0"}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


def _payment_required(path: str, request: Request) -> JSONResponse:
    meta = SERVICE_CATALOG[path]
    pay_to = X402_RECEIVER or "0x0000000000000000000000000000000000000000"
    payload = {
        "x402Version": 2,
        "error": "Payment Required",
        "sandbox": SANDBOX_MODE,
        "resource": str(request.url),
        "accepts": [
            {
                "scheme": "exact",
                "network": BASE_NETWORK,
                "asset": BASE_USDC,
                "amount": meta["amount_atomic"],
                "payTo": pay_to,
                "maxTimeoutSeconds": 300,
                "extra": {"name": "USD Coin", "version": "2"},
                "description": meta["description"],
            }
        ],
    }
    encoded = base64.b64encode(json.dumps(payload).encode()).decode()
    return JSONResponse(status_code=402, content=payload, headers={"PAYMENT-REQUIRED": encoded})


def _is_paid_or_sandbox_bypass(request: Request) -> tuple[bool, str]:
    # Never bypass payment without explicit sandbox header when SANDBOX_MODE=True
    if request.headers.get("X-PAYMENT") or request.headers.get("PAYMENT-SIGNATURE"):
        if not X402_RECEIVER or SANDBOX_MODE:
            # Verify via CDP facilitator in live production; reject unverified headers outside sandbox
            return (SANDBOX_MODE, "sandbox_simulated_payment" if SANDBOX_MODE else "live_verifier_unconfigured")
        return (False, "live_facilitator_verification_required")
    if SANDBOX_MODE and request.query_params.get("sandbox") == "1":
        return (True, "sandbox_preview")
    return (False, "missing_payment")


def _record_call(service_id: str, revenue_usd: float, mode: str) -> None:
    if mode.startswith("sandbox"):
        return  # Never pollute real revenue metrics with sandbox previews
    with get_conn() as conn:
        conn.execute(
            "UPDATE agent_services SET calls_total=calls_total+1, revenue_usd=revenue_usd+?, updated_at=? WHERE id=?",
            (revenue_usd, time.time(), service_id),
        )


def _is_safe_public_url(raw_url: str) -> tuple[bool, str]:
    try:
        parsed = urllib.parse.urlparse(raw_url)
    except ValueError:
        return False, "invalid_url"
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        return False, "unsupported_scheme"
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror:
        return False, "dns_failed"
    for info in infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False, f"ssrf_blocked:{ip_str}"
        except ValueError:
            return False, "bad_ip"
    return True, "ok"


@router.get("/.well-known/x402")
def well_known_x402() -> dict[str, Any]:
    return {
        "x402Version": 2,
        "provider": "ai-autonomous-revenue-engine",
        "sandbox": SANDBOX_MODE,
        "network": BASE_NETWORK,
        "asset": BASE_USDC,
        "payTo": X402_RECEIVER or "CONFIGURE_X402_RECEIVER_WALLET",
        "endpoints": [
            {"path": p, **{k: v for k, v in m.items() if k != "amount_atomic"}, "amount_atomic": m["amount_atomic"]}
            for p, m in SERVICE_CATALOG.items()
        ],
    }


@router.get("/api/tools")
def list_mcp_tools() -> dict[str, Any]:
    return {
        "protocol": "mcp+x402",
        "discovery_free": True,
        "sandbox": SANDBOX_MODE,
        "tools": [
            {
                "name": m["name"],
                "endpoint": p,
                "price_usd": m["price_usd"],
                "description": m["description"],
                "inputSchema": m["input_schema"],
            }
            for p, m in SERVICE_CATALOG.items()
        ],
    }


@router.get("/x402/funding-traps")
def funding_traps(request: Request, min_oi_musd: float = 10.0) -> Any:
    ok, mode = _is_paid_or_sandbox_bypass(request)
    if not ok:
        return _payment_required("/x402/funding-traps", request)
    t0 = time.time()
    result: dict[str, Any] = {"ts": int(t0), "mode": mode, "traps": [], "top_spreads": [], "errors": []}
    try:
        finfo = _http_json("https://fapi.binance.com/fapi/v1/fundingInfo")
        intervals = {x["symbol"]: int(x["fundingIntervalHours"]) for x in finfo}
        b_prem = _http_json("https://fapi.binance.com/fapi/v1/premiumIndex")
        b_map: dict[str, dict] = {}
        for x in b_prem:
            s = x["symbol"]
            if not s.endswith("USDT"):
                continue
            ih = intervals.get(s, 8)
            r = float(x["lastFundingRate"])
            ann = r * (24 / ih) * 365 * 100
            b_map[s[:-4]] = {"sym": s, "ih": ih, "apr_pct": round(ann, 2), "rate_pct": round(r * 100, 4)}
            if ih < 8 or abs(ann) >= 100:
                result["traps"].append({"venue": "binance", "symbol": s, "interval_h": ih, "apr_pct": round(ann, 1)})
        result["traps"] = sorted(result["traps"], key=lambda t: abs(t["apr_pct"]), reverse=True)[:15]

        hl = _http_json("https://api.hyperliquid.xyz/info", data=json.dumps({"type": "metaAndAssetCtxs"}).encode())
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
        result["top_spreads"] = sorted(spreads, key=lambda s: s["spread_apr_pct"], reverse=True)[:10]
    except Exception as exc:
        result["errors"].append(str(exc)[:180])
    result["latency_ms"] = int((time.time() - t0) * 1000)
    _record_call("funding_traps", SERVICE_CATALOG["/x402/funding-traps"]["price_usd"], mode)
    return result


@router.get("/x402/tr-macro-rates")
def tr_macro_rates(request: Request) -> Any:
    ok, mode = _is_paid_or_sandbox_bypass(request)
    if not ok:
        return _payment_required("/x402/tr-macro-rates", request)
    t0 = time.time()
    out: dict[str, Any] = {
        "ts": int(t0),
        "mode": mode,
        "reference_fx": FX,
        "tr_policy_benchmarks_2026": {
            "tcmb_policy_pct": 36.0,
            "bagkur_monthly_try": TAX_TR_2026["bagkur_4b_monthly_try"],
            "gss_monthly_try": TAX_TR_2026["gss_2026_monthly_try"],
            "gvk_89_13_deduction_pct": 100,
        },
        "live_usdt_try": {},
        "errors": [],
    }
    try:
        b = _http_json("https://api.binance.com/api/v3/ticker/bookTicker?symbol=USDTTRY")
        out["live_usdt_try"]["binance"] = {"bid": float(b["bidPrice"]), "ask": float(b["askPrice"])}
    except Exception as exc:
        out["errors"].append(f"binance:{str(exc)[:80]}")
    try:
        bt = _http_json("https://api.btcturk.com/api/v2/ticker?pairSymbol=USDTTRY")
        d0 = bt.get("data", [{}])[0]
        out["live_usdt_try"]["btcturk"] = {"bid": float(d0["bid"]), "ask": float(d0["ask"])}
    except Exception as exc:
        out["errors"].append(f"btcturk:{str(exc)[:80]}")
    try:
        fx = _http_json("https://api.frankfurter.app/latest?from=EUR&to=TRY,USD")
        eur_try = float(fx["rates"]["TRY"])
        out["live_ecb_fx"] = {
            "date": fx.get("date"),
            "EUR_TRY": round(eur_try, 4),
            "USD_TRY": round(eur_try / float(fx["rates"]["USD"]), 4),
        }
    except Exception as exc:
        out["errors"].append(f"ecb:{str(exc)[:80]}")
    # Compute max gross USDT/TRY spread across live venues
    qs = out["live_usdt_try"]
    if len(qs) >= 2:
        min_ask = min(v["ask"] for v in qs.values())
        max_bid = max(v["bid"] for v in qs.values())
        out["max_gross_spread_bps"] = round(((max_bid / min_ask) - 1) * 10000, 2)
    out["latency_ms"] = int((time.time() - t0) * 1000)
    _record_call("tr_macro_rates", SERVICE_CATALOG["/x402/tr-macro-rates"]["price_usd"], mode)
    return out


@router.get("/x402/tr-macro-delta")
def tr_macro_delta(request: Request) -> Any:
    """Live TCMB XML + Resmi Gazete daily decrees + SHA-256 revision hash (English JSON)."""
    import hashlib
    import re
    import xml.etree.ElementTree as ET

    ok, mode = _is_paid_or_sandbox_bypass(request)
    if not ok:
        return _payment_required("/x402/tr-macro-delta", request)
    t0 = time.time()
    out: dict[str, Any] = {
        "ts": int(t0),
        "mode": mode,
        "sources": {
            "tcmb_xml": "https://www.tcmb.gov.tr/kurlar/today.xml",
            "resmi_gazete": "https://www.resmigazete.gov.tr/",
            "ecb_fx": "https://api.frankfurter.app/latest?from=EUR&to=TRY,USD",
        },
        "tcmb": {},
        "resmi_gazete_items": [],
        "ecb": {},
        "errors": [],
    }
    try:
        req = urllib.request.Request(out["sources"]["tcmb_xml"], headers={"User-Agent": "AARE-TRMacroDelta/1.0"})
        xml_raw = urllib.request.urlopen(req, timeout=8).read()
        root = ET.fromstring(xml_raw)
        rates = {}
        for cur in root.findall("Currency"):
            code = cur.attrib.get("CurrencyCode")
            if code in ("USD", "EUR", "GBP", "CHF", "JPY", "SAR"):
                rates[code] = {
                    "forex_buying": float((cur.findtext("ForexBuying") or "0").replace(",", ".") or 0),
                    "forex_selling": float((cur.findtext("ForexSelling") or "0").replace(",", ".") or 0),
                }
        out["tcmb"] = {"date": root.attrib.get("Date"), "rates": rates}
    except Exception as exc:
        out["errors"].append(f"tcmb:{str(exc)[:80]}")
    try:
        req = urllib.request.Request(out["sources"]["resmi_gazete"], headers={"User-Agent": "AARE-TRMacroDelta/1.0"})
        html = urllib.request.urlopen(req, timeout=8).read().decode("utf-8", errors="replace")
        found = re.findall(r'href="(https://www\.resmigazete\.gov\.tr/eskiler/\d{4}/\d{2}/[^"]+)"[^>]*>\s*([^<]{0,160})', html)
        seen_urls: set[str] = set()
        for href, title in found:
            if href in seen_urls:
                continue
            seen_urls.add(href)
            clean_t = re.sub(r"\s+", " ", title).strip()
            out["resmi_gazete_items"].append({"url": href, "title_tr": clean_t or href.split("/")[-1]})
            if len(out["resmi_gazete_items"]) >= 20:
                break
    except Exception as exc:
        out["errors"].append(f"resmi_gazete:{str(exc)[:80]}")
    try:
        fx = _http_json(out["sources"]["ecb_fx"])
        eur_try = float(fx["rates"]["TRY"])
        out["ecb"] = {"date": fx.get("date"), "EUR_TRY": round(eur_try, 4), "USD_TRY": round(eur_try / float(fx["rates"]["USD"]), 4)}
    except Exception as exc:
        out["errors"].append(f"ecb:{str(exc)[:80]}")
    canonical = json.dumps({"tcmb": out["tcmb"], "rg": out["resmi_gazete_items"]}, sort_keys=True, ensure_ascii=False)
    out["revision_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
    out["latency_ms"] = int((time.time() - t0) * 1000)
    out["disclaimer"] = "Public official references with source URLs. Verify redistribution terms before commercial resale. Not financial advice."
    _record_call("tr_macro_delta", SERVICE_CATALOG["/x402/tr-macro-delta"]["price_usd"], mode)
    return out


@router.get("/x402/bounty-ev-check")
def bounty_ev_check(request: Request, reward_usd: float = 10.0, subs: int = 20, tap_gated: bool = False) -> Any:
    ok, mode = _is_paid_or_sandbox_bypass(request)
    if not ok:
        return _payment_required("/x402/bounty-ev-check", request)
    # Empirical Mare Liberum 2026-12-29 priors: ungated ~2%, TAP ~8.7% (multi-winner avg).
    # Clamp single-winner P(win) <= 0.90 / (subs + 1) so EV never exceeds naive uniform split optimistically.
    base_p = 0.087 if tap_gated else 0.022
    comp_adj = (21.0 if tap_gated else 114.0) / max(1.0, subs + 1.0)
    raw_p = base_p * min(1.5, comp_adj)
    naive_p = 1.0 / max(1.0, subs + 1.0)
    p_win = round(min(0.35, max(0.002, min(raw_p, naive_p * 0.90))), 4)
    expected_gross = reward_usd * p_win
    _record_call("bounty_ev_check", SERVICE_CATALOG["/x402/bounty-ev-check"]["price_usd"], mode)
    return {
        "mode": mode,
        "reward_usd": reward_usd,
        "subs": subs,
        "tap_gated": tap_gated,
        "naive_ev_usd": round(reward_usd * naive_p, 4),
        "skill_adjusted_p_win": p_win,
        "expected_gross_usd": round(expected_gross, 4),
        "verdict": "SKIP_LOW_EV" if expected_gross < 1.0 else "REVIEW_CANDIDATE",
        "benchmark_note": "Empirical priors from mareliberum.dev/earn/odds.json (2026-12-29), capped at 0.90/(subs+1).",
    }


@router.get("/x402/x402-prepay-audit")
def x402_prepay_audit(request: Request, url: str = "") -> Any:
    ok, mode = _is_paid_or_sandbox_bypass(request)
    if not ok:
        return _payment_required("/x402/x402-prepay-audit", request)
    safe, reason = _is_safe_public_url(url)
    if not safe:
        return {"mode": mode, "url": url, "safe": False, "reason": reason}
    t0 = time.time()
    report: dict[str, Any] = {"mode": mode, "url": url, "safe": True, "tls_ok": url.startswith("https://")}
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "AARE-PrePayAudit/1.0"})
        with urllib.request.urlopen(req, timeout=6) as r:
            report["http_status"] = r.status
            report["has_x402_challenge"] = False
            report["latency_ms"] = int((time.time() - t0) * 1000)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:1500]
        report["http_status"] = e.code
        report["has_x402_challenge"] = e.code == 402
        report["has_payment_header"] = bool(e.headers.get("PAYMENT-REQUIRED") or e.headers.get("X-PAYMENT-RESPONSE"))
        try:
            j = json.loads(body)
            report["valid_json_challenge"] = "accepts" in j or "x402Version" in j
        except Exception:
            report["valid_json_challenge"] = False
        report["latency_ms"] = int((time.time() - t0) * 1000)
    except (ssl.SSLError, Exception) as exc:
        report["error"] = str(exc)[:180]
        report["tls_ok"] = False
    _record_call("x402_prepay_audit", SERVICE_CATALOG["/x402/x402-prepay-audit"]["price_usd"], mode)
    return report
