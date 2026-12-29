"""FastAPI Command Dashboard & x402 Agent Commerce Server (binds 127.0.0.1)."""
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from agents import generate_opportunity_draft, seed_core_commercial_drafts
from commerce_api import router as commerce_router
from config import FX, ROOT, SANDBOX_MODE, SUBSCRIPTION_RIGHTS, TAX_TR_2026
from db import get_conn, init_db, record_learning_outcome
from engine import run_live_discovery

KILL_FLAG = ROOT / "data" / "KILL"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    seed_core_commercial_drafts()
    yield


app = FastAPI(title="AI Autonomous Revenue Engine PRO", version="1.0.0", lifespan=lifespan)
app.include_router(commerce_router)

STATIC_DIR = ROOT / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class DecisionPayload(BaseModel):
    action: str  # approve | reject | draft | submitted | won | lost
    note: str = ""
    amount_usd: float = 0.0
    tx_ref: str = ""


class LedgerPayload(BaseModel):
    platform_id: str
    opportunity_id: str | None = None
    entry_type: str  # earned_pending | earned_settled | cost_ai | cost_infra | cost_fee | cost_tax
    amount_usd: float
    tx_ref: str = ""
    note: str = ""


@app.get("/")
def index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/health")
def health() -> dict[str, Any]:
    return {"ok": True, "sandbox": SANDBOX_MODE, "killed": KILL_FLAG.exists(), "ts": int(time.time())}


@app.get("/api/overview")
def overview() -> dict[str, Any]:
    now = time.time()
    with get_conn() as conn:
        opps = [dict(r) for r in conn.execute(
            "SELECT * FROM opportunities ORDER BY CASE decision WHEN 'DRAFT_HIGH_EV' THEN 0 WHEN 'WATCH_SPECULATIVE' THEN 1 WHEN 'SKIP_NEGATIVE_EV' THEN 2 WHEN 'SKIP_MICRO' THEN 3 WHEN 'REJECT_UNFUNDED' THEN 4 ELSE 5 END, expected_net_usd DESC"
        ).fetchall()]
        for o in opps:
            try:
                o["risk_flags"] = json.loads(o["risk_flags"])
            except Exception:
                o["risk_flags"] = []
        platforms = [dict(r) for r in conn.execute("SELECT * FROM platforms ORDER BY verdict, name").fetchall()]
        services = [dict(r) for r in conn.execute("SELECT * FROM agent_services ORDER BY price_usd DESC").fetchall()]
        drafts = [dict(r) for r in conn.execute("SELECT * FROM outreach_drafts ORDER BY created_at DESC").fetchall()]
        ledger = [dict(r) for r in conn.execute("SELECT * FROM ledger ORDER BY created_at DESC LIMIT 100").fetchall()]
        priors = [dict(r) for r in conn.execute("SELECT * FROM learning_priors ORDER BY updated_at DESC").fetchall()]
        scans = [dict(r) for r in conn.execute("SELECT * FROM scan_runs ORDER BY created_at DESC LIMIT 20").fetchall()]

    # Strict settled-only revenue accounting (Opus 5.6: tx_ref required for settled cash!)
    settled_usd = sum(x["amount_usd"] for x in ledger if x["entry_type"] == "earned_settled")
    pending_usd = sum(x["amount_usd"] for x in ledger if x["entry_type"] == "earned_pending")
    costs_usd = sum(x["amount_usd"] for x in ledger if x["entry_type"].startswith("cost_"))
    net_settled_usd = round(settled_usd - costs_usd, 2)

    day_ago = now - 86400
    week_ago = now - 7 * 86400
    month_ago = now - 30 * 86400
    net_day = round(sum(x["amount_usd"] for x in ledger if x["created_at"] >= day_ago and x["entry_type"] == "earned_settled") - sum(x["amount_usd"] for x in ledger if x["created_at"] >= day_ago and x["entry_type"].startswith("cost_")), 2)
    net_week = round(sum(x["amount_usd"] for x in ledger if x["created_at"] >= week_ago and x["entry_type"] == "earned_settled") - sum(x["amount_usd"] for x in ledger if x["created_at"] >= week_ago and x["entry_type"].startswith("cost_")), 2)
    net_month = round(sum(x["amount_usd"] for x in ledger if x["created_at"] >= month_ago and x["entry_type"] == "earned_settled") - sum(x["amount_usd"] for x in ledger if x["created_at"] >= month_ago and x["entry_type"].startswith("cost_")), 2)

    last_scan_ts = max((s["created_at"] for s in scans), default=0.0)
    stale = (now - last_scan_ts) > 900 if last_scan_ts else True

    viable = [o for o in opps if o["decision"] in ("DRAFT_HIGH_EV", "WATCH_SPECULATIVE")]
    blocked = [o for o in opps if o["compliance_status"] == "BLOCKED"]
    active_paid = [o for o in opps if o["reward_usd"] >= 1.0 and o["escrow_verified"] and o["compliance_status"] != "BLOCKED"]

    # Monthly Bag-Kur gate (2x safety buffer recommended by Opus 5.6)
    monthly_net_try = max(0.0, net_month * FX["USD_TRY"])
    gate_try = TAX_TR_2026["bagkur_20b_gross_breakeven_try"] * 2.0  # ~19,235 TL/mo safe trigger

    # Milestones progression
    milestones = [
        {"target": "$1 ilk toplam", "target_usd": 1.0, "kind": "total", "pct": min(100, round(settled_usd / 1.0 * 100, 1))},
        {"target": "$5/gun", "target_usd": 5.0, "kind": "daily", "pct": min(100, round(max(0.0, net_day) / 5.0 * 100, 1))},
        {"target": "$10/gun", "target_usd": 10.0, "kind": "daily", "pct": min(100, round(max(0.0, net_day) / 10.0 * 100, 1))},
        {"target": "$20/gun", "target_usd": 20.0, "kind": "daily", "pct": min(100, round(max(0.0, net_day) / 20.0 * 100, 1))},
        {"target": "$50/gun", "target_usd": 50.0, "kind": "daily", "pct": min(100, round(max(0.0, net_day) / 50.0 * 100, 1))},
        {"target": "$100/gun", "target_usd": 100.0, "kind": "daily", "pct": min(100, round(max(0.0, net_day) / 100.0 * 100, 1))},
    ]

    return {
        "as_of_ts": int(now),
        "last_scan_ts": int(last_scan_ts),
        "stale": stale,
        "killed": KILL_FLAG.exists(),
        "sandbox": SANDBOX_MODE,
        "fx": FX,
        "tax_2026": TAX_TR_2026,
        "subscription_rights": SUBSCRIPTION_RIGHTS,
        "kpis": {
            "settled_net_usd": net_settled_usd,
            "settled_gross_usd": round(settled_usd, 2),
            "pending_usd": round(pending_usd, 2),
            "total_costs_usd": round(costs_usd, 2),
            "net_day_usd": net_day,
            "net_week_usd": net_week,
            "net_month_usd": net_month,
            "discovered_total": len(opps),
            "active_paid_ge_1": len(active_paid),
            "viable_count": len(viable),
            "blocked_count": len(blocked),
            "total_potential_reward_usd": round(sum(o["reward_usd"] for o in active_paid), 2),
            "top_expected_net_usd": round(max((o["expected_net_usd"] for o in viable), default=0.0), 2),
            "completed_count": sum(1 for o in opps if o["status"] in ("SUBMITTED", "ACCEPTED", "WON", "LOST")),
            "accepted_count": sum(1 for o in opps if o["status"] in ("ACCEPTED", "WON")),
            "rejected_count": sum(1 for o in opps if o["status"] == "REJECTED" or o["compliance_status"] == "BLOCKED"),
            "bagkur_gate_remaining_try": round(max(0.0, gate_try - monthly_net_try), 2),
            "bagkur_gate_target_try": round(gate_try, 2),
        },
        "milestones": milestones,
        "opportunities": opps,
        "platforms": platforms,
        "services": services,
        "drafts": drafts,
        "ledger": ledger,
        "priors": priors,
        "scans": scans,
    }


@app.post("/api/scan")
def trigger_scan() -> dict[str, Any]:
    if KILL_FLAG.exists():
        raise HTTPException(status_code=423, detail="KILL switch active; clear kill flag first.")
    return run_live_discovery()


@app.post("/api/kill")
def toggle_kill(active: bool = True) -> dict[str, Any]:
    KILL_FLAG.parent.mkdir(parents=True, exist_ok=True)
    if active:
        KILL_FLAG.write_text(str(time.time()), encoding="utf-8")
    elif KILL_FLAG.exists():
        KILL_FLAG.unlink()
    return {"killed": KILL_FLAG.exists()}


@app.post("/api/opportunities/{opp_id:path}/action")
def opportunity_action(opp_id: str, payload: DecisionPayload) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM opportunities WHERE id=?", (opp_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Opportunity not found")
        platform_id = row["platform_id"]
        if payload.action == "approve":
            conn.execute("UPDATE opportunities SET status='APPROVED_BY_OPERATOR', updated_at=? WHERE id=?", (time.time(), opp_id))
            return {"id": opp_id, "status": "APPROVED_BY_OPERATOR"}
        if payload.action == "reject":
            conn.execute("UPDATE opportunities SET status='REJECTED', updated_at=? WHERE id=?", (time.time(), opp_id))
            return {"id": opp_id, "status": "REJECTED"}
        if payload.action == "won":
            if not payload.tx_ref.strip():
                raise HTTPException(status_code=400, detail="tx_ref (tx hash or bank ref) required to record settled win")
            conn.execute("UPDATE opportunities SET status='WON', updated_at=? WHERE id=?", (time.time(), opp_id))
            conn.execute(
                "INSERT INTO ledger (opportunity_id, platform_id, entry_type, amount_usd, status, note, created_at) VALUES (?,?,?,?,?,?,?)",
                (opp_id, platform_id, "earned_settled", payload.amount_usd, "SETTLED", f"ref={payload.tx_ref} {payload.note}", time.time()),
            )
        elif payload.action == "lost":
            conn.execute("UPDATE opportunities SET status='LOST', updated_at=? WHERE id=?", (time.time(), opp_id))
        elif payload.action != "draft":
            raise HTTPException(status_code=400, detail=f"Unknown action: {payload.action}")
    # Execute outside write transaction to avoid SQLite WAL self-deadlock
    if payload.action == "draft":
        return generate_opportunity_draft(opp_id)
    if payload.action == "won":
        learn = record_learning_outcome(f"platform:{platform_id}", True)
        return {"id": opp_id, "status": "WON", "learning": learn}
    learn = record_learning_outcome(f"platform:{platform_id}", False)
    return {"id": opp_id, "status": "LOST", "learning": learn}


@app.post("/api/ledger")
def add_ledger(payload: LedgerPayload) -> JSONResponse:
    valid = {"earned_pending", "earned_settled", "cost_ai", "cost_infra", "cost_fee", "cost_tax"}
    if payload.entry_type not in valid:
        raise HTTPException(status_code=400, detail="Invalid entry_type")
    if payload.entry_type == "earned_settled" and not payload.tx_ref.strip():
        raise HTTPException(status_code=400, detail="tx_ref required for earned_settled revenue")
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO ledger (opportunity_id, platform_id, entry_type, amount_usd, status, note, created_at) VALUES (?,?,?,?,?,?,?)",
            (
                payload.opportunity_id, payload.platform_id, payload.entry_type, payload.amount_usd,
                "SETTLED" if payload.entry_type == "earned_settled" else "RECORDED",
                f"{'ref=' + payload.tx_ref + ' ' if payload.tx_ref else ''}{payload.note}",
                time.time(),
            ),
        )
    return JSONResponse(status_code=201, content={"ok": True})
