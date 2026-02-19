"""
TFT Coach — Servidor Flask
Orquestra scraping, análise e coaching no terminal.

Modos de coaching:
  - Padrão: análise local (sem custo) — exibe comp alvo, o que comprar/vender, items
  - --with-openai: usa OpenAI API para coaching detalhado (requer OPENAI_API_KEY)
  - --with-claude: usa Claude API para coaching detalhado (requer ANTHROPIC_API_KEY)

Uso:
    python server.py                 # Modo normal (análise local, sem API)
    python server.py --with-openai   # Coaching via OpenAI (mais barato)
    python server.py --with-claude   # Coaching via Claude API
    python server.py --test          # Simula um game state para testar o pipeline
    python server.py --update-comps  # Força re-scraping das comps
    python server.py --debug         # Ativa logs detalhados
"""

import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime

from flask import Flask, request, jsonify

from analyzer import parse_board_from_event, analyze_board, format_analysis_for_claude
from meta_scraper import get_meta_comps, get_cache_expiry

# ---------------------------------------------------------------------------
# Configuração
# ---------------------------------------------------------------------------

THROTTLE_SECONDS = 15

# Claude
CLAUDE_MODEL = "claude-sonnet-4-20250514"
CLAUDE_MAX_TOKENS = 500

# OpenAI
OPENAI_MODEL = "gpt-4o-mini"
OPENAI_MAX_TOKENS = 500

COACH_SYSTEM_PROMPT = (
    "Você é um coach especialista em Teamfight Tactics. "
    "Analise o estado atual e dê conselhos DIRETOS em português BR. "
    "Seja conciso (máximo 6 linhas). Formato obrigatório:\n"
    "🎯 Comp alvo: [nome]\n"
    "✅ Agora: [o que fazer imediatamente]\n"
    "⚠️ Alerta: [se tiver erro claro no board — opcional]\n"
    "💡 Dica: [posicionamento ou item específico]\n\n"
    "NÃO comente sobre augments específicos a menos que tenha certeza absoluta. "
    "Foque em unidades, items e posicionamento."
)

# ---------------------------------------------------------------------------
# Estado global
# ---------------------------------------------------------------------------

app = Flask(__name__)
logger = logging.getLogger("tft-coach.server")

_last_board_hash: str | None = None
_last_process_time: float = 0
_meta_comps: list[dict] = []
_debug_mode: bool = False
_ai_provider: str = "local"  # "local", "openai", "claude"


def _board_hash(event_data: dict) -> str:
    """Gera um hash simples do board para detectar mudanças."""
    units = event_data.get("units", [])
    if isinstance(units, str):
        return units
    try:
        return json.dumps(units, sort_keys=True)
    except (TypeError, ValueError):
        return str(units)


def _should_process(event_data: dict) -> bool:
    """Verifica se devemos processar este evento (throttle + mudança)."""
    global _last_board_hash, _last_process_time

    current_hash = _board_hash(event_data)
    now = time.time()

    # Board não mudou
    if current_hash == _last_board_hash:
        if _debug_mode:
            logger.debug("Board não mudou — ignorando")
        return False

    # Throttle: menos de 15 segundos desde última análise
    if (now - _last_process_time) < THROTTLE_SECONDS:
        if _debug_mode:
            logger.debug(
                "Throttle: %.1fs desde última análise (mínimo: %ds)",
                now - _last_process_time,
                THROTTLE_SECONDS,
            )
        return False

    _last_board_hash = current_hash
    _last_process_time = now
    return True


# ---------------------------------------------------------------------------
# Coaching local (sem API)
# ---------------------------------------------------------------------------

def _generate_local_coaching(board: dict, top_comps: list[dict]) -> str:
    """
    Gera coaching baseado na análise local, sem precisar de API.
    Lógica determinística baseada nas comps do meta.
    """
    if not top_comps:
        return "  ⏳ Sem dados suficientes para coaching."

    best = top_comps[0]
    lines = []

    # Comp alvo
    lines.append(f"🎯 Comp alvo: {best['comp_name']} [Tier {best['tier']}] (score: {best['score']}/100)")

    # O que fazer agora
    if best["core_missing"]:
        missing_str = ", ".join(best["core_missing"][:3])
        lines.append(f"✅ Agora: Procure {missing_str} para completar a comp")
    else:
        lines.append(f"✅ Agora: Core completo! Busque upgrades de estrela e itens BIS")

    # Alertas — unidades no board que não pertencem à top comp
    board_names = {u["name"].lower() for u in board.get("units", [])}
    top_comp_names = {u.lower() for u in best.get("core_matched", []) + best.get("flex_matched", [])}
    wasted = board_names - top_comp_names
    if wasted:
        wasted_display = ", ".join(w.title() for w in list(wasted)[:2])
        lines.append(f"⚠️ Alerta: {wasted_display} não encaixa na comp — considere vender")

    # Dica de items
    if best.get("carry_items"):
        carry = best.get("carry", "carry")
        items_str = ", ".join(best["carry_items"][:3])
        lines.append(f"💡 Dica: Itens BIS para {carry}: {items_str}")

    # Alternativa
    if len(top_comps) > 1:
        alt = top_comps[1]
        lines.append(f"   Alternativa: {alt['comp_name']} [Tier {alt['tier']}] (score: {alt['score']}/100)")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Coaching via OpenAI API
# ---------------------------------------------------------------------------

def _call_openai_streaming(context: str) -> str:
    """Chama OpenAI API com streaming para gerar coaching."""
    try:
        from openai import OpenAI, APIError
    except ImportError:
        return "[ERRO] Pacote 'openai' não instalado. Instale com: pip install openai"

    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        return "[ERRO] OPENAI_API_KEY não configurada. Configure com: export OPENAI_API_KEY=sk-..."

    client = OpenAI(api_key=api_key)

    try:
        full_response = ""
        stream = client.chat.completions.create(
            model=OPENAI_MODEL,
            max_tokens=OPENAI_MAX_TOKENS,
            stream=True,
            messages=[
                {"role": "system", "content": COACH_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "Analise este estado de jogo e me dê coaching:\n\n"
                        f"{context}"
                    ),
                },
            ],
        )
        for chunk in stream:
            delta = chunk.choices[0].delta if chunk.choices else None
            if delta and delta.content:
                print(delta.content, end="", flush=True)
                full_response += delta.content

        print()  # Nova linha após streaming
        return full_response

    except APIError as e:
        error_msg = f"[ERRO OpenAI API] {e}"
        logger.error(error_msg)
        return error_msg


# ---------------------------------------------------------------------------
# Coaching via Claude API
# ---------------------------------------------------------------------------

def _call_claude_streaming(context: str) -> str:
    """Chama Claude API com streaming para gerar coaching."""
    try:
        import anthropic
    except ImportError:
        return "[ERRO] Pacote 'anthropic' não instalado. Instale com: pip install anthropic"

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        return "[ERRO] ANTHROPIC_API_KEY não configurada. Configure com: export ANTHROPIC_API_KEY=sk-ant-..."

    client = anthropic.Anthropic(api_key=api_key)

    try:
        full_response = ""
        with client.messages.stream(
            model=CLAUDE_MODEL,
            max_tokens=CLAUDE_MAX_TOKENS,
            system=COACH_SYSTEM_PROMPT,
            messages=[
                {
                    "role": "user",
                    "content": (
                        "Analise este estado de jogo e me dê coaching:\n\n"
                        f"{context}"
                    ),
                }
            ],
        ) as stream:
            for text in stream.text_stream:
                print(text, end="", flush=True)
                full_response += text

        print()  # Nova linha após streaming
        return full_response

    except anthropic.APIError as e:
        error_msg = f"[ERRO Claude API] {e}"
        logger.error(error_msg)
        return error_msg


# ---------------------------------------------------------------------------
# Pipeline principal
# ---------------------------------------------------------------------------

def _get_ai_coaching(context: str) -> str:
    """Chama o provider de AI configurado."""
    if _ai_provider == "openai":
        return _call_openai_streaming(context)
    elif _ai_provider == "claude":
        return _call_claude_streaming(context)
    return ""


def _process_event(event_data: dict) -> dict:
    """Pipeline completo: parse → analyze → coaching (local ou AI)."""
    # 1. Parse board
    board = parse_board_from_event(event_data)
    unit_count = len(board.get("units", []))

    timestamp = datetime.now().strftime("%H:%M:%S")
    print(f"\n{'─' * 46}")
    print(f"  🔄 [{timestamp}] Board atualizado ({unit_count} unidades)")
    print()

    if not board.get("units"):
        print("  ⏳ Board vazio — aguardando unidades...")
        return {"status": "empty_board"}

    # 2. Analyze
    top_comps = analyze_board(board, _meta_comps, top_n=3)

    if not top_comps:
        print("  ⏳ Sem match com comps do meta...")
        return {"status": "no_match"}

    # 3. Format context
    context = format_analysis_for_claude(board, top_comps)

    if _debug_mode:
        print("  [DEBUG] Contexto completo:")
        for line in context.split("\n"):
            print(f"    {line}")
        print()

    # 4. Coaching
    print("  💬 TFT Coach diz:\n")

    if _ai_provider != "local":
        coaching = _get_ai_coaching(context)
    else:
        coaching = _generate_local_coaching(board, top_comps)
        print(coaching)

    return {
        "status": "ok",
        "top_comp": top_comps[0]["comp_name"],
        "score": top_comps[0]["score"],
        "coaching": coaching,
        "context": context,
    }


# ---------------------------------------------------------------------------
# Flask routes
# ---------------------------------------------------------------------------

@app.route("/game-event", methods=["POST"])
def game_event():
    """Recebe eventos do Overwolf."""
    try:
        event_data = request.get_json(force=True, silent=True)
        if not event_data:
            return jsonify({"error": "JSON inválido"}), 400

        event_type = event_data.get("event", "board_update")

        if _debug_mode:
            logger.debug("Evento recebido: %s", event_type)

        # Match start/end
        if event_type == "match_start":
            print(f"\n  🎮 Partida iniciada!")
            return jsonify({"status": "ok"})
        elif event_type == "match_end":
            print(f"\n  🏁 Partida finalizada!")
            return jsonify({"status": "ok"})

        # Board update — throttle
        if not _should_process(event_data):
            return jsonify({"status": "throttled"})

        result = _process_event(event_data)
        return jsonify(result)

    except Exception as e:
        logger.error("Erro processando evento: %s", e, exc_info=_debug_mode)
        return jsonify({"error": str(e)}), 500


@app.route("/health", methods=["GET"])
def health():
    """Health check endpoint."""
    return jsonify({
        "status": "ok",
        "comps_loaded": len(_meta_comps),
        "cache_expiry": get_cache_expiry(),
        "mode": _ai_provider,
    })


# ---------------------------------------------------------------------------
# Test mode
# ---------------------------------------------------------------------------

FAKE_GAME_STATE = {
    "event": "board_update",
    "units": [
        {"name": "TFT13_Jinx", "level": 2, "damage": 1500},
        {"name": "TFT13_Ekko", "level": 1, "damage": 800},
        {"name": "TFT13_Vi", "level": 2, "damage": 600},
        {"name": "TFT13_Warwick", "level": 1, "damage": 400},
        {"name": "TFT13_Silco", "level": 1, "damage": 300},
        {"name": "TFT13_Zyra", "level": 1, "damage": 200},
    ],
    "items": ["B.F. Sword", "Recurve Bow", "Chain Vest"],
    "carousel": [
        {"name": "Ambessa", "item": "Needlessly Large Rod"},
        {"name": "Caitlyn", "item": "B.F. Sword"},
    ],
}


def run_test_mode():
    """Simula um game state e roda o pipeline completo."""
    print("\n  🧪 Modo de teste — simulando game state...")
    print()

    # Force throttle reset
    global _last_board_hash, _last_process_time
    _last_board_hash = None
    _last_process_time = 0

    result = _process_event(FAKE_GAME_STATE)

    print(f"\n{'─' * 46}")
    print(f"  ✅ Teste completo — resultado: {result.get('status')}")
    if result.get("top_comp"):
        print(f"  🎯 Top comp: {result['top_comp']} (score: {result.get('score', '?')})")
    print()


# ---------------------------------------------------------------------------
# Startup
# ---------------------------------------------------------------------------

def _print_banner(comps_count: int, source: str):
    """Exibe o banner de inicialização."""
    cache_expiry = get_cache_expiry() or "N/A"
    mode_labels = {
        "local": "Local (sem API — grátis)",
        "openai": f"OpenAI ({OPENAI_MODEL})",
        "claude": f"Claude ({CLAUDE_MODEL})",
    }
    mode = mode_labels.get(_ai_provider, _ai_provider)
    print(f"\n{'═' * 46}")
    print(f"  🏆 TFT COACH — Servidor iniciado na porta 5000")
    print(f"  📊 Comps carregadas: {comps_count} comps do meta (fonte: {source})")
    print(f"  🤖 Modo coaching: {mode}")
    print(f"  ⏰ Cache válido até: {cache_expiry}")
    print(f"{'═' * 46}")
    print(f"  Aguardando conexão do Overwolf...")
    print()


def main():
    global _meta_comps, _debug_mode, _ai_provider

    parser = argparse.ArgumentParser(description="TFT Coach — Servidor de coaching em tempo real")
    parser.add_argument("--test", action="store_true", help="Rodar em modo de teste com board simulado")
    parser.add_argument("--update-comps", action="store_true", help="Forçar re-scraping das comps")

    ai_group = parser.add_mutually_exclusive_group()
    ai_group.add_argument("--with-openai", action="store_true", help="Usar OpenAI API para coaching (requer OPENAI_API_KEY)")
    ai_group.add_argument("--with-claude", action="store_true", help="Usar Claude API para coaching (requer ANTHROPIC_API_KEY)")

    parser.add_argument("--openai-model", default=OPENAI_MODEL, help=f"Modelo OpenAI (padrão: {OPENAI_MODEL})")
    parser.add_argument("--debug", action="store_true", help="Ativar logs detalhados")
    parser.add_argument("--port", type=int, default=5000, help="Porta do servidor (padrão: 5000)")
    args = parser.parse_args()

    _debug_mode = args.debug

    # Configura modelo OpenAI se especificado
    global OPENAI_MODEL
    OPENAI_MODEL = args.openai_model

    if _debug_mode:
        logging.basicConfig(
            level=logging.DEBUG,
            format="[%(levelname)s] %(name)s: %(message)s",
        )
    else:
        logging.basicConfig(
            level=logging.WARNING,
            format="[%(levelname)s] %(message)s",
        )

    # Determinar provider de AI
    if args.with_openai:
        if not os.environ.get("OPENAI_API_KEY"):
            print("\n  ⚠️  --with-openai ativado mas OPENAI_API_KEY não encontrada!")
            print("  Configure com: export OPENAI_API_KEY=sk-...")
            print("  Caindo para modo local.\n")
            _ai_provider = "local"
        else:
            _ai_provider = "openai"
    elif args.with_claude:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            print("\n  ⚠️  --with-claude ativado mas ANTHROPIC_API_KEY não encontrada!")
            print("  Configure com: export ANTHROPIC_API_KEY=sk-ant-...")
            print("  Caindo para modo local.\n")
            _ai_provider = "local"
        else:
            _ai_provider = "claude"
    else:
        _ai_provider = "local"

    # Carregar comps do meta
    print("\n  📥 Carregando comps do meta...")
    meta_data = get_meta_comps(
        force_refresh=args.update_comps,
        debug=args.debug,
    )
    _meta_comps = meta_data.get("comps", [])
    source = meta_data.get("source", "?")

    if not _meta_comps:
        print("  ❌ Erro: nenhuma comp carregada! Verifique sua conexão.")
        sys.exit(1)

    # Modo de teste
    if args.test:
        _print_banner(len(_meta_comps), source)
        run_test_mode()
        return

    # Modo normal — servidor Flask
    _print_banner(len(_meta_comps), source)
    app.run(host="127.0.0.1", port=args.port, debug=False)


if __name__ == "__main__":
    main()
