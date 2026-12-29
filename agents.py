"""Draft-only Research, Outreach, Negotiation, and Submission Packet Engine (Zero auto-send!)."""
import re
import time
from pathlib import Path
from typing import Any

from config import DRAFTS_DIR
from db import get_conn


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "item").lower()).strip("-")[:48] or "item"


def save_draft(
    *,
    draft_id: str,
    opportunity_id: str | None,
    platform_id: str,
    channel: str,
    recipient: str,
    subject: str,
    body: str,
) -> dict[str, Any]:
    """Persist draft both to disk and SQLite awaiting explicit Operator approval."""
    DRAFTS_DIR.mkdir(parents=True, exist_ok=True)
    fp = DRAFTS_DIR / f"{_slug(draft_id)}.md"
    content = (
        f"---\nstatus: DRAFT_AWAITING_APPROVAL\nchannel: {channel}\n"
        f"platform: {platform_id}\nrecipient: {recipient}\n"
        f"opportunity_id: {opportunity_id or 'N/A'}\n"
        f"created_utc: {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}\n---\n\n"
        f"# {subject}\n\n{body}\n"
    )
    fp.write_text(content, encoding="utf-8")
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO outreach_drafts (
                id, opportunity_id, platform_id, channel, recipient, subject, body, file_path, status, created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET subject=excluded.subject, body=excluded.body,
                file_path=excluded.file_path, status='DRAFT_AWAITING_APPROVAL'""",
            (draft_id, opportunity_id, platform_id, channel, recipient, subject, body, str(fp), "DRAFT_AWAITING_APPROVAL", time.time()),
        )
        if opportunity_id:
            conn.execute("UPDATE opportunities SET draft_path=?, status='DRAFT_READY', updated_at=? WHERE id=?", (str(fp), time.time(), opportunity_id))
    return {"id": draft_id, "file_path": str(fp), "status": "DRAFT_AWAITING_APPROVAL"}


def generate_opportunity_draft(opportunity_id: str) -> dict[str, Any]:
    """Build a strict, honest, compliance-checked pitch/submission draft for an opportunity."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM opportunities WHERE id=?", (opportunity_id,)).fetchone()
    if not row:
        raise ValueError(f"Opportunity not found: {opportunity_id}")
    if row["compliance_status"] == "BLOCKED":
        raise ValueError(f"Cannot draft for BLOCKED opportunity: {row['risk_flags']}")

    pitch_body = f"""## Opportunity Snapshot (Verified Data Only)
- **Platform:** {row['platform_id']} ({row['url']})
- **Mode / Reward:** {row['mode']} | {row['reward_usd']} {row['currency']}
- **Competition:** subs={row['submissions']} / pitches={row['pitches']} / comments={row['comments']}
- **Estimated EV:** gross=${row['reward_usd'] * row['p_success']:.2f} | net=${row['expected_net_usd']:.2f} | P(win)={row['p_success']*100:.2f}%
- **Recommended Execution Team:** {row['assigned_model']}
- **Compliance Flags:** {row['risk_flags']}

## Draft Submission / Pitch (EDIT & APPROVE BEFORE SENDING)

Hi team,

I am applying to **{row['title']}** with a concrete, reproducible engineering workflow rather than generic output:

1. **Scope Understanding:** {row['sanitized_summary'][:240]}
2. **Delivery Plan:**
   - Architecture & edge-case checklist before coding
   - Minimal, tested implementation (Python / Rust / TypeScript as required)
   - Automated verification report (unit tests, boundary cases, clean diff, zero secrets)
   - Clear rollback & maintenance notes
3. **Human + AI Verification:** All deliverables are executed locally, tested end-to-end, and manually reviewed before handoff.
4. **Commercial / Handoff Terms:** Ready to start immediately upon confirmation of escrow/scope terms ({row['reward_usd']} {row['currency']}). Happy to confirm milestones first.

Best regards,
[YOUR_HANDLE / VERIFIED_CONTACT]

> ⚠️ **OPERATOR APPROVAL REQUIRED:** Do NOT auto-send. Verify task is still open, escrow is live, and insert your real contact/wallet handle before submitting.
"""
    return save_draft(
        draft_id=f"opp-{opportunity_id}",
        opportunity_id=opportunity_id,
        platform_id=row["platform_id"],
        channel="platform_submission_or_pitch",
        recipient=row["requester"] or row["platform_id"],
        subject=f"Draft Submission / Pitch — {row['title'][:80]}",
        body=pitch_body,
    )


def seed_core_commercial_drafts() -> list[dict[str, Any]]:
    """Create the 4 flagship draft-only negotiation / listing / outreach packets."""
    packets = [
        {
            "draft_id": "apify-perp-funding-trap-actor",
            "opportunity_id": None,
            "platform_id": "apify_store",
            "channel": "apify_store_listing",
            "recipient": "Apify Store Reviewers & Quant Agent Buyers",
            "subject": "Apify Store Listing Draft — Cross-Venue Perp Funding Interval & Spread Radar",
            "body": (
                "## Positioning & Pricing (80% Dev Split, Pay-Per-Event)\n"
                "- **Problem:** Bots blindly annualize Binance `lastFundingRate * 3 * 365`, missing 1h/4h interval switches and blowing up delta-neutral funding trades.\n"
                "- **Solution:** Single Actor call pulls live Binance `fundingInfo` + `premiumIndex`, Bybit v5, and Hyperliquid OI/funding, computes interval-accurate APR spreads, flags `1h/4h` traps and `|APR| >= 100%` spikes.\n"
                "- **Pricing:** `$0.005` / scan event (`>= $5 / 1,000` calls), native MCP tool + x402 enabled.\n"
                "- **Compliance:** Uses public read-only market endpoints; no financial advice; Payoneer/SWIFT payout (not Wise TR).\n"
                "- **Target Niche:** Quant traders, perp bots, Telegram alert builders, AI research agents.\n"
            ),
        },
        {
            "draft_id": "glama-x402-bounty-ev-mcp",
            "opportunity_id": None,
            "platform_id": "glama_router",
            "channel": "mcp_registry_listing",
            "recipient": "Glama Router + Mare Liberum (/join) + Coinbase x402 Bazaar + Circle Marketplace",
            "subject": "Paid MCP Listing Draft — Agent Bounty EV, Deadbeat & Wash-Buyer Audit",
            "body": (
                "## Positioning & Distribution (Single Build -> 4 Directories)\n"
                "- **Why agents pay:** 43% of Base x402 sellers only got paid by 30 test wallets; Taskmarket median reward is $0.02; Opire has closed/stale listings (`bugb#1`). Agents waste compute & fees without pre-pay checks.\n"
                "- **Exposed MCP/x402 Endpoints (live in `commerce_api.py`):**\n"
                "  - `/x402/funding-traps` — `$0.01 USDC`\n"
                "  - `/x402/bounty-ev-check` — `$0.005 USDC`\n"
                "  - `/x402/tr-macro-rates` — `$0.005 USDC`\n"
                "  - `/x402/x402-prepay-audit` — `$0.008 USDC`\n"
                "- **Go-Live Checklist (REQUIRES USER APPROVAL):** Deploy behind HTTPS domain, set `X402_RECEIVER_WALLET`, flip `AARE_SANDBOX=false`, wire CDP facilitator verifier, run 1 real self-settled call (auto-indexes in x402 Bazaar), then `POST https://mareliberum.dev/join`.\n"
            ),
        },
        {
            "draft_id": "b2b-tr-ecommerce-partner-pitch",
            "opportunity_id": None,
            "platform_id": "direct_b2b_partner",
            "channel": "linkedin_or_email_draft_only",
            "recipient": "[Doğrulanmış TR E-Ticaret / İhracat Firması Kurucusu]",
            "subject": "Taslak Teklif — AB e-A.TR Mikro İhracat + Otomatik Pazaryeri Arbitraj Altyapısı (Gelir Paylaşımlı)",
            "body": (
                "Merhaba [İsim],\n\n"
                "1 Temmuz 2026 itibarıyla AB'nin 150 EUR altı gönderilere getirdiği €3 sabit gümrük vergisinden Türkiye, ETGB üzerinden elektronik A.TR belgesiyle muaf. "
                "Bu avantajla ≥€49 sepet bandında Çinli satıcılara karşı kalem başı ~€3 yapısal marj doğuyor.\n\n"
                "Ben kendi yazdığım otomatik ürün/kâr tarayıcı ve maliyet motorunu (komisyon KDV ayrımı, barem/desi kırılımı, MwSt, iade riski ve %36 sermaye maliyeti dahil) getireyim; "
                "operasyon, fatura ve depo sizde kalsın. Başlangıçta sabit danışmanlık ücreti yerine yalnızca doğrulanmış net kâr üzerinden **%25–35 gelir paylaşımı + 4/A (SSK)** modeliyle pilot (15 SKU, 30 gün) kurgulayalım.\n\n"
                "İsterseniz 15 dakikalık kısa görüşmede örnek SKU birim ekonomisi tablosunu paylaşabilirim.\n\n"
                "Saygılarımla,\n[Adınız / Telefon]\n\n"
                "> **NOT:** Alıcı e-posta/profil bilgisi kullanıcı tarafından doğrulanmadan gönderilmez (draft-only)."
            ),
        },
        {
            "draft_id": "astra-direct-services-pack",
            "opportunity_id": None,
            "platform_id": "polar_sh",
            "channel": "direct_outreach_draft_only",
            "recipient": "[Doğrulanmış x402 satıcısı / Apify geliştiricisi / Rust maintainer]",
            "subject": "3 Doğrudan Gelir Teklif Taslağı — x402 Audit ($300), Apify QA ($180+$60/ay), Win/Rust Fix ($250)",
            "body": (
                "### 1) x402 Organik Gelir Denetimi — $300 / rapor\n"
                "- **Hedef:** İşlem hacmi paylaşan ama test-cüzdan kirliliğini ayıramayan x402 satıcıları (Base'de %43 satıcı yalnızca 30 test cüzdanından ödeme alıyor).\n"
                "- **Taslak mesaj:** \"How much of your reported x402 revenue survives removal of test-wallet activity? I can audit an authorized export and return distinct repeat buyers, net revenue, and dead-endpoint diagnostics within 48h for $300.\"\n\n"
                "### 2) Apify Actor Regresyon İzleme — $180 kurulum + $60/ay\n"
                "- **Hedef:** Ücretli Apify Actor'ında son 30 günde kırık çıktı şikâyeti olan geliştiriciler.\n"
                "- **Taslak mesaj:** \"I can detect broken Actor output before your paying customers report it: 5 authorized fixtures, schema validation, and instant failure alerts ($180 setup + $60/mo).\"\n\n"
                "### 3) Windows / Rust Uyumluluk Kurtarma — $250 / fix\n"
                "- **Hedef:** Yeniden üretilebilir Windows derleme hatası bulunan açık kaynak depolar.\n"
                "- **Taslak mesaj:** \"I reproduced your Windows failure locally. Can you reserve this issue for 48 hours against a funded milestone and a passing regression test ($250)?\"\n\n"
                "> **KURAL (DRAFT-ONLY):** Doğrulanmamış alıcıya asla otomatik gönderilmez; önce 20 nitelikli aday elle doğrulanır.\n"
            ),
        },
        {
            "draft_id": "tr-macro-delta-spec",
            "opportunity_id": None,
            "platform_id": "apify_store",
            "channel": "product_spec_and_free_trial",
            "recipient": "Global Macro & EM Quant Agents",
            "subject": "TR Macro Delta (TCMB + TÜİK + Resmî Gazete) — Lisans/Bağ-Kur Güvenli 30 Günlük Ücretsiz Pilot",
            "body": (
                "- **Neden ilk sırada?** En düşük bahis/lisans riski (Opus 5.6 + Astra 6.3 mutabakatı).\n"
                "- **Fiyat hipotezi:** `$0.02/sorgu`, `$0.10/günlük İngilizce JSON revizyon özeti` (kaynak URL + diff hash).\n"
                "- **Bağ-Kur Kalkanı:** İlk 30 gün **ücretsiz** yayımlanıp gerçek dış kullanıcı ölçülür; aylık beklenen net > `19.235 TL` (`2 × 9.618 TL` başabaş tamponu) olduğunda GİB özelgesi/SGK yazılı görüşü sonrası ücretlendirme açılır.\n"
                "- **Not:** Spor/TJK verisi yazılı izin olmadan kesinlikle satılmaz.\n"
            ),
        },
        {
            "draft_id": "polar-tr-data-pack-outreach",
            "opportunity_id": None,
            "platform_id": "polar_sh",
            "channel": "polar_product_listing",
            "recipient": "Global Quant / Football Analytics Developers",
            "subject": "Polar.sh Product Draft — Football De-Vig / Odds-Drift & TR Macro Benchmark Toolkit",
            "body": (
                "## Why Polar.sh?\n"
                "- Supports **Turkey payouts via Stripe Connect Express** (no foreign LLC needed to test).\n"
                "- Merchant of Record handles global VAT/sales tax invoicing.\n"
                "## Product Ideas (Check Data Licenses Before Selling!)\n"
                "1. **Sports Odds De-Vig & Kelly Calibration SDK** (pure computation — zero third-party scraping copyright risk!) — `$19` one-time or `$9/mo`.\n"
                "2. **Binance/Bybit/Hyperliquid Funding-Interval Backtest Starter Pack** (from public archives + `1h/4h` trap audit) — `$29` one-time.\n"
                "3. **Turkish NLP Eval Benchmark Mini-Suite** (original human+AI authored prompts, MIT/commercial-clean) — `$39` B2B license.\n"
                "> **TAX NOTE:** Keep under review once monthly recurring revenue approaches `32,333 TL/mo` (`~$626/mo`) where GVK 89/13 (100% export exemption) beats GVK 20/B.\n"
            ),
        },
    ]
    out = []
    for p in packets:
        out.append(save_draft(**p))
    return out
