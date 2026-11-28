# Recipes use bash features (read -p); Debian's /bin/sh is dash.
SHELL := /bin/bash

.PHONY: setup setup-whatsapp up up-whatsapp down logs status backup backup-verify restore backup-cron ollama-pull whatsapp-qr update

# ── Setup ──────────────────────────────────────────────────────────────────────
setup:
	@chmod +x setup.sh && ./setup.sh

setup-whatsapp:
	@chmod +x setup.sh && ./setup.sh --whatsapp

# ── Lifecycle ─────────────────────────────────────────────────────────────────
up:
	docker compose up -d

up-whatsapp:
	docker compose --profile whatsapp up -d

down:
	docker compose --profile whatsapp down

logs:
	docker compose --profile whatsapp logs -f

status:
	docker compose --profile whatsapp ps

# ── Ollama ────────────────────────────────────────────────────────────────────
# Pull the default model (llama3.2). Change OLLAMA_MODEL in .env to override.
ollama-pull:
	@MODEL=$$(grep '^OLLAMA_MODEL=' .env 2>/dev/null | cut -d= -f2 | tr -d '"'); \
	MODEL=$${MODEL:-llama3.2}; \
	echo "Pulling $$MODEL…"; \
	docker compose exec ollama ollama pull "$$MODEL"

# ── WhatsApp ──────────────────────────────────────────────────────────────────
# Watch the mautrix log until the QR code appears, then scan with WhatsApp.
whatsapp-qr:
	docker compose --profile whatsapp logs -f mautrix

# ── Data ──────────────────────────────────────────────────────────────────────
# Full backup of all state (Sovereign DB, Synapse, bridge sessions/configs,
# connector state, .env) into ./backups/sovereign-<timestamp>.tar.gz. Safe while
# running (SQLite online backup), verified after writing, keeps the newest
# BACKUP_KEEP (14). BACKUP_MEDIA=1 also includes Synapse's media store (~GBs).
BACKUP_RUN = HOST_UID=$$(id -u) HOST_GID=$$(id -g) docker compose --profile tools run --rm -T backup

backup:
	@mkdir -p backups
	@$(BACKUP_RUN) backup

# Check an archive is complete and every DB passes integrity_check.
backup-verify:
	@test -n "$(FILE)" || (echo "Usage: make backup-verify FILE=backups/sovereign-....tar.gz" && exit 1)
	@$(BACKUP_RUN) verify "$(notdir $(FILE))"

# Restore everything from an archive: stops the stack, restores, starts it again.
# The current .env is kept; the archived one is written to .env.from-backup.
restore:
	@test -n "$(FILE)" || (echo "Usage: make restore FILE=backups/sovereign-....tar.gz" && exit 1)
	@$(BACKUP_RUN) verify "$(notdir $(FILE))"
	@echo "Restoring $(FILE) — this OVERWRITES the current databases and bridge sessions."
	@read -p "Continue? [y/N] " c && [ "$$c" = "y" ]
	docker compose --profile whatsapp stop
	@$(BACKUP_RUN) restore "$(notdir $(FILE))"
	docker compose --profile whatsapp up -d

# Install a daily 03:30 backup in your crontab (idempotent).
backup-cron:
	@mkdir -p backups
	@line="30 3 * * * cd $(CURDIR) && make backup >> $(CURDIR)/backups/backup.log 2>&1"; \
	( crontab -l 2>/dev/null | grep -vF "$(CURDIR) && make backup"; echo "$$line" ) | crontab - && \
	echo "Installed: $$line"

# ── Maintenance ───────────────────────────────────────────────────────────────
update:
	docker compose --profile whatsapp pull
	docker compose --profile whatsapp build --pull
	docker compose --profile whatsapp up -d
	@echo "Update complete. Check 'make status' and 'make logs'."
