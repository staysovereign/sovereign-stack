# SOVEREIGN
### *Govern Your Attention*

> Reclaim the right to be unreachable.

Sovereign is a self-hosted communication router. Messages arrive from all your platforms — WhatsApp, Instagram, Telegram, Email, SMS — pass through an urgency evaluation engine, and either reach you immediately via SMS on a dumb phone, or wait quietly in the Vault until you choose to engage.

It is not a notification manager. It is a filter with a philosophy.

---

## How it works

```
[WhatsApp]  ─┐
[Instagram] ─┤
[Telegram]  ─┼   connectors/    →   core (urgency engine)   →   SMS → dumb phone
[Email]     ─┤   (Node.js)          (Python / FastAPI)           ↑
[SMS]       ─┘                           │                       └── reply routing
                                         ↓
                                       Vault
                                  (held messages)
```

Every message is evaluated through three tiers:

| Tier | Name | Description |
|---|---|---|
| 1 | **The Council** | Your curated VIP list. Their messages always reach you. |
| 2 | **The Decrees** | Your rules. Keywords, frequency, platform filters. |
| 3 | **The Advisor** | A local AI that learns your urgency patterns over time. |

If no tier claims urgency, the message waits in **The Vault** — held, never deleted.

---

## Vocabulary

| Term | Meaning |
|---|---|
| **The Council** | Your VIP list. Small by design (soft cap: 10). |
| **The Decrees** | Your rules. `IF [condition] THEN [pass/hold]`. |
| **The Advisor** | Local AI behavioral model (Ollama). Never cloud inference. |
| **The Vault** | Everything held. Waiting for your attention, on your schedule. |
| **The Chronicle** | Honest log of every decision Sovereign made. |
| **The Realm** | Your Sovereign instance — your config, your data, your rules. |
| **The Territory** | Your dumb phone. The calm device that is your interface with the world. |
| **The Commonwealth** | The Sovereign community sharing Decrees and insights. |

---

## Quick start

```bash
git clone https://github.com/staysovereign/sovereign-stack.git
cd sovereign

# First time only — generates secrets, checks prerequisites
./setup.sh

# Edit .env: set DUMB_PHONE_NUMBER, TWILIO_*, and one connector token
# Then start everything
docker compose up -d

# Pull the Ollama model (runs in the background, takes a few minutes)
make ollama-pull
```

Open the interface at **http://localhost**. On first load, Sovereign asks you one question: who should always reach you?

> 📖 **New to Sovereign?** The [User Guide](docs/USER_GUIDE.md) explains every screen and how to configure it, in plain language with examples — written for non-technical users.

### With WhatsApp & Instagram (Matrix bridges)

WhatsApp and Instagram are bridged through a private Matrix homeserver (Synapse) plus mautrix bridges (mautrix-whatsapp and mautrix-meta), so the real you stays reachable and Sovereign filters transparently. A few guided steps each — generate the bridge config, register it, create the Matrix user, and link your account (WhatsApp via a pairing code, Instagram via session cookies):

```bash
./setup.sh --whatsapp            # prepares the shared Synapse config
```

> 📖 Then follow the **[Matrix Bridge Setup guide](docs/WHATSAPP_SETUP.md)** — a complete, step-by-step walkthrough for both bridges, with troubleshooting.

Once linked, always start the stack **with the whatsapp profile** so Synapse and the bridge run too:

```bash
docker compose --profile whatsapp up -d      # or: make up-whatsapp
```

---

## Architecture

Seven layers, built in order:

| # | Layer | Status | Description |
|---|---|---|---|
| 1 | **Ingestion** | ✅ Done | Platform connectors normalize all messages into a single schema |
| 2 | **Urgency Engine** | ✅ Done | Three-tier evaluation: Council → Decrees → Advisor |
| 3 | **Delivery** | ✅ Done | SMS formatter, quiet hours, Twilio + gammu gateway |
| 4 | **Reply Routing** | ✅ Done | Dumb phone SMS commands routed back to originating platform |
| 5 | **The Advisor** | ✅ Done | Local Ollama behavioral model, learns from your response patterns |
| 6 | **The Interface** | ✅ Done | Browser-only React UI: Vault, Council, Decrees, Advisor, Chronicle |
| 7 | **Deployment** | ✅ Done | Full Docker Compose stack; setup script; Makefile; WhatsApp bridge profile |

---

## Platform connectors

| Platform | Method | Status |
|---|---|---|
| Telegram | Official Bot API (polling) | ✅ |
| Email | IMAP IDLE | ✅ |
| WhatsApp | mautrix-whatsapp Matrix bridge | ✅ |
| SMS | Twilio webhook | ✅ |
| Instagram | mautrix-meta Matrix bridge | ✅ |
| Facebook Messenger | mautrix-meta (messenger mode) | ⏳ same bridge, not enabled |

---

## Configuration

Copy `.env.example` to `.env` and fill in your values. Minimum viable config:

```env
DUMB_PHONE_NUMBER=+1234567890
TELEGRAM_BOT_TOKEN=your-bot-token    # from @BotFather
TWILIO_ACCOUNT_SID=ACxxx
TWILIO_AUTH_TOKEN=xxx
TWILIO_PHONE_NUMBER=+1987654321
TWILIO_WEBHOOK_URL=https://your-host/sms/webhook   # needed for inbound: signatures are always verified
```

For WhatsApp and Instagram, you additionally run the Matrix bridges (Synapse + mautrix-whatsapp / mautrix-meta); the `@sovereign` user's `MATRIX_ACCESS_TOKEN` is created during setup, and `BRIDGE_SELF_IDS` lists your own account ids so messages you send yourself aren't surfaced. See the **[Matrix Bridge Setup guide](docs/WHATSAPP_SETUP.md)**.

### Email connector tuning

The email connector watches your inbox and routes new mail through the engine. To stop a large backlog of existing unread mail from flooding delivery on startup, set how many pre-existing unseen messages it processes on boot:

```env
# unset → 10 (safe default)   ·   0 → skip backlog, only new mail
# N → the N most recent unseen ·   all → process every unseen message
EMAIL_STARTUP_SCAN_LIMIT=10
```

Mail arriving *after* startup is always processed live, regardless of this setting.

### SMS delivery gateway

Sovereign can send the urgent SMS through one of several gateways, chosen with `SMS_GATEWAY` (or auto-detected in the order **twilio → infinireach → android → gammu**):

| `SMS_GATEWAY` | Who it's for | Setup |
|---|---|---|
| `twilio` | Quickest start | Set `TWILIO_*` credentials |
| `infinireach` | No USB modem; want a hosted relay that sends via your own SIM | [InfiniReach](https://infinireach.io) account + `INFINIREACH_API_KEY` |
| `android` | No USB modem; prefer a fully local LAN setup | An Android phone with a SIM running an HTTP SMS-gateway app on your LAN |
| `gammu` | Full sovereignty | A USB GSM modem + `GAMMU_CONFIG_PATH` |

Both `infinireach` and `android` use a phone's SIM, so SMS is **local-to-local** — avoiding the foreign-number A2P filtering that blocks cloud long codes in some countries (e.g. Colombia).

**InfiniReach replies (inbound):** to route your dumb-phone replies back, configure InfiniReach's `message.inbound` webhook to:

```
POST  https://<your-public-host>/infinireach/webhook
```

The connectors port must be reachable from the internet (port-forward or a tunnel like ngrok/cloudflared). **`INFINIREACH_WEBHOOK_SECRET` is required** — append `?secret=…` to the URL (or send it as an `X-Webhook-Secret` header). Without it the webhook answers `503` and ignores the request, because the sender number in the payload is forgeable. Outbound works without any of this; only replies need the public webhook.

**Android phone gateway (capcom6):** install **[capcom6 "SMS Gateway for Android"](https://github.com/capcom6/android-sms-gateway)** on a phone with a working SIM, enable its **Local server**, put the phone on the same network as Sovereign, then:

```env
SMS_GATEWAY=android
ANDROID_SMS_GATEWAY_URL=http://<phone-ip>:8080   # /message is appended for you
ANDROID_SMS_GATEWAY_USER=<capcom6 Local-server username>
ANDROID_SMS_GATEWAY_PASS=<capcom6 Local-server password>
```

Sovereign POSTs `{"message": "<text>", "phoneNumbers": ["<dumb-phone>"]}` to `<url>/message` with HTTP Basic auth and treats capcom6's `202 Accepted` as sent. Copy the **Local-server** credentials (not Cloud) **exactly** — a wrong username returns `401`. The phone sends from its own SIM, so local-to-local SMS avoids the foreign-number A2P filtering that blocks cloud providers in some countries — a solid stand-in until a GSM modem/HAT + gammu.

> **Keep the gateway phone reachable.** Because it runs over your LAN, the phone must be awake and on the network when an urgent SMS fires — keep it on power and exempt the app from battery optimization. If it's briefly unreachable a send fails, but the message is never lost: it falls back to the Vault.

> **`202 Accepted` means "queued on the phone," not "sent."** Sovereign marks a message delivered the moment capcom6's HTTP server accepts the request — actual SMS transmission then happens asynchronously *on the phone*, outside Sovereign's visibility. If notifications feel delayed or arrive in a sudden batch (e.g. several WhatsApp messages all landing on the dumb phone together, seemingly triggered by an unrelated later message), the pipeline itself isn't the bottleneck — check `docker compose logs core | grep 'SMS sent'` timestamps against `delivery_log.sent_at` first to confirm Sovereign's side is instant (it almost always is), then look at the gateway phone itself:
> - **Battery optimization** exempted for capcom6 specifically (not just "keep awake" generally) — Android's Doze mode throttles background SMS sending even when the HTTP server stays reachable.
> - capcom6 should run as a **foreground service with a persistent notification** — if that notification isn't showing, Android may be killing/throttling it in the background.
> - Phone **screen-off idle time**: some OEM battery managers (Xiaomi/MIUI, Samsung, Huawei) apply extra restrictions beyond stock Android — check the vendor's own battery/autostart settings for the app in addition to the standard Android setting.
> - capcom6 keeps its **own send log/history** in-app — compare its actual transmission timestamps against Sovereign's `delivery_log.sent_at` to confirm whether the delay is really on the phone.

*Inbound replies (dumb phone → original chat).* capcom6 (unlike send-only apps) can **forward received SMS to a webhook**, which is what routes your dumb-phone reply back to WhatsApp/Instagram/etc. capcom6 only calls **`https://`** webhook URLs (or `127.0.0.1`) — it will not call plain `http://`, and fails silently if you configure one.

In **Local server** mode the app's Webhooks screen has no add form — webhooks are registered via a REST call to the device instead, using the same Local-server credentials from your `.env`:

```bash
curl -X POST \
  -u "$ANDROID_SMS_GATEWAY_USER:$ANDROID_SMS_GATEWAY_PASS" \
  -H "Content-Type: application/json" \
  -d '{"url": "https://<this-host-lan-ip>:4443/android/webhook?secret=<ANDROID_SMS_GATEWAY_WEBHOOK_SECRET>", "event": "sms:received"}' \
  http://<phone-ip>:8080/webhooks
```

Note: this is `/webhooks`, not the `/3rdparty/v1/webhooks` path used for **cloud** mode — the cloud path 404s on a local-mode device. `GET` the same URL to list registered webhooks and confirm it stuck (expect `201` on POST, with the new webhook's `id`/`url`/`event` echoed back).

This requires Sovereign's HTTPS listener to be up: a TLS cert/key must be present at `./certs/webhook.crt` / `./certs/webhook.key` (mounted read-only into the `connectors` container), with CN/SAN matching `<this-host-lan-ip>`. If those files are missing, `docker compose logs connectors` will show `no webhook TLS cert found — HTTPS webhook listener disabled` and capcom6's replies will never arrive (no error either side — just silence). Override the cert paths with `WEBHOOK_TLS_CERT` / `WEBHOOK_TLS_KEY`, and the listening port with `CONNECTORS_TLS_PORT`, if needed.

Sovereign parses capcom6's payload automatically (sender from `phoneNumber`, text from `message`; it also accepts `from`/`sender`/`text`/`body` from other forwarders). A text from the dumb phone is routed to `/reply` (sent back to the original chat); anything else is ingested as an inbound SMS. **`ANDROID_SMS_GATEWAY_WEBHOOK_SECRET` is required** (`setup.sh` generates it) and must be appended as `?secret=…` to the webhook URL, as in the `curl` above. Without it the webhook answers `503`: anyone on your network could otherwise forge a dumb-phone command just by putting your number in the payload. No public tunnel needed — both phone and host are on your LAN. To narrow exposure further, set `CONNECTORS_BIND_ADDR` to this host's LAN IP.

Webhook retries are de-duplicated: core drops a repeated inbound message (same gateway message id) and a repeated dumb-phone command (same id, or the same text within 2 minutes), so a slow ack never sends your reply twice.

### Voice notes → text (local Whisper)

Voice notes from WhatsApp, Instagram and Telegram are transcribed **on this machine** by the `transcriber` service (faster-whisper, model `small` by default, int8 on CPU). The audio is fetched from Synapse / the Telegram Bot API and sent only to that local service; nothing goes to a cloud API. Claude can't do this anyway, because its API doesn't accept audio.

- **Held voice notes** are transcribed in the background. The text becomes the message body, so `read N`, `list`, the Vault in the dashboard (🎤 *transcribed*), and the `ask` context show what was said.
- **Urgent voice notes** are transcribed *before* the SMS goes out, so the SMS reads `[WA] Ana: Voice 12s: ven ya, es urgente` instead of `🎤 Voice note`. The transcript is made GSM-7 safe (accents stripped) so it fits in one SMS. If transcription takes more than 30 s, or the note is longer than 40 s (it couldn't finish in time), the SMS goes out without it.
- Speed measured on an 8-thread laptop CPU: about **0.7 s per second of audio** with 4 threads. More threads were *slower* here (hyperthreads compete), and greedy decoding was 4× slower because it falls into repetition and retries. Tune with `WHISPER_CPU_THREADS` if your CPU differs.
- Enable with `TRANSCRIBER_URL=http://transcriber:9000` in `.env`. On the first start the model (~470 MB) downloads once into the `whisper_models` volume; after that it loads offline. Use `WHISPER_MODEL=base` (faster, less accurate) or `medium` (slower, best), and `WHISPER_LANGUAGE=es` to skip language detection.

### Health alerts

Core runs a watchdog that checks, every 2 minutes, the things whose failure would otherwise look like a quiet day:

| Check | Fails when |
|---|---|
| Matrix server | Synapse's `/health` is unreachable |
| WhatsApp / Instagram | the bridge is unreachable, has no login, or the login isn't `CONNECTED` (e.g. `BAD_CREDENTIALS` after WhatsApp unlinks the device) |
| SMS gateway | the last 3 real sends all failed |
| Voice transcription | the local transcriber isn't answering (only if `TRANSCRIBER_URL` is set) |
| Backups | the last good backup is more than 48 h old (only once a backup has run) |

If a check stays failing for ~6 minutes you get an SMS such as `SOVEREIGN ALERT: WhatsApp down since 14:02 UTC - BAD_CREDENTIALS`, repeated every 24 h while it lasts, and a short "back online" SMS when it recovers. Alerts wait for quiet hours to end rather than waking you. (An SMS-gateway alert can only arrive once the gateway works again, so it's phrased as a recap pointing you at the Vault.) The `status` command adds a `Links:` line, and **Settings → Connections** in the dashboard shows each check.

Bridge checks need each bridge's provisioning secret in `.env` (`WHATSAPP_PROVISIONING_SECRET`, `INSTAGRAM_PROVISIONING_SECRET`); see `.env.example` for the one-liner that reads it from the bridge's `config.yaml`. Without it that bridge simply isn't checked.

### Experimental AI SMS commands

Two extra SMS commands, `ask` and `world` (full syntax in [SMS command reference](#sms-command-reference) below), let you text a question — or, for `world`, an action — from the dumb phone and get an AI answer back. Still experimental and rough around the edges (see **Known limitations** below).

**`ask` — local, offline, free.** Answered by the same Ollama model the Advisor uses (`OLLAMA_URL`/`OLLAMA_MODEL`, in `.env.example` under "The Advisor"). Nothing leaves the machine. No extra config needed beyond what the Advisor already requires.

`ask` is also *grounded* in your own recent Sovereign activity — `reply/context.py` feeds it a summary of recent deliveries (`reply_sessions`) and what's currently held in the Vault, so "who messaged me last" or similar can work. This context never goes anywhere near `world`/Claude — see the privacy note below.

**`world` — cloud, opt-in, costs money per request.** Calls the Claude API with web search, for anything needing live/current information `ask` can't have (directions, business hours, current events). Disabled unless `ANTHROPIC_API_KEY` is set:

```env
ANTHROPIC_API_KEY=sk-ant-...
# CLAUDE_MODEL=claude-haiku-5-5   # default; cheapest tier, tuned for short SMS lookups
```

`world` is tuned for low cost: `claude-haiku-5-5` by default, thinking effort `low`, the basic (non-dynamic-filtering) web search tool capped at one search per request, and a 512-token response cap. Override `CLAUDE_MODEL` only if you've measured that answers actually need a bigger model.

**`world` can take actions, not just answer** — via Claude tool use (`reply/actions.py`):
- `world remind me in 1h to call mama` → schedules a real SMS reminder (`reminders` table, drained by a background loop on `reply/reminders.py`, same polling pattern as the quiet-hours drain in `delivery/worker.py`).
- `world add Simon to the council` → promotes a contact to VIP (the Council) — only works for contacts who've sent at least one urgent message before, since it looks them up by fuzzy name match against `reply_sessions`.

**Follow-up memory.** Both commands remember the last exchange for 5 minutes (`ai_followup` table) — a quick follow-up SMS like "and Germany?" reuses the prior question/answer instead of needing it restated. An exchange where `world` took an action (set a reminder, added someone to the Council) is deliberately *not* remembered this way — a model replaying its own tool call as prior context is prone to reflexively firing it again on the next, unrelated question.

**SMS encoding.** Replies are sanitized to plain ASCII (`reply/sms_text.py`) before sending — accents stripped, symbols like `°`/`—`/`…` replaced with ASCII equivalents — because a single non-GSM-7 character (e.g. a degree sign in a weather answer) forces the whole SMS into UCS-2 encoding, which fits far fewer characters per segment (~70 vs ~160) and can arrive truncated if the gateway doesn't concatenate multi-part messages cleanly. Trade-off: Spanish replies lose their accents (café → cafe).

**Privacy boundary.** `ask`'s grounding context (your message activity) is deliberately *not* sent to `world`/Claude — only the question text itself crosses to the cloud. Extending grounding to `world` would mean sending real message content/sender names to Anthropic; that's a real design tradeoff, not an oversight, and hasn't been made.

**Known limitations:**
- The local model can pick the wrong entry out of the grounding context (small-model reasoning, not a data bug) — don't rely on `ask`'s answers about your own activity for anything that matters.
- `add_to_council`'s dedup check catches exact/accent-only name variants (e.g. "mama" vs "Mamá") but not a contact already on the Council under a genuinely different nickname (e.g. phone-keyed "Mon" vs `reply_sessions`' "Simon" for the same person) — there's no shared identifier available from the SMS side to join on.
- `ask`'s grounded prompt is long enough that CPU-bound local inference can take well past Ollama's default timeout — `advisor/ollama.py`'s `generate()` takes an optional `timeout` override for this (75s from the grounded call; unchanged default elsewhere).

---

## Default Decrees

Every new Realm ships with three Decrees:

| Priority | Name | Condition | Action |
|---|---|---|---|
| 1 | Hold all group messages | Message is in a group | **HOLD** — always, no override |
| 10 | Urgency keywords | emergency, urgent, hospital, accident, llámame, ayuda, please call | **PASS** |
| 20 | Frequency escalation | Same sender 3+ messages in 10 minutes | **PASS** |

You can add, edit, or disable Decrees through the Interface at `http://localhost` after running `docker compose up`.

---

## SMS command reference

When your dumb phone receives an urgent message, you have a 15-minute reply window. Just text back your reply. After the window expires, use commands:

```
r Sounds good, call you back    → reply to most recent urgent message
r mama I'll be home soon        → reply to last message from contact "mama"
r 2 On my way                   → reply to 2nd most recent message
m mama I'm safe, call me        → write FIRST to a Council member (opens the chat if needed)
list                            → see recent held messages
read 3                          → read full content of message #3
status                          → vault summary
ask How many ml in a cup?       → ask the local AI agent (Ollama) — experimental
ask who messaged me last?       → same, grounded in your own recent Sovereign activity — experimental
world directions to the airport → ask Claude instead, with live web search — experimental, opt-in
world remind me in 1h to call mama → schedule a real SMS reminder — experimental, opt-in
world add Simon to the council  → promote a recent contact to VIP — experimental, opt-in
```

Sovereign sends a confirmation SMS back after each command.

**Starting a conversation (`m`).** `r` can only answer someone who has already reached you. `m <name> <message>` writes first, which is what you need in an emergency, to anyone **on your Council**. For WhatsApp/Instagram the bridge finds the existing chat from the member's stored number/id, or opens a new one. Telegram uses the member's user id; email and SMS use the stored address or number.

- The name can be several words (`m ana lopez ...`). It matches whole words, accents ignored, so `mama` finds *Mamá* but `ana` doesn't find *Mariana*.
- If more than one member matches, nothing is sent. You get `Which one? Ana López, Ana Ruiz…` back.
- Only Council members can be written to first, so a typo can't message a stranger.
- After an `m`, that person becomes your active conversation for 15 minutes, so a quick `r …` follow-up goes to them, not to whoever texted you last.
- WhatsApp/Instagram need the bridge provisioning secrets in `.env` (the same ones the health watchdog uses).

`ask` (Ollama, local, free) and `world` (Claude, cloud, opt-in) are experimental — setup, cost tuning, the actions `world` can take, and known limitations are covered under [Experimental AI SMS commands](#experimental-ai-sms-commands) in Configuration above.

---

## Deployment

Sovereign has one deployment model: your server, your machine, your rules. There is no managed cloud, no subscription, no company holding your messages. That is not a missing feature. It is the point.

### Hardware options

Run Sovereign only on **hardware you physically own**. This is deliberate — there is intentionally **no VPS/cloud option here**. Sovereign holds live, impersonation-grade **platform session tokens** (WhatsApp / Instagram / Telegram) and your full triaged **message history**. On rented infrastructure those bytes sit on someone else's computer, subject to their access and jurisdiction — which contradicts the whole promise. A VPS would give you software sovereignty but not data sovereignty; for this tool, that's not enough.

| Option | Cost | Notes |
|---|---|---|
| **Raspberry Pi 5 (8 GB) + GSM/LTE HAT** | ~€100 one-time | **Recommended appliance.** Full sovereignty — runs everything, SMS from your own SIM via gammu |
| Old laptop / mini-PC / home server | Reuse what you own | Ideal if you already have one: capable, always-on, at home |
| Raspberry Pi 4 (8 GB) | ~€60 one-time | Budget floor for the full stack; the Advisor just runs slower |

**Sizing.** Everything but the Advisor fits in ~1 GB; **Ollama** (the local LLM) is the one heavy piece (~3–4 GB while generating). So:

- **Full stack incl. Advisor:** Raspberry Pi 5 (8 GB) recommended; Pi 4 (8 GB) is the practical floor (LLM is slow but runs async, so it never blocks routing). On 4 GB, use a tiny model (`llama3.2:1b`) or offload Ollama to another machine via `OLLAMA_URL`.
- **Without the Advisor:** 2 GB is plenty. You lose only AI *suggestions* — the gatekeeping (Council + Decrees) doesn't use the LLM.
- **Always:** 64-bit OS (arm64 — all images are arm64; no Pi Zero/1/2/3), and **run from an SSD/NVMe, not an SD card** — Synapse + SQLite write often enough to kill SD cards.

**SMS radio for gammu (USB modem vs. GSM HAT).** For a permanent Pi appliance a **GSM/LTE HAT is the better choice** than a USB dongle: it's integrated (nothing to knock loose), has a proper antenna connector, and is tidier. Caveats worth planning for:

- **Prefer a 4G LTE HAT** (e.g. SIM7600-based) over 2G-only modules (SIM800/900) — 2G/3G networks are being shut down in many countries; SMS-over-LTE keeps working. Check whether your carrier still runs 2G before buying a 2G board.
- **Power:** cellular radios draw large current bursts on transmit. Use a strong PSU (the Pi 5 27 W supply) and, if the HAT has a dedicated power input, feed it — under-powering causes random resets mid-send.
- **Connection:** HATs present either as a UART on the GPIO header (`/dev/ttyS0`/`/dev/ttyAMA0`, enable the serial port + free it from the login console) or as USB (`/dev/ttyUSB*`). gammu handles both.
- **Docker:** pass the device into the `core` container (e.g. `devices: ["/dev/ttyUSB2:/dev/ttyUSB2"]`) and point `GAMMU_CONFIG_PATH` at a gammu config for it.

### Common operations

```bash
make logs           # Tail all service logs
make status         # Show running containers and health
make backup         # Full, verified backup of all state to ./backups/
make update         # Pull latest images and rebuild
make ollama-pull    # Pull the Ollama LLM model
make whatsapp-qr    # Tail the bridge logs (WhatsApp pairing / login)
make up-whatsapp    # Start full stack with WhatsApp and Instagram bridges
```

### Backups

`make backup` writes `backups/sovereign-<timestamp>.tar.gz` (mode `600`) containing everything needed to rebuild this install:

- `sovereign.db` — Vault, Council, Decrees, Chronicle, settings
- Synapse — `homeserver.db`, `homeserver.yaml`, `signing.key` (media store only with `BACKUP_MEDIA=1`; it's large and re-fetchable)
- Both bridges — their DB (**this is the WhatsApp/Instagram login session**), `config.yaml`, `registration.yaml`
- Connector state and your `.env`

It's safe while the stack runs: SQLite databases are copied with the online backup API (a plain copy of a WAL database can be inconsistent). Every archive is re-opened and `integrity_check`ed right after writing, and only the newest `BACKUP_KEEP` (default 14) are kept.

```bash
make backup-cron                                   # daily at 03:30 via your crontab (log: backups/backup.log)
make backup-verify FILE=backups/sovereign-….tar.gz # check an archive without touching anything
make restore FILE=backups/sovereign-….tar.gz       # verify → confirm → stop stack → restore → start
```

`restore` keeps your current `.env` and writes the archived one to `.env.from-backup` (on a fresh machine with no `.env`, it's restored directly). The health watchdog alerts by SMS if the last good backup is more than 48 h old.

> The archive holds live sessions and secrets. `backups/` is on the same disk as the stack, so also copy archives somewhere else (an external drive, another machine) — a dead disk takes both otherwise.

---

## Tech stack

| Component | Technology |
|---|---|
| Core engine | Python 3.12 + FastAPI |
| Platform connectors | Node.js 22 + Express |
| WhatsApp / Instagram bridges | mautrix-whatsapp + mautrix-meta (Go) |
| Database | SQLite (WAL mode) |
| AI / Advisor | Ollama (local LLM — never cloud) |
| SMS gateway | Twilio / InfiniReach / Android HTTP / gammu (USB GSM modem) |
| Interface | React + Vite |
| Deployment | Docker Compose + setup.sh + Makefile |
| License | AGPL-3.0 |

---

## Core guardrail

> **Sovereign never silently drops a message.**
> Every message either passes through or is held in the Vault.
> Nothing is deleted. Nothing is lost.

---

## License

[AGPL-3.0](LICENSE) — anyone can run it, modify it, and must keep modifications open source. Commercial use requires contribution back.

---

## Community

- [Wiki](../../wiki) — full documentation: installation, platform setup, Decrees guide, troubleshooting
- [Discussions](../../discussions) — the Commonwealth: setups, Decree sharing, questions, philosophy
- [staysovereign.io](https://staysovereign.io) — project home

---

*Sovereign. Govern your attention.*
