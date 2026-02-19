"""
TFT Coach — Meta Scraper
Busca as melhores comps do meta atual de sites de estatísticas.
Estratégia: tftactics.gg → mobalytics → Claude web search → fallback hardcoded.
Cache de 6 horas para evitar requests desnecessários.
"""

import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger("tft-coach.scraper")

CACHE_DIR = Path(__file__).parent / "cache"
CACHE_FILE = CACHE_DIR / "comps_cache.json"
CACHE_TTL_HOURS = 6

TFTACTICS_URL = "https://tftactics.gg/tierlist/team-comps"
MOBALYTICS_URL = "https://mobalytics.gg/tft/team-comps"

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}


def _normalize_champion_name(raw_name: str) -> str:
    """Remove prefixo TFT{N}_ dos nomes de campeões. Ex: TFT13_Jinx → Jinx"""
    cleaned = re.sub(r"^TFT\d+_", "", raw_name.strip())
    # Também trata nomes com espaços extras ou casing inconsistente
    return cleaned.strip()


def _is_cache_valid() -> bool:
    """Verifica se o cache existe e tem menos de CACHE_TTL_HOURS horas."""
    if not CACHE_FILE.exists():
        return False
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        fetched_at = datetime.fromisoformat(data["fetched_at"])
        if fetched_at.tzinfo is None:
            fetched_at = fetched_at.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        return (now - fetched_at) < timedelta(hours=CACHE_TTL_HOURS)
    except (json.JSONDecodeError, KeyError, ValueError):
        return False


def _load_cache() -> dict | None:
    """Carrega o cache se existir (mesmo expirado, para fallback)."""
    if not CACHE_FILE.exists():
        return None
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, ValueError):
        return None


def _save_cache(comps: list, source: str, tft_set: str = "current") -> dict:
    """Salva comps no cache com timestamp."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_data = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "source": source,
        "set": tft_set,
        "comps": comps,
    }
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache_data, f, indent=2, ensure_ascii=False)
    logger.info("Cache salvo com %d comps (fonte: %s)", len(comps), source)
    return cache_data


def _make_comp(
    name: str,
    tier: str = "A",
    core_units: list | None = None,
    flex_units: list | None = None,
    carry: str = "",
    carry_items: list | None = None,
    good_augments: list | None = None,
    when_to_play: str = "",
    notes: str = "",
) -> dict:
    """Helper para criar um dict de comp padronizado."""
    return {
        "name": name,
        "tier": tier,
        "core_units": core_units or [],
        "flex_units": flex_units or [],
        "carry": carry,
        "carry_items": carry_items or [],
        "good_augments": good_augments or [],
        "when_to_play": when_to_play,
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# Opção A — tftactics.gg
# ---------------------------------------------------------------------------

def scrape_tftactics() -> list[dict]:
    """Scrape de comps da tftactics.gg tier list."""
    logger.info("Tentando scrape de tftactics.gg...")
    resp = requests.get(TFTACTICS_URL, headers=REQUEST_HEADERS, timeout=15)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    comps = []

    # tftactics.gg usa divs com classe que contém "team-comp" para cada comp
    comp_blocks = soup.select(
        ".team-comps-list .team-comp-wrapper, "
        "[class*='TeamCompsPage'] [class*='team-comp'], "
        ".comps-list .comp-wrapper, "
        "[class*='comp-row'], "
        "[class*='TeamComp']"
    )

    if not comp_blocks:
        # Tenta seletor mais genérico
        comp_blocks = soup.find_all("div", class_=re.compile(r"team.?comp", re.I))

    if not comp_blocks:
        logger.warning("tftactics.gg: nenhum bloco de comp encontrado (estrutura pode ter mudado)")
        raise ValueError("Estrutura do tftactics.gg mudou — nenhum bloco de comp encontrado")

    for block in comp_blocks:
        try:
            # Nome da comp
            name_el = block.select_one(
                "[class*='comp-name'], [class*='CompName'], "
                "[class*='team-name'], h3, h4, .name"
            )
            name = name_el.get_text(strip=True) if name_el else None
            if not name:
                continue

            # Tier
            tier = "A"
            tier_el = block.select_one("[class*='tier'], [class*='Tier']")
            if tier_el:
                tier_text = tier_el.get_text(strip=True).upper()
                if tier_text in ("S", "A", "B", "C", "D"):
                    tier = tier_text

            # Unidades — geralmente imagens com alt text ou spans com nome
            unit_elements = block.select(
                "[class*='champion'] img, [class*='Champion'] img, "
                "[class*='unit'] img, .character img, "
                "[class*='champion-name'], [class*='unit-name']"
            )
            units = []
            for uel in unit_elements:
                uname = uel.get("alt") or uel.get_text(strip=True)
                if uname:
                    units.append(_normalize_champion_name(uname))

            if not units:
                continue

            # Items — geralmente no carry
            item_elements = block.select(
                "[class*='item'] img, [class*='Item'] img"
            )
            carry_items = []
            for iel in item_elements:
                iname = iel.get("alt") or ""
                if iname:
                    carry_items.append(iname.strip())

            # Carry é geralmente a primeira unidade destacada ou com items
            carry = units[0] if units else ""

            comp = _make_comp(
                name=name,
                tier=tier,
                core_units=units[:5],
                flex_units=units[5:] if len(units) > 5 else [],
                carry=carry,
                carry_items=carry_items[:3],
            )
            comps.append(comp)
        except Exception as e:
            logger.debug("Erro ao parsear bloco de comp: %s", e)
            continue

    if not comps:
        raise ValueError("tftactics.gg: parsing retornou 0 comps")

    logger.info("tftactics.gg: %d comps extraídas", len(comps))
    return comps


# ---------------------------------------------------------------------------
# Opção B — Mobalytics
# ---------------------------------------------------------------------------

def scrape_mobalytics() -> list[dict]:
    """Scrape de comps da mobalytics.gg."""
    logger.info("Tentando scrape de mobalytics.gg...")
    resp = requests.get(MOBALYTICS_URL, headers=REQUEST_HEADERS, timeout=15)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    comps = []

    comp_blocks = soup.select(
        "[class*='comp-top'], [class*='TeamComp'], "
        "[class*='team-comp'], [class*='comp-row'], "
        "[class*='CompsListItem']"
    )

    if not comp_blocks:
        comp_blocks = soup.find_all("div", class_=re.compile(r"comp", re.I))

    if not comp_blocks:
        logger.warning("mobalytics.gg: nenhum bloco de comp encontrado")
        raise ValueError("Estrutura do mobalytics.gg mudou")

    for block in comp_blocks:
        try:
            name_el = block.select_one(
                "[class*='comp-name'], [class*='CompName'], "
                "[class*='name'], h3, h4"
            )
            name = name_el.get_text(strip=True) if name_el else None
            if not name:
                continue

            tier = "A"
            tier_el = block.select_one("[class*='tier'], [class*='Tier'], [class*='rating']")
            if tier_el:
                tier_text = tier_el.get_text(strip=True).upper()
                if tier_text in ("S", "A", "B", "C", "D"):
                    tier = tier_text

            unit_elements = block.select(
                "[class*='champion'] img, [class*='Champion'] img, "
                "[class*='unit'] img, [class*='character'] img"
            )
            units = []
            for uel in unit_elements:
                uname = uel.get("alt") or uel.get_text(strip=True)
                if uname:
                    units.append(_normalize_champion_name(uname))

            if not units:
                continue

            item_elements = block.select("[class*='item'] img, [class*='Item'] img")
            carry_items = [
                iel.get("alt", "").strip()
                for iel in item_elements
                if iel.get("alt")
            ][:3]

            carry = units[0] if units else ""

            comp = _make_comp(
                name=name,
                tier=tier,
                core_units=units[:5],
                flex_units=units[5:] if len(units) > 5 else [],
                carry=carry,
                carry_items=carry_items,
            )
            comps.append(comp)
        except Exception as e:
            logger.debug("Erro ao parsear bloco (mobalytics): %s", e)
            continue

    if not comps:
        raise ValueError("mobalytics.gg: parsing retornou 0 comps")

    logger.info("mobalytics.gg: %d comps extraídas", len(comps))
    return comps


# ---------------------------------------------------------------------------
# Opção C — Fallback com Claude API + web_search
# ---------------------------------------------------------------------------

def scrape_claude_websearch() -> list[dict]:
    """Usa a Claude API com web_search tool para buscar comps do meta."""
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY não configurada — fallback Claude indisponível")

    logger.info("Usando Claude web_search para buscar comps do meta...")

    import anthropic

    client = anthropic.Anthropic(api_key=api_key)

    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=4096,
        tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": 5}],
        messages=[
            {
                "role": "user",
                "content": (
                    "Liste as 10 melhores comps do TFT (Teamfight Tactics) do set atual "
                    "com: nome, tier (S/A/B), unidades core (5 principais), carry principal, "
                    "e itens BIS do carry (3 itens). "
                    "Responda APENAS com um JSON array válido, sem markdown, sem explicações. "
                    "Cada objeto deve ter: name, tier, core_units (array), carry (string), "
                    "carry_items (array de strings)."
                ),
            }
        ],
    )

    # Extrair texto da resposta
    text_content = ""
    for block in response.content:
        if block.type == "text":
            text_content += block.text

    # Tentar parsear JSON da resposta
    # Remove possível markdown code block
    json_text = text_content.strip()
    json_text = re.sub(r"^```(?:json)?\s*", "", json_text)
    json_text = re.sub(r"\s*```$", "", json_text)

    raw_comps = json.loads(json_text)

    comps = []
    for rc in raw_comps:
        comp = _make_comp(
            name=rc.get("name", "Unknown"),
            tier=rc.get("tier", "A"),
            core_units=[_normalize_champion_name(u) for u in rc.get("core_units", [])],
            carry=_normalize_champion_name(rc.get("carry", "")),
            carry_items=rc.get("carry_items", []),
        )
        comps.append(comp)

    if not comps:
        raise ValueError("Claude web_search retornou 0 comps")

    logger.info("Claude web_search: %d comps obtidas", len(comps))
    return comps


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------

def get_meta_comps(force_refresh: bool = False, debug: bool = False) -> dict:
    """
    Retorna as comps do meta atual.
    Tenta: cache → tftactics.gg → mobalytics → Claude web_search → fallback hardcoded.

    Args:
        force_refresh: Ignora o cache e força re-scraping
        debug: Ativa logs detalhados

    Returns:
        dict com keys: fetched_at, source, set, comps
    """
    if debug:
        logging.basicConfig(level=logging.DEBUG)
    else:
        logging.basicConfig(level=logging.INFO)

    # 1. Tenta cache (a menos que force_refresh)
    if not force_refresh and _is_cache_valid():
        cached = _load_cache()
        if cached and cached.get("comps"):
            logger.info(
                "Usando cache (%d comps, fonte: %s)",
                len(cached["comps"]),
                cached.get("source", "?"),
            )
            return cached

    # 2. Tenta scrapers em ordem
    scrapers = [
        ("tftactics.gg", scrape_tftactics),
        ("mobalytics.gg", scrape_mobalytics),
        ("claude-websearch", scrape_claude_websearch),
    ]

    for source_name, scraper_fn in scrapers:
        try:
            comps = scraper_fn()
            if comps:
                return _save_cache(comps, source_name)
        except Exception as e:
            logger.warning("Falha no scraper %s: %s", source_name, e)
            continue

    # 3. Tenta cache antigo (mesmo expirado)
    old_cache = _load_cache()
    if old_cache and old_cache.get("comps"):
        logger.warning(
            "Todos os scrapers falharam — usando cache antigo (%d comps)",
            len(old_cache["comps"]),
        )
        return old_cache

    # 4. Fallback hardcoded
    logger.warning("Todos os scrapers falharam e sem cache — usando fallback hardcoded")
    from comps.fallback_comps import FALLBACK_COMPS

    return _save_cache(FALLBACK_COMPS, "fallback-hardcoded")


def get_cache_expiry() -> str | None:
    """Retorna quando o cache expira, formatado para exibição."""
    if not CACHE_FILE.exists():
        return None
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        fetched_at = datetime.fromisoformat(data["fetched_at"])
        if fetched_at.tzinfo is None:
            fetched_at = fetched_at.replace(tzinfo=timezone.utc)
        expiry = fetched_at + timedelta(hours=CACHE_TTL_HOURS)
        return expiry.strftime("%d/%m/%Y %H:%M")
    except (json.JSONDecodeError, KeyError, ValueError):
        return None


if __name__ == "__main__":
    import sys

    force = "--force" in sys.argv
    debug = "--debug" in sys.argv
    result = get_meta_comps(force_refresh=force, debug=debug)
    print(f"\nFonte: {result.get('source', '?')}")
    print(f"Comps: {len(result.get('comps', []))}")
    for comp in result.get("comps", []):
        print(f"  [{comp['tier']}] {comp['name']} — carry: {comp['carry']}")
        print(f"      Core: {', '.join(comp['core_units'])}")
