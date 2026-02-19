"""
TFT Coach — Analyzer
Calcula qual comp do meta o jogador mais se aproxima baseado no board atual.
"""

import re
import logging

logger = logging.getLogger("tft-coach.analyzer")


def normalize_name(raw_name: str) -> str:
    """
    Normaliza nome de campeão removendo prefixo TFT{N}_.
    Ex: TFT13_Jinx → Jinx, TFT16_Caitlyn → Caitlyn
    """
    cleaned = re.sub(r"^TFT\d+_", "", raw_name.strip())
    return cleaned.strip()


def parse_board_from_event(event_data: dict) -> dict:
    """
    Extrai informações do board a partir do evento do Overwolf.

    Args:
        event_data: JSON recebido do Overwolf via HTTP

    Returns:
        dict com keys: units (list of dicts), items (list), carousel (list)
    """
    board = {
        "units": [],
        "items": [],
        "carousel": [],
    }

    # Unidades no tabuleiro (do match_info.local_player_damage)
    raw_units = event_data.get("units", [])
    if isinstance(raw_units, str):
        import json
        try:
            raw_units = json.loads(raw_units)
        except (json.JSONDecodeError, TypeError):
            raw_units = []

    for unit in raw_units:
        if isinstance(unit, dict):
            board["units"].append({
                "name": normalize_name(unit.get("name", "")),
                "level": unit.get("level", 1),
                "damage": unit.get("damage", 0),
            })
        elif isinstance(unit, str):
            board["units"].append({
                "name": normalize_name(unit),
                "level": 1,
                "damage": 0,
            })

    # Items disponíveis (do match_info.item_select)
    raw_items = event_data.get("items", [])
    if isinstance(raw_items, str):
        import json
        try:
            raw_items = json.loads(raw_items)
        except (json.JSONDecodeError, TypeError):
            raw_items = []
    board["items"] = raw_items if isinstance(raw_items, list) else []

    # Carrossel (do carousel.carousel_pieces)
    raw_carousel = event_data.get("carousel", [])
    if isinstance(raw_carousel, str):
        import json
        try:
            raw_carousel = json.loads(raw_carousel)
        except (json.JSONDecodeError, TypeError):
            raw_carousel = []
    board["carousel"] = raw_carousel if isinstance(raw_carousel, list) else []

    return board


def score_comp(board_units: list[str], comp: dict) -> dict:
    """
    Calcula o score de match entre as unidades do jogador e uma comp do meta.

    Score = (core_matches / total_core * 80) + (flex_matches / total_flex * 20)

    Args:
        board_units: Lista de nomes normalizados das unidades no board
        comp: Dict de uma comp do meta

    Returns:
        dict com score, matched_units, missing_units, etc.
    """
    board_set = {u.lower() for u in board_units}

    core_units = comp.get("core_units", [])
    flex_units = comp.get("flex_units", [])

    # Match core units
    core_matched = [u for u in core_units if u.lower() in board_set]
    core_missing = [u for u in core_units if u.lower() not in board_set]

    # Match flex units
    flex_matched = [u for u in flex_units if u.lower() in board_set]
    flex_missing = [u for u in flex_units if u.lower() not in board_set]

    # Score calculation
    core_score = 0.0
    if core_units:
        core_score = (len(core_matched) / len(core_units)) * 80

    flex_score = 0.0
    if flex_units:
        flex_score = (len(flex_matched) / len(flex_units)) * 20

    total_score = round(core_score + flex_score)

    return {
        "comp_name": comp.get("name", "Unknown"),
        "tier": comp.get("tier", "?"),
        "score": total_score,
        "core_matched": core_matched,
        "core_missing": core_missing,
        "flex_matched": flex_matched,
        "flex_missing": flex_missing,
        "carry": comp.get("carry", ""),
        "carry_items": comp.get("carry_items", []),
        "good_augments": comp.get("good_augments", []),
        "when_to_play": comp.get("when_to_play", ""),
        "notes": comp.get("notes", ""),
    }


def analyze_board(board: dict, meta_comps: list[dict], top_n: int = 3) -> list[dict]:
    """
    Analisa o board atual contra todas as comps do meta e retorna as top N.

    Args:
        board: dict com units, items, carousel (output de parse_board_from_event)
        meta_comps: Lista de comps do meta
        top_n: Quantas comps retornar

    Returns:
        Lista das top N comps com scores, ordenada por score decrescente
    """
    if not board.get("units"):
        logger.warning("Board vazio — sem unidades para analisar")
        return []

    board_unit_names = [u["name"] for u in board["units"] if u.get("name")]

    if not board_unit_names:
        return []

    results = []
    for comp in meta_comps:
        result = score_comp(board_unit_names, comp)
        results.append(result)

    # Ordena por score decrescente, depois por tier (S > A > B)
    tier_order = {"S": 0, "A": 1, "B": 2, "C": 3, "D": 4}
    results.sort(key=lambda r: (-r["score"], tier_order.get(r["tier"], 5)))

    top_results = results[:top_n]

    logger.info(
        "Análise: %d unidades no board, top comp = %s (score: %d)",
        len(board_unit_names),
        top_results[0]["comp_name"] if top_results else "N/A",
        top_results[0]["score"] if top_results else 0,
    )

    return top_results


def format_analysis_for_claude(board: dict, top_comps: list[dict]) -> str:
    """
    Formata a análise em texto para enviar como contexto ao Claude.

    Args:
        board: Estado do board
        top_comps: Resultado de analyze_board()

    Returns:
        String formatada com o contexto
    """
    lines = []

    # Board atual
    lines.append("== BOARD ATUAL ==")
    for unit in board.get("units", []):
        star = "★" * unit.get("level", 1)
        lines.append(f"  {unit['name']} {star}")

    # Items disponíveis
    if board.get("items"):
        lines.append("\n== ITEMS DISPONÍVEIS ==")
        for item in board["items"]:
            lines.append(f"  {item}")

    # Carrossel
    if board.get("carousel"):
        lines.append("\n== CARROSSEL ==")
        for piece in board["carousel"]:
            if isinstance(piece, dict):
                lines.append(f"  {piece.get('name', '?')} + {piece.get('item', '?')}")
            else:
                lines.append(f"  {piece}")

    # Top comps
    lines.append("\n== ANÁLISE DE COMPS ==")
    for i, comp in enumerate(top_comps, 1):
        lines.append(f"\n  #{i} {comp['comp_name']} [Tier {comp['tier']}] — Score: {comp['score']}/100")
        if comp["core_matched"]:
            lines.append(f"     Já tem: {', '.join(comp['core_matched'])}")
        if comp["core_missing"]:
            lines.append(f"     Falta (core): {', '.join(comp['core_missing'])}")
        if comp["flex_missing"]:
            lines.append(f"     Falta (flex): {', '.join(comp['flex_missing'])}")
        if comp["carry"]:
            lines.append(f"     Carry: {comp['carry']}")
        if comp["carry_items"]:
            lines.append(f"     Items BIS: {', '.join(comp['carry_items'])}")
        if comp["notes"]:
            lines.append(f"     Nota: {comp['notes']}")

    return "\n".join(lines)
