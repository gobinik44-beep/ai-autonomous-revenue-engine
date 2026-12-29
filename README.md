# AI Autonomous Revenue Engine PRO

Türkiye'de bireysel kullanıcı için **29 Aralık 2026 canlı verilerine** dayalı, **düz mimarili** (6 Python dosyası + SQLite WAL + FastAPI + x402/MCP + koyu komut paneli) otonom fırsat tarama, uyum/güvenlik denetimi, EV puanlama, taslak-sadece pazarlık/başvuru ve öğrenme sistemi.

## Dosya Yapısı
- `config.py` — 21 platform denetim tablosu, 2026 TR vergi/SGK sabitleri, abonelik API hakları
- `db.py` — SQLite WAL şeması (`platforms`, `opportunities`, `ledger`, `learning_priors`, `scan_runs`, `outreach_drafts`, `agent_services`)
- `engine.py` — Canlı keşif (Taskmarket, Superteam Earn, Opire + GitHub state, Mare Liberum `odds.json` + make.fun, Telegraph), Prompt Injection / CAPTCHA / Expiry / Region / Deadbeat / Unfunded kapıları, iskontolu EV formülü ve yönlendirici
- `agents.py` — **Draft-only** (otomatik gönderim kapalı!) başvuru, ilan ve B2B/hizmet pazarlık paketleri
- `commerce_api.py` — Ücretsiz `/.well-known/x402` ve `/api/tools` keşif uçları + 4 adet HTTP 402 korumalı mikro API (`/x402/funding-traps`, `/x402/bounty-ev-check`, `/x402/tr-macro-rates`, `/x402/x402-prepay-audit`)
- `app.py` + `static/index.html` — FastAPI panel sunucusu (`127.0.0.1:8790`)
- `cli.py` — `init` / `scan` / `draft` / `serve`
- `tests/test_engine.py` — Birim ve entegrasyon test paketi

## Hızlı Çalıştırma

```powershell
cd C:\Users\porci\.gemini\antigravity\scratch\ai-autonomous-revenue-engine

# 1) Testler
pytest -v

# 2) Veritabanı + canlı tarama + taslak paketleri
python cli.py scan

# 3) Komut paneli + x402 API (yalnız localhost)
python cli.py serve --port 8790
# Panel: http://127.0.0.1:8790
# x402 Discovery: http://127.0.0.1:8790/.well-known/x402
```

## Güvenlik & Uyum Kuralları
- **Dış iletişim / gönderim / ödeme her zaman kullanıcı onaylı (`draft-only`)**.
- **Kesinleşmiş gelir (`earned_settled`) için `tx_ref` (tx hash veya banka referansı) zorunludur.**
- **`AARE_SANDBOX=true` varsayılandır**; gerçek Base USDC tahsilatı öncesi HTTPS domain, `X402_RECEIVER_WALLET` ve CDP facilitator doğrulayıcısı bağlanmalıdır.
- **Tüketici abonelikleri (ChatGPT / Claude Pro / Gemini Pro) API backend/proxy olarak yeniden satılamaz**; yalnız yerel geliştirme ve taslak üretimi için kullanılır.
