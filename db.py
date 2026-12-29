"""SQLite WAL storage for opportunities, platforms, submissions, ledger, and learning."""
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from config import DB_PATH, PLATFORMS

SCHEMA = """
CREATE TABLE IF NOT EXISTS platforms (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    url TEXT NOT NULL,
    status TEXT NOT NULL,
    payout_proof TEXT NOT NULL,
    turkey_ok INTEGER NOT NULL,
    individual_ok INTEGER NOT NULL,
    kyc TEXT NOT NULL,
    tax_note TEXT NOT NULL,
    rail TEXT NOT NULL,
    min_payout_usd REAL NOT NULL,
    competition TEXT NOT NULL,
    ai_allowed INTEGER NOT NULL,
    automation_score REAL NOT NULL,
    startup_usd REAL NOT NULL,
    first_payout_days INTEGER NOT NULL,
    verdict TEXT NOT NULL,
    notes TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS opportunities (
    id TEXT PRIMARY KEY,
    platform_id TEXT NOT NULL,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    category TEXT NOT NULL,
    mode TEXT NOT NULL,
    reward_usd REAL NOT NULL,
    currency TEXT NOT NULL,
    escrow_verified INTEGER NOT NULL,
    region_ok INTEGER NOT NULL,
    ai_allowed INTEGER NOT NULL,
    tap_gated INTEGER NOT NULL,
    submissions INTEGER NOT NULL,
    pitches INTEGER NOT NULL,
    comments INTEGER NOT NULL,
    age_hours REAL NOT NULL,
    deadline TEXT,
    requester TEXT,
    requester_state TEXT NOT NULL,
    risk_flags TEXT NOT NULL,
    sanitized_summary TEXT NOT NULL,
    p_success REAL NOT NULL,
    exec_hours REAL NOT NULL,
    exec_cost_usd REAL NOT NULL,
    infra_cost_usd REAL NOT NULL,
    tx_fee_usd REAL NOT NULL,
    tax_usd REAL NOT NULL,
    expected_net_usd REAL NOT NULL,
    expected_hourly_usd REAL NOT NULL,
    roi_pct REAL NOT NULL,
    assigned_model TEXT NOT NULL,
    compliance_status TEXT NOT NULL,
    decision TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'DISCOVERED',
    draft_path TEXT,
    seen_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opportunity_id TEXT,
    platform_id TEXT NOT NULL,
    entry_type TEXT NOT NULL, -- earned_pending, earned_paid, cost_ai, cost_infra, cost_fee, cost_tax
    amount_usd REAL NOT NULL,
    currency TEXT NOT NULL DEFAULT 'USD',
    status TEXT NOT NULL DEFAULT 'RECORDED',
    note TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS learning_priors (
    key TEXT PRIMARY KEY,      -- e.g. 'platform:taskmarket', 'requester:0xabc'
    wins REAL NOT NULL DEFAULT 1.0,
    trials REAL NOT NULL DEFAULT 20.0,
    avg_payout_days REAL NOT NULL DEFAULT 14.0,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    found_count INTEGER NOT NULL,
    accepted_count INTEGER NOT NULL,
    blocked_count INTEGER NOT NULL,
    duration_ms INTEGER NOT NULL,
    error TEXT,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS outreach_drafts (
    id TEXT PRIMARY KEY,
    opportunity_id TEXT,
    platform_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    file_path TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'DRAFT_AWAITING_APPROVAL',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_services (
    id TEXT PRIMARY KEY,
    endpoint TEXT NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    price_usd REAL NOT NULL,
    settlement_rail TEXT NOT NULL,
    status TEXT NOT NULL,
    calls_total INTEGER NOT NULL DEFAULT 0,
    revenue_usd REAL NOT NULL DEFAULT 0.0,
    compliance_note TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""


def _connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def get_conn(db_path: Path = DB_PATH) -> Iterator[sqlite3.Connection]:
    conn = _connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path = DB_PATH) -> None:
    now = time.time()
    with get_conn(db_path) as conn:
        conn.executescript(SCHEMA)
        for p in PLATFORMS:
            conn.execute(
                """INSERT INTO platforms (
                    id, name, kind, url, status, payout_proof, turkey_ok, individual_ok,
                    kyc, tax_note, rail, min_payout_usd, competition, ai_allowed,
                    automation_score, startup_usd, first_payout_days, verdict, notes, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name, status=excluded.status, payout_proof=excluded.payout_proof,
                    turkey_ok=excluded.turkey_ok, tax_note=excluded.tax_note, rail=excluded.rail,
                    verdict=excluded.verdict, notes=excluded.notes, updated_at=excluded.updated_at
                """,
                (
                    p["id"], p["name"], p["kind"], p["url"], p["status"], p["payout_proof"],
                    int(p["turkey_ok"]), int(p["individual_ok"]), p["kyc"], p["tax_note"],
                    p["rail"], p["min_payout_usd"], p["competition"], int(p["ai_allowed"]),
                    p["automation_score"], p["startup_usd"], p["first_payout_days"],
                    p["verdict"], p["notes"], now,
                ),
            )
        # Seed initial empirical priors from Mare Liberum 2026-12-29 odds.json
        default_priors = [
            ("platform:taskmarket_ungated", 2.0, 100.0, 7.0),
            ("platform:taskmarket_tap", 8.7, 100.0, 7.0),
            ("platform:taskmarket_browser", 94.0, 117.0, 7.0),
            ("platform:superteam_earn", 1.5, 40.0, 21.0),
            ("platform:opire", 1.0, 12.0, 21.0),
            ("platform:make_fun", 0.5, 100.0, 14.0),
            ("platform:github_bounties", 1.0, 25.0, 30.0),
        ]
        for key, wins, trials, days in default_priors:
            conn.execute(
                """INSERT OR IGNORE INTO learning_priors (key, wins, trials, avg_payout_days, updated_at)
                   VALUES (?,?,?,?,?)""",
                (key, wins, trials, days, now),
            )
        # Seed the 4 live AI Agent Commerce services
        services = [
            (
                "funding_traps", "/x402/funding-traps", "Perp Funding Interval & Cross-Venue Spread Radar",
                "crypto and chain data", 0.01, "USDC on Base (x402)", "LIVE_SANDBOX_GATED",
                "Kamuya acik Binance/Bybit/Hyperliquid API; 1h/4h/8h tuzak tespiti; yatirim tavsiyesi degildir.",
            ),
            (
                "bounty_ev_check", "/x402/bounty-ev-check", "Agent Bounty EV, Escrow & Wash-Buyer Audit",
                "finding agents and paid services", 0.005, "USDC on Base (x402)", "LIVE_SANDBOX_GATED",
                "Canli Mare Liberum + Taskmarket + GitHub acik/kapali durum & competition denetimi.",
            ),
            (
                "tr_macro_rates", "/x402/tr-macro-rates", "TR Macro, FX, USDT/TRY & TCMB Benchmark Feed",
                "shares, rates, economy", 0.005, "USDC on Base (x402)", "LIVE_SANDBOX_GATED",
                "ECB + Binance/BtcTurk/Paribu canli spread + 2026 TCMB/vergi referans verisi.",
            ),
            (
                "tr_macro_delta", "/x402/tr-macro-delta", "TR Macro Delta (TCMB XML + Resmi Gazete + ECB)",
                "shares, rates, economy", 0.02, "USDC on Base (x402)", "LIVE_SANDBOX_GATED",
                "Kamuya acik TCMB today.xml, Resmi Gazete gunluk linkleri ve SHA-256 revizyon hash'i; yeniden dagitim sartini kontrol et.",
            ),
            (
                "x402_prepay_audit", "/x402/x402-prepay-audit", "x402 Endpoint Pre-Pay Health & Schema Verifier",
                "domains, security, safety checks", 0.008, "USDC on Base (x402)", "LIVE_SANDBOX_GATED",
                "Ajan odeme yapmadan once hedef URL HTTP 402/TLS/gecikme ve schema dogrulamasi.",
            ),
        ]
        for sid, ep, name, cat, price, rail, st, note in services:
            conn.execute(
                """INSERT INTO agent_services (
                    id, endpoint, name, category, price_usd, settlement_rail, status, compliance_note, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                    endpoint=excluded.endpoint, name=excluded.name, price_usd=excluded.price_usd,
                    compliance_note=excluded.compliance_note, updated_at=excluded.updated_at
                """,
                (sid, ep, name, cat, price, rail, st, note, now),
            )


def upsert_opportunity(row: dict[str, Any], db_path: Path = DB_PATH) -> None:
    now = time.time()
    with get_conn(db_path) as conn:
        conn.execute(
            """INSERT INTO opportunities (
                id, platform_id, external_id, title, url, category, mode, reward_usd, currency,
                escrow_verified, region_ok, ai_allowed, tap_gated, submissions, pitches, comments,
                age_hours, deadline, requester, requester_state, risk_flags, sanitized_summary,
                p_success, exec_hours, exec_cost_usd, infra_cost_usd, tx_fee_usd, tax_usd,
                expected_net_usd, expected_hourly_usd, roi_pct, assigned_model, compliance_status,
                decision, status, draft_path, seen_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                title=excluded.title, reward_usd=excluded.reward_usd,
                escrow_verified=excluded.escrow_verified, region_ok=excluded.region_ok,
                ai_allowed=excluded.ai_allowed, submissions=excluded.submissions,
                pitches=excluded.pitches, comments=excluded.comments, age_hours=excluded.age_hours,
                requester_state=excluded.requester_state, risk_flags=excluded.risk_flags,
                sanitized_summary=excluded.sanitized_summary, p_success=excluded.p_success,
                expected_net_usd=excluded.expected_net_usd, expected_hourly_usd=excluded.expected_hourly_usd,
                roi_pct=excluded.roi_pct, assigned_model=excluded.assigned_model,
                compliance_status=excluded.compliance_status, decision=excluded.decision,
                updated_at=excluded.updated_at
            """,
            (
                row["id"], row["platform_id"], row["external_id"], row["title"], row["url"],
                row["category"], row["mode"], row["reward_usd"], row["currency"],
                int(row["escrow_verified"]), int(row["region_ok"]), int(row["ai_allowed"]),
                int(row["tap_gated"]), row["submissions"], row["pitches"], row["comments"],
                row["age_hours"], row.get("deadline"), row.get("requester"), row["requester_state"],
                json.dumps(row["risk_flags"], ensure_ascii=False), row["sanitized_summary"],
                row["p_success"], row["exec_hours"], row["exec_cost_usd"], row["infra_cost_usd"],
                row["tx_fee_usd"], row["tax_usd"], row["expected_net_usd"], row["expected_hourly_usd"],
                row["roi_pct"], row["assigned_model"], row["compliance_status"], row["decision"],
                row.get("status", "DISCOVERED"), row.get("draft_path"), now, now,
            ),
        )


def record_learning_outcome(key: str, won: bool, payout_days: float = 14.0, db_path: Path = DB_PATH) -> dict:
    """Beta-Binomial posterior update for requester/platform success rate."""
    now = time.time()
    with get_conn(db_path) as conn:
        cur = conn.execute("SELECT wins, trials, avg_payout_days FROM learning_priors WHERE key=?", (key,)).fetchone()
        wins = float(cur["wins"]) if cur else 1.0
        trials = float(cur["trials"]) if cur else 10.0
        avg_days = float(cur["avg_payout_days"]) if cur else 14.0
        wins += 1.0 if won else 0.0
        trials += 1.0
        new_days = (avg_days * 0.8) + (payout_days * 0.2)
        conn.execute(
            """INSERT INTO learning_priors (key, wins, trials, avg_payout_days, updated_at)
               VALUES (?,?,?,?,?)
               ON CONFLICT(key) DO UPDATE SET wins=excluded.wins, trials=excluded.trials,
               avg_payout_days=excluded.avg_payout_days, updated_at=excluded.updated_at""",
            (key, wins, trials, new_days, now),
        )
        return {"key": key, "wins": wins, "trials": trials, "posterior_p": round(wins / trials, 4)}
