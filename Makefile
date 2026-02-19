.PHONY: setup install check-key cache test run run-openai run-claude update-comps clean help

PYTHON = python3
PIP = pip3
BACKEND = python-backend

help: ## Mostra esta ajuda
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

setup: install check-key cache ## Setup completo (instala deps, verifica key, popula cache)
	@echo ""
	@echo "✅ Setup completo! Para iniciar:"
	@echo "   make run        — Modo local (sem API)"
	@echo "   make run-openai — Modo com OpenAI (mais barato)"
	@echo "   make run-claude — Modo com Claude API"
	@echo "   make test       — Testar pipeline com board simulado"

install: ## Instala dependências Python
	@echo "📦 Instalando dependências..."
	$(PIP) install -r $(BACKEND)/requirements.txt

check-key: ## Verifica se API keys estão configuradas (opcional)
	@if [ -n "$$OPENAI_API_KEY" ]; then \
		echo "✅ OPENAI_API_KEY configurada"; \
	elif [ -n "$$ANTHROPIC_API_KEY" ]; then \
		echo "✅ ANTHROPIC_API_KEY configurada"; \
	else \
		echo "ℹ️  Nenhuma API key encontrada (opcional — modo local funciona sem API)"; \
		echo "   Para OpenAI:  export OPENAI_API_KEY=sk-..."; \
		echo "   Para Claude:  export ANTHROPIC_API_KEY=sk-ant-..."; \
	fi

cache: ## Popula o cache de comps do meta
	@echo "📥 Populando cache de comps..."
	@mkdir -p $(BACKEND)/cache
	cd $(BACKEND) && $(PYTHON) meta_scraper.py || echo "⚠️ Scraping falhou — fallback será usado"

test: ## Roda o pipeline completo com board simulado
	cd $(BACKEND) && $(PYTHON) server.py --test

run: ## Inicia o servidor (modo local, sem API)
	cd $(BACKEND) && $(PYTHON) server.py

run-openai: ## Inicia o servidor com coaching OpenAI (mais barato)
	cd $(BACKEND) && $(PYTHON) server.py --with-openai

run-claude: ## Inicia o servidor com coaching Claude API
	cd $(BACKEND) && $(PYTHON) server.py --with-claude

run-debug: ## Inicia o servidor com logs detalhados
	cd $(BACKEND) && $(PYTHON) server.py --debug

update-comps: ## Força re-scraping das comps do meta
	cd $(BACKEND) && $(PYTHON) server.py --update-comps

clean: ## Remove cache e arquivos temporários
	rm -f $(BACKEND)/cache/comps_cache.json
	@echo "🗑️  Cache limpo"
