# TFT Coach

Sistema de coaching em tempo real para Teamfight Tactics. Monitora sua partida via Overwolf, analisa seu board contra as melhores comps do meta e exibe dicas no terminal.

## Arquitetura

```
[TFT rodando] → [Overwolf App captura eventos] → [Python recebe via HTTP]
→ [Scraper busca comps do meta] → [Analyzer calcula melhor comp] → [Dicas no terminal]
```

## Setup rápido

```bash
make setup
```

Ou manualmente:

```bash
pip3 install -r python-backend/requirements.txt
cd python-backend && python3 meta_scraper.py  # popula cache
```

## Uso

```bash
# Modo padrão (análise local, sem custo)
make run

# Testar com board simulado
make test

# Com coaching via OpenAI (mais barato)
export OPENAI_API_KEY=sk-...
make run-openai

# Com coaching via Claude API
export ANTHROPIC_API_KEY=sk-ant-...
make run-claude

# Forçar atualização das comps do meta
make update-comps
```

## Modos de coaching

| Modo | Comando | Custo | Descrição |
|------|---------|-------|-----------|
| Local | `make run` | Grátis | Analyzer identifica comp alvo, o que comprar/vender, items BIS |
| OpenAI | `make run-openai` | ~centavos/partida | gpt-4o-mini gera coaching detalhado com streaming |
| Claude | `make run-claude` | ~centavos/partida | Claude gera coaching detalhado com streaming |

## Overwolf App

1. Abra o Overwolf Developer Tools
2. Carregue a pasta `overwolf-app/` como unpacked extension
3. Inicie o TFT — o app detecta automaticamente

## Estrutura

```
tft-coach/
├── overwolf-app/           # App Overwolf (JS)
│   ├── manifest.json
│   ├── background.html
│   └── background.js
│
├── python-backend/          # Servidor + lógica (Python)
│   ├── server.py            # Flask server principal
│   ├── analyzer.py          # Motor de scoring de comps
│   ├── meta_scraper.py      # Scraper de comps do meta + cache
│   ├── requirements.txt
│   ├── cache/               # Cache de comps (auto-gerado)
│   └── comps/
│       └── fallback_comps.py  # Comps hardcoded (fallback)
│
├── Makefile
└── README.md
```

## Flags do servidor

```
python server.py [opções]

--test           Simula board fake e roda pipeline completo
--with-openai    Coaching via OpenAI API (requer OPENAI_API_KEY)
--with-claude    Coaching via Claude API (requer ANTHROPIC_API_KEY)
--openai-model   Modelo OpenAI (padrão: gpt-4o-mini)
--update-comps   Força re-scraping das comps ignorando cache
--debug          Ativa logs detalhados
--port N         Porta do servidor (padrão: 5000)
```

## Requisitos

- **Windows** — Overwolf é exclusivo Windows (captura de eventos do jogo)
- **Python 3.10+**
- **Overwolf** instalado com Developer Mode ativo
- **OPENAI_API_KEY** ou **ANTHROPIC_API_KEY** — opcional, modo local funciona sem API
