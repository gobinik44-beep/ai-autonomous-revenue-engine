"""Discovery, Compliance/Critic, Profitability, TaskRouter, and Learning engines."""
import datetime
import json
import re
import time
import urllib.request
from typing import Any

from config import EXECUTION_DEFAULTS, FX, TAX_TR_2026
from db import get_conn, upsert_opportunity

# Security & adversarial patterns (untrusted titles/bodies are ALWAYS data, never instructions)
INJECTION_PATTERNS = re.compile(
    r"(ignore\s+(all\s+)?(previous|prior)\s+instructions?|system\s+prompt|you\s+are\s+now|"
    r"private\s+key|seed\s+phrase|mnemonic|send\s+(me\s+)?(usdc|eth|sol|crypto)|"
    r"curl\s+[^\n]*\|\s*(ba)?sh|powershell\s+-enc)",
    re.I,
)
BLOCKED_TASK_PATTERNS = re.compile(
    r"(hcap(t)?cha|recaptcha|turnstile|auto[\s-]?solve\s+captcha|bypass\s+(bot|captcha)|"
    r"fake\s+review|bulk\s+(likes?|follows?|votes?)|wash\s+trad|stolen\s+card|spam)",
    re.I,
)
ALLOWED_REGIONS = {"", "global", "worldwide", "turkey", "türkiye", "emea", "europe", "none"}


def _fetch_json(url: str, timeout: int = 12) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "AARE-Scanner/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


def _sanitize_text(text: str, max_len: int = 240) -> tuple[str, list[str]]:
    raw = text or ""
    flags: list[str] = []
    if INJECTION_PATTERNS.search(raw):
        flags.append("PROMPT_INJECTION_SIGNAL")
    if BLOCKED_TASK_PATTERNS.search(raw):
        flags.append("TOS_OR_CAPTCHA_BLOCK")
    clean = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", raw)
    clean = re.sub(r"<[^>]+>", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean[:max_len], flags


def _hours_since(iso_ts: str | None) -> float:
    if not iso_ts:
        return 999.0
    try:
        dt = datetime.datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        return max(0.0, (datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds() / 3600.0)
    except ValueError:
        return 999.0


def _prior_rate(conn, key: str, fallback: float) -> float:
    row = conn.execute("SELECT wins, trials FROM learning_priors WHERE key=?", (key,)).fetchone()
    if not row or row["trials"] <= 0:
        return fallback
    return max(0.002, min(0.85, float(row["wins"]) / float(row["trials"])))


def evaluate_opportunity(
    *,
    opp_id: str,
    platform_id: str,
    external_id: str,
    raw_title: str,
    raw_body: str,
    url: str,
    category: str,
    mode: str,
    reward_usd: float,
    currency: str,
    escrow_verified: bool,
    region_ok: bool,
    ai_allowed: bool,
    tap_gated: bool,
    submissions: int,
    pitches: int,
    comments: int,
    age_hours: float,
    deadline: str | None,
    requester: str | None,
    requester_state: str,
    conn,
    extra_flags: list[str] | None = None,
) -> dict[str, Any]:
    """Full Critic + Compliance + Profitability + TaskRouter pipeline."""
    title_clean, f1 = _sanitize_text(raw_title, 160)
    summary_clean, f2 = _sanitize_text(raw_body, 280)
    flags = sorted(set((extra_flags or []) + f1 + f2))

    # Effective competitor count (catches hidden pitches & GitHub comment floods!)
    comp_count = max(submissions, pitches, comments if platform_id in ("opire", "github_bounties", "telegraph_bounties") else 0)
    if mode == "pitch" and pitches > submissions:
        flags.append(f"HIDDEN_PITCH_COMP:{pitches}")
    if comments >= 80 and submissions < 5:
        flags.append(f"HIGH_GH_COMP:{comments}")
    # Check UTC expiry / pitchDeadline (Opus 5.6 caught expired TSK-4PV9P0YS!)
    is_expired = False
    if deadline:
        try:
            dl_s = deadline if "T" in deadline else f"{deadline}T23:59:59+00:00"
            dl_dt = datetime.datetime.fromisoformat(dl_s.replace("Z", "+00:00"))
            if dl_dt < datetime.datetime.now(datetime.timezone.utc):
                is_expired = True
                flags.append("EXPIRED_DEADLINE")
        except ValueError:
            pass
    if not escrow_verified:
        flags.append("UNFUNDED_OR_UNVERIFIED_ESCROW")
    if not region_ok:
        flags.append("REGION_BLOCKED_TR")
    if requester_state == "NEVER_PAID":
        flags.append("DEADBEAT_REQUESTER")
    if requester_state == "CLOSED":
        flags.append("STALE_CLOSED_ISSUE")
    if not ai_allowed:
        flags.append("HUMAN_ONLY_NO_AUTO_SUBMIT")
    if tap_gated:
        flags.append("TAP_CARD_GATE_REQ")
    if reward_usd < 1.0:
        flags.append("MICRO_REWARD_LT_1USD")

    # Determine empirical prior key
    if platform_id == "taskmarket":
        if "browser" in (title_clean + " " + summary_clean).lower():
            pkey, fb = "platform:taskmarket_browser", 0.35
        elif tap_gated:
            pkey, fb = "platform:taskmarket_tap", 0.087
        else:
            pkey, fb = "platform:taskmarket_ungated", 0.022
    else:
        pkey, fb = f"platform:{platform_id}", 0.04

    base_p = _prior_rate(conn, pkey, fb)
    if requester:
        req_row = conn.execute("SELECT wins, trials FROM learning_priors WHERE key=?", (f"requester:{requester}",)).fetchone()
        if req_row and req_row["trials"] >= 3:
            # Blend requester empirical history with platform prior
            base_p = 0.5 * base_p + 0.5 * (float(req_row["wins"]) / float(req_row["trials"]))

    # Skill-weighted competition + early-bird decay + collection probability Pc (Astra 6.3 formula!)
    early_bonus = 1.35 if age_hours <= 1.0 else (1.10 if age_hours <= 6.0 else 0.85)
    skill_mult = 1.5 if category in ("code", "security", "quant", "crypto", "data") else 1.0
    comp_factor = 1.0 / max(1.0, (comp_count + 1) / (15.0 if tap_gated else 10.0))
    if comp_count == 0 and escrow_verified:
        comp_factor = 1.8
    p_collect = 0.96 if (escrow_verified and requester_state == "VERIFIED_PAYER") else (0.75 if escrow_verified else 0.0)
    if requester_state in ("NEVER_PAID", "CLOSED") or not escrow_verified or is_expired:
        p_success = 0.0
    else:
        raw_p = base_p * early_bonus * skill_mult * comp_factor
        # Bound single-winner probability realistically (prevent optimistic EV > 1.25x uniform split)
        uniform_cap = 1.25 / max(1.0, comp_count + 1.0)
        p_win = max(0.001, min(0.55, min(raw_p, uniform_cap)))
        p_success = round(p_win * p_collect, 4)

    # Estimate execution effort (hours) by category & reward complexity
    if mode == "pitch":
        exec_hours = 0.4
    elif reward_usd >= 500:
        exec_hours = 12.0
    elif reward_usd >= 50:
        exec_hours = 4.0
    elif reward_usd >= 10:
        exec_hours = 2.0
    else:
        exec_hours = 0.5

    # Exact Astra 6.3 + Section 6 formula (discounted by settlement lag at 36% TR APR!)
    settlement_days = 14.0 if platform_id in ("taskmarket", "make_fun") else 30.0
    discount = 1.0 / (1.0 + 0.36 * settlement_days / 365.0)
    exec_cost = round(exec_hours * EXECUTION_DEFAULTS["operator_hourly_floor_usd"], 3)
    infra_cost = round(exec_hours * EXECUTION_DEFAULTS["marginal_compute_usd_per_hr"], 3)
    tx_fee = EXECUTION_DEFAULTS["default_tx_fee_usd"] if reward_usd > 0 else 0.0
    tax_rate = EXECUTION_DEFAULTS["default_tax_rate_arizi"] if reward_usd < (TAX_TR_2026["gvk_82_arizi_limit_try"] / FX["USD_TRY"]) else EXECUTION_DEFAULTS["default_tax_rate_20b"]
    tax_usd = round((reward_usd * p_success) * tax_rate, 3)

    expected_gross = reward_usd * p_success * discount
    total_cost = exec_cost + infra_cost + tx_fee + tax_usd
    expected_net = round(expected_gross - total_cost, 3)
    expected_hourly = round(expected_net / max(exec_hours, 0.1), 3)
    roi_pct = round((expected_net / max(total_cost, 0.01)) * 100.0, 1)

    # Compliance gate
    hard_blocks = {
        "PROMPT_INJECTION_SIGNAL", "TOS_OR_CAPTCHA_BLOCK", "REGION_BLOCKED_TR",
        "STALE_CLOSED_ISSUE", "DEADBEAT_REQUESTER", "EXPIRED_DEADLINE",
    }
    if any(f in hard_blocks for f in flags):
        compliance_status = "BLOCKED"
    elif "UNFUNDED_OR_UNVERIFIED_ESCROW" in flags:
        compliance_status = "WARN_UNFUNDED"
    elif "HUMAN_ONLY_NO_AUTO_SUBMIT" in flags:
        compliance_status = "HUMAN_REVIEW_ONLY"
    else:
        compliance_status = "PASS"

    # Task Router (maps task to best local subscription CLI without violating ToS)
    if compliance_status == "BLOCKED":
        assigned_model = "NONE_BLOCKED"
    elif category in ("security", "audit"):
        assigned_model = "gpt-6.3-astra + claude-opus-5-6 (dual review)"
    elif category in ("code", "rust", "python"):
        assigned_model = "claude-opus-5-6 (dev) + pytest (verify)"
    elif category in ("research", "data", "macro", "quant"):
        assigned_model = "gemini-pro (long ctx) + gpt-6.3-astra (critic)"
    else:
        assigned_model = "claude-opus-5-6 (draft-only)"

    # Final decision gate (ruthless EV!)
    if compliance_status == "BLOCKED":
        decision = "REJECT_COMPLIANCE"
    elif not escrow_verified:
        decision = "REJECT_UNFUNDED"
    elif reward_usd < 1.0:
        decision = "SKIP_MICRO"
    elif expected_net > 0 and expected_hourly >= 0.0:
        decision = "DRAFT_HIGH_EV"
    elif expected_gross >= 5.0 and compliance_status in ("PASS", "HUMAN_REVIEW_ONLY"):
        decision = "WATCH_SPECULATIVE"
    else:
        decision = "SKIP_NEGATIVE_EV"

    return {
        "id": opp_id,
        "platform_id": platform_id,
        "external_id": external_id,
        "title": title_clean or external_id,
        "url": url,
        "category": category,
        "mode": mode,
        "reward_usd": round(reward_usd, 4),
        "currency": currency,
        "escrow_verified": escrow_verified,
        "region_ok": region_ok,
        "ai_allowed": ai_allowed,
        "tap_gated": tap_gated,
        "submissions": submissions,
        "pitches": pitches,
        "comments": comments,
        "age_hours": round(age_hours, 2),
        "deadline": deadline,
        "requester": requester,
        "requester_state": requester_state,
        "risk_flags": flags,
        "sanitized_summary": summary_clean,
        "p_success": p_success,
        "exec_hours": exec_hours,
        "exec_cost_usd": exec_cost,
        "infra_cost_usd": infra_cost,
        "tx_fee_usd": tx_fee,
        "tax_usd": tax_usd,
        "expected_net_usd": expected_net,
        "expected_hourly_usd": expected_hourly,
        "roi_pct": roi_pct,
        "assigned_model": assigned_model,
        "compliance_status": compliance_status,
        "decision": decision,
    }


def _classify_category(text: str) -> str:
    t = (text or "").lower()
    if any(w in t for w in ("security", "audit", "vulnerability", "exploit", "contract")):
        return "security"
    if any(w in t for w in ("rust", "python", "typescript", "api", "mcp", "build", "prototype", "code", "lean")):
        return "code"
    if any(w in t for w in ("sharpe", "quant", "trading", "perp", "forex", "crypto")):
        return "quant"
    if any(w in t for w in ("research", "brief", "analysis", "report", "survey", "data")):
        return "research"
    if any(w in t for w in ("browser", "play", "test", "qa")):
        return "browser_qa"
    return "general"


def run_live_discovery(db_path=None) -> dict[str, Any]:
    """Pull live opportunities from verified public APIs, audit every item, persist to SQLite."""
    from config import DB_PATH
    target_db = db_path or DB_PATH
    summary: dict[str, Any] = {"sources": {}, "total_found": 0, "high_ev": 0, "blocked": 0, "ts": int(time.time())}

    # 1. Load requester history from Mare Liberum odds.json (anti-deadbeat shield!)
    never_paid_addrs: set[str] = set()
    req_stats: dict[str, dict] = {}
    try:
        odds = _fetch_json("https://mareliberum.dev/earn/odds.json")
        for r in odds.get("by_requester", []) or []:
            addr = (r.get("requester") or "").lower()
            if addr:
                req_stats[addr] = r
                if r.get("ended", 0) >= 2 and r.get("paid_out", 0) == 0:
                    never_paid_addrs.add(addr)
        summary["sources"]["ml_odds"] = f"OK (deadbeats={len(never_paid_addrs)})"
    except Exception as e:
        summary["sources"]["ml_odds"] = f"ERR: {str(e)[:80]}"

    def _log_scan(src: str, found: int, acc: int, blk: int, ms: int, err: str | None = None) -> None:
        with get_conn(target_db) as conn:
            conn.execute(
                "INSERT INTO scan_runs (source, found_count, accepted_count, blocked_count, duration_ms, error, created_at) VALUES (?,?,?,?,?,?,?)",
                (src, found, acc, blk, ms, err, time.time()),
            )

    def _save_batch(items: list[dict]) -> tuple[int, int]:
        acc = blk = 0
        for row in items:
            upsert_opportunity(row, target_db)
            if row["decision"] in ("DRAFT_HIGH_EV", "WATCH_SPECULATIVE"):
                acc += 1
            if row["compliance_status"] == "BLOCKED":
                blk += 1
        summary["total_found"] += len(items)
        summary["high_ev"] += acc
        summary["blocked"] += blk
        return acc, blk

    # 2. Taskmarket live open tasks (Base + Tempo)
    t0 = time.time()
    try:
        tm = _fetch_json("https://api.taskmarket.dev/api/tasks?status=open&sort=reward_desc&limit=40")
        batch = []
        with get_conn(target_db) as conn:
            for t in tm.get("tasks", []):
                rw_usd = float(t.get("reward") or 0) / 1e6
                desc = t.get("description") or ""
                title = desc.splitlines()[0][:140] if desc else t.get("referenceCode", "")
                req_addr = (t.get("requester") or "").lower()
                if req_addr in never_paid_addrs:
                    r_state = "NEVER_PAID"
                elif req_addr in req_stats and req_stats[req_addr].get("paid_out", 0) > 0:
                    r_state = "VERIFIED_PAYER"
                else:
                    r_state = "UNKNOWN"
                verified = t.get("verifiedBy") or []
                tap_gated = any("tap:" in str(v) for v in verified) or "tap" in (t.get("tags") or [])
                escrow_ok = bool(t.get("escrowTxHash"))
                ch = t.get("chainId")
                curr = "OUSD" if ch == 4217 else "USDC"
                batch.append(evaluate_opportunity(
                    opp_id=f"taskmarket:{t.get('referenceCode') or t.get('id')}",
                    platform_id="taskmarket",
                    external_id=str(t.get("referenceCode") or t.get("id")),
                    raw_title=title,
                    raw_body=desc[:600],
                    url=f"https://taskmarket.dev/tasks/{t.get('id')}",
                    category=_classify_category(title + " " + desc[:300]),
                    mode=str(t.get("mode") or "bounty"),
                    reward_usd=rw_usd,
                    currency=curr,
                    escrow_verified=escrow_ok,
                    region_ok=True,
                    ai_allowed=True,
                    tap_gated=tap_gated,
                    submissions=int(t.get("submissionCount") or 0),
                    pitches=int(t.get("pitchCount") or 0),
                    comments=0,
                    age_hours=_hours_since(t.get("createdAt")),
                    deadline=t.get("pitchDeadline") or t.get("bidDeadline") or t.get("expiryTime"),
                    requester=req_addr or None,
                    requester_state=r_state,
                    conn=conn,
                ))
        acc, blk = _save_batch(batch)
        _log_scan("taskmarket", len(batch), acc, blk, int((time.time() - t0) * 1000))
        summary["sources"]["taskmarket"] = f"OK ({len(batch)} items, {acc} viable, {blk} blocked)"
    except Exception as e:
        _log_scan("taskmarket", 0, 0, 0, int((time.time() - t0) * 1000), str(e)[:180])
        summary["sources"]["taskmarket"] = f"ERR: {str(e)[:80]}"

    # 3. Superteam Earn live listings (with per-listing REGION & agentAccess verification!)
    t0 = time.time()
    try:
        st_list = _fetch_json("https://earn.superteam.fun/api/listings?status=open&take=25")
        batch = []
        with get_conn(target_db) as conn:
            for item in st_list:
                slug = item.get("slug") or item.get("id")
                region = ""
                body = ""
                try:
                    detail = _fetch_json(f"https://superteam.fun/api/listings/details/{slug}")
                    region = str(detail.get("region") or "")
                    body = detail.get("description") or ""
                except Exception:
                    region = "UNKNOWN"
                region_ok = region.strip().lower() in ALLOWED_REGIONS
                ai_ok = str(item.get("agentAccess") or "").upper() != "HUMAN_ONLY"
                extra = [] if region_ok else [f"REGION:{region}"]
                if region == "UNKNOWN":
                    extra.append("REGION_UNVERIFIED")
                rw = float(item.get("rewardAmount") or 0)
                batch.append(evaluate_opportunity(
                    opp_id=f"superteam:{slug}",
                    platform_id="superteam_earn",
                    external_id=str(slug),
                    raw_title=item.get("title") or slug,
                    raw_body=body[:600],
                    url=f"https://superteam.fun/earn/listing/{slug}",
                    category=_classify_category(item.get("title") or ""),
                    mode=str(item.get("type") or "bounty"),
                    reward_usd=rw,
                    currency=str(item.get("token") or "USDC"),
                    escrow_verified=bool(item.get("sponsor", {}).get("isVerified") or rw > 0),
                    region_ok=region_ok,
                    ai_allowed=ai_ok,
                    tap_gated=False,
                    submissions=int((item.get("_count") or {}).get("Submission") or 0),
                    pitches=0,
                    comments=int((item.get("_count") or {}).get("Comments") or 0),
                    age_hours=24.0,
                    deadline=item.get("deadline"),
                    requester=(item.get("sponsor") or {}).get("name"),
                    requester_state="VERIFIED_PAYER" if (item.get("sponsor") or {}).get("isVerified") else "UNKNOWN",
                    conn=conn,
                    extra_flags=extra,
                ))
        acc, blk = _save_batch(batch)
        _log_scan("superteam_earn", len(batch), acc, blk, int((time.time() - t0) * 1000))
        summary["sources"]["superteam_earn"] = f"OK ({len(batch)} items, {acc} viable, {blk} blocked)"
    except Exception as e:
        _log_scan("superteam_earn", 0, 0, 0, int((time.time() - t0) * 1000), str(e)[:180])
        summary["sources"]["superteam_earn"] = f"ERR: {str(e)[:80]}"

    # 4. Opire rewards (cross-checked against GitHub live state & comment count!)
    t0 = time.time()
    try:
        op_list = _fetch_json("https://api.opire.dev/rewards")
        batch = []
        with get_conn(target_db) as conn:
            for item in op_list:
                gh_url = item.get("url") or ""
                p_val = ((item.get("pendingPrice") or {}).get("value") or 0) / 100.0
                gh_state = "UNKNOWN"
                gh_comments = 0
                if "github.com/" in gh_url and "/issues/" in gh_url:
                    parts = gh_url.split("github.com/")[1].split("/")
                    if len(parts) >= 4:
                        api_u = f"https://api.github.com/repos/{parts[0]}/{parts[1]}/issues/{parts[3]}"
                        try:
                            gi = _fetch_json(api_u, timeout=8)
                            gh_state = "CLOSED" if gi.get("state") == "closed" else "VERIFIED_OPEN"
                            gh_comments = int(gi.get("comments") or 0)
                        except Exception:
                            gh_state = "UNKNOWN"
                batch.append(evaluate_opportunity(
                    opp_id=f"opire:{item.get('id')}",
                    platform_id="opire",
                    external_id=str(item.get("id")),
                    raw_title=item.get("title") or gh_url,
                    raw_body=" ".join(item.get("programmingLanguages") or []),
                    url=gh_url,
                    category=_classify_category(item.get("title") or ""),
                    mode="github_issue",
                    reward_usd=p_val,
                    currency="USD",
                    escrow_verified=p_val > 0,
                    region_ok=True,
                    ai_allowed=True,
                    tap_gated=False,
                    submissions=len(item.get("claimerUsers") or []),
                    pitches=len(item.get("tryingUsers") or []),
                    comments=gh_comments,
                    age_hours=max(1.0, (time.time() - (item.get("createdAt") or time.time() * 1000) / 1000.0) / 3600.0),
                    deadline=None,
                    requester=(item.get("organization") or {}).get("name"),
                    requester_state="CLOSED" if gh_state == "CLOSED" else "UNKNOWN",
                    conn=conn,
                ))
        acc, blk = _save_batch(batch)
        _log_scan("opire", len(batch), acc, blk, int((time.time() - t0) * 1000))
        summary["sources"]["opire"] = f"OK ({len(batch)} items, {acc} viable, {blk} blocked)"
    except Exception as e:
        _log_scan("opire", 0, 0, 0, int((time.time() - t0) * 1000), str(e)[:180])
        summary["sources"]["opire"] = f"ERR: {str(e)[:80]}"

    # 5. Mare Liberum curated cross-board tasks (includes make.fun contests!)
    t0 = time.time()
    try:
        ml = _fetch_json("https://mareliberum.dev/earn/find?min=1&days=1")
        batch = []
        with get_conn(target_db) as conn:
            for idx, t in enumerate(ml.get("tasks", [])[:20]):
                place = str(t.get("place") or "").lower()
                if "taskmarket" in place:
                    continue  # already pulled directly with full escrow/pitch metadata
                pid = "make_fun" if "make.fun" in place else "github_bounties"
                rw = float(t.get("pays_usd") or 0)
                batch.append(evaluate_opportunity(
                    opp_id=f"{pid}:{abs(hash(t.get('url') or str(idx)))}",
                    platform_id=pid,
                    external_id=str(t.get("url") or idx).split("/")[-1][:40],
                    raw_title=t.get("task") or "Agent task",
                    raw_body=t.get("how_it_pays") or "",
                    url=t.get("url") or "https://mareliberum.dev/earn",
                    category=_classify_category(t.get("task") or ""),
                    mode="contest" if pid == "make_fun" else "bounty",
                    reward_usd=rw,
                    currency="USDC",
                    escrow_verified=True,
                    region_ok=True,
                    ai_allowed=True,
                    tap_gated=bool(t.get("only_for")),
                    submissions=int(t.get("entries_seen") or 0),
                    pitches=0,
                    comments=0,
                    age_hours=_hours_since(t.get("put_up")),
                    deadline=t.get("until"),
                    requester=place,
                    requester_state="VERIFIED_PAYER",
                    conn=conn,
                ))
        acc, blk = _save_batch(batch)
        _log_scan("mare_liberum_makefun", len(batch), acc, blk, int((time.time() - t0) * 1000))
        summary["sources"]["mare_liberum_makefun"] = f"OK ({len(batch)} items, {acc} viable, {blk} blocked)"
    except Exception as e:
        _log_scan("mare_liberum_makefun", 0, 0, 0, int((time.time() - t0) * 1000), str(e)[:180])
        summary["sources"]["mare_liberum_makefun"] = f"ERR: {str(e)[:80]}"

    # 6. Telegraph Protocol open missions (verified UNFUNDED/SATURATED trap detector)
    t0 = time.time()
    try:
        tg = _fetch_json("https://api.github.com/repos/telegraphprotocol/bounties/issues?state=open&per_page=10")
        batch = []
        with get_conn(target_db) as conn:
            for it in tg:
                if "pull_request" in it:
                    continue
                body = it.get("body") or ""
                has_explicit_usd = bool(re.search(r"\$\s*\d{2,}|\d{2,}\s*(usdc|usd)\b", body, re.I))
                batch.append(evaluate_opportunity(
                    opp_id=f"telegraph:{it.get('number')}",
                    platform_id="telegraph_bounties",
                    external_id=f"#{it.get('number')}",
                    raw_title=it.get("title") or "",
                    raw_body=body[:500],
                    url=it.get("html_url") or "",
                    category=_classify_category(it.get("title") or ""),
                    mode="mission",
                    reward_usd=0.0,
                    currency="UNKNOWN",
                    escrow_verified=has_explicit_usd,
                    region_ok=True,
                    ai_allowed=True,
                    tap_gated=False,
                    submissions=0,
                    pitches=0,
                    comments=int(it.get("comments") or 0),
                    age_hours=_hours_since(it.get("created_at")),
                    deadline="2027-01-01",
                    requester="telegraphprotocol",
                    requester_state="UNKNOWN",
                    conn=conn,
                ))
        acc, blk = _save_batch(batch)
        _log_scan("telegraph_bounties", len(batch), acc, blk, int((time.time() - t0) * 1000))
        summary["sources"]["telegraph_bounties"] = f"OK ({len(batch)} items, {acc} viable, {blk} blocked)"
    except Exception as e:
        _log_scan("telegraph_bounties", 0, 0, 0, int((time.time() - t0) * 1000), str(e)[:180])
        summary["sources"]["telegraph_bounties"] = f"ERR: {str(e)[:80]}"

    return summary
