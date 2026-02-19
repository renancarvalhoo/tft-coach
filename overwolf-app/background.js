/**
 * TFT Coach — Overwolf Background App
 * Captura eventos do TFT via Game Events Provider e envia para o servidor Python.
 *
 * Game ID do TFT: 21570
 * Features: match_info, carousel
 */

const TFT_GAME_ID = 21570;
const SERVER_URL = "http://localhost:5000/game-event";
const REQUIRED_FEATURES = ["match_info", "carousel"];
const FEATURE_RETRY_INTERVAL = 3000;
const FEATURE_MAX_RETRIES = 20;

// ---------------------------------------------------------------------------
// Estado
// ---------------------------------------------------------------------------

let _gameRunning = false;
let _featuresSet = false;
let _lastBoardState = null;

// ---------------------------------------------------------------------------
// HTTP — envia eventos para o servidor Python
// ---------------------------------------------------------------------------

function sendToServer(payload) {
  fetch(SERVER_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  }).catch(function () {
    // Servidor pode não estar rodando — silencioso
  });
}

// ---------------------------------------------------------------------------
// Parser de eventos do TFT
// ---------------------------------------------------------------------------

function parseUnitsFromDamage(damageData) {
  /**
   * match_info.local_player_damage vem como JSON string com info das unidades.
   * Extraímos name, level e damage de cada uma.
   */
  if (!damageData) return [];

  var data = damageData;
  if (typeof data === "string") {
    try {
      data = JSON.parse(data);
    } catch (e) {
      return [];
    }
  }

  if (!Array.isArray(data) && typeof data === "object") {
    // Pode vir como objeto com keys numéricas
    data = Object.values(data);
  }

  if (!Array.isArray(data)) return [];

  var units = [];
  for (var i = 0; i < data.length; i++) {
    var entry = data[i];
    if (typeof entry === "string") {
      try {
        entry = JSON.parse(entry);
      } catch (e) {
        continue;
      }
    }
    if (entry && entry.name) {
      units.push({
        name: entry.name || "",
        level: entry.level || entry.star_level || 1,
        damage: entry.damage || 0,
      });
    }
  }
  return units;
}

function parseCarousel(carouselData) {
  if (!carouselData) return [];

  var data = carouselData;
  if (typeof data === "string") {
    try {
      data = JSON.parse(data);
    } catch (e) {
      return [];
    }
  }

  if (!Array.isArray(data)) {
    data = Object.values(data);
  }

  var pieces = [];
  for (var i = 0; i < data.length; i++) {
    var piece = data[i];
    if (typeof piece === "string") {
      try {
        piece = JSON.parse(piece);
      } catch (e) {
        continue;
      }
    }
    if (piece) {
      pieces.push({
        name: piece.name || piece.champion || "",
        item: piece.item || "",
      });
    }
  }
  return pieces;
}

function parseItems(itemData) {
  if (!itemData) return [];

  var data = itemData;
  if (typeof data === "string") {
    try {
      data = JSON.parse(data);
    } catch (e) {
      return [];
    }
  }

  if (Array.isArray(data)) return data;
  if (typeof data === "object") return Object.values(data);
  return [];
}

// ---------------------------------------------------------------------------
// Envio de board state
// ---------------------------------------------------------------------------

function sendBoardUpdate(units, items, carousel) {
  var payload = {
    event: "board_update",
    units: units || [],
    items: items || [],
    carousel: carousel || [],
    timestamp: Date.now(),
  };

  // Evita enviar se o board não mudou
  var boardHash = JSON.stringify(payload.units);
  if (boardHash === _lastBoardState) return;
  _lastBoardState = boardHash;

  sendToServer(payload);
}

// ---------------------------------------------------------------------------
// Game Events Provider — setup e listeners
// ---------------------------------------------------------------------------

function setFeatures(retryCount) {
  if (typeof retryCount === "undefined") retryCount = 0;

  overwolf.games.events.setRequiredFeatures(REQUIRED_FEATURES, function (info) {
    if (info.success) {
      _featuresSet = true;
      console.log("[TFT Coach] Features registradas:", REQUIRED_FEATURES);

      // Se a partida já está em andamento, pega o estado atual
      getInitialState();
    } else {
      console.warn(
        "[TFT Coach] Falha ao registrar features (tentativa " +
          (retryCount + 1) +
          "/" +
          FEATURE_MAX_RETRIES +
          "):",
        info
      );
      if (retryCount < FEATURE_MAX_RETRIES) {
        setTimeout(function () {
          setFeatures(retryCount + 1);
        }, FEATURE_RETRY_INTERVAL);
      }
    }
  });
}

function getInitialState() {
  /**
   * Se o app foi aberto com uma partida já em andamento,
   * busca o estado atual via getInfo().
   */
  overwolf.games.events.getInfo(function (info) {
    if (!info || !info.res) return;

    var matchInfo = info.res.match_info || {};
    var carousel = info.res.carousel || {};

    var units = parseUnitsFromDamage(matchInfo.local_player_damage);
    var items = parseItems(matchInfo.item_select);
    var carouselPieces = parseCarousel(carousel.carousel_pieces);

    if (units.length > 0) {
      sendBoardUpdate(units, items, carouselPieces);
    }
  });
}

// ---------------------------------------------------------------------------
// Event handlers
// ---------------------------------------------------------------------------

function onInfoUpdate(info) {
  if (!info || !info.info) return;

  // match_info updates
  if (info.info.match_info) {
    var matchInfo = info.info.match_info;

    // Board/unidades atualizadas
    if (matchInfo.local_player_damage) {
      var units = parseUnitsFromDamage(matchInfo.local_player_damage);
      if (units.length > 0) {
        // Busca items e carousel atuais via getInfo para contexto completo
        overwolf.games.events.getInfo(function (fullInfo) {
          var items = [];
          var carousel = [];
          if (fullInfo && fullInfo.res) {
            items = parseItems(
              (fullInfo.res.match_info || {}).item_select
            );
            carousel = parseCarousel(
              (fullInfo.res.carousel || {}).carousel_pieces
            );
          }
          sendBoardUpdate(units, items, carousel);
        });
      }
    }

    // Items disponíveis
    if (matchInfo.item_select) {
      // Item select sozinho — atualiza contexto
      var items = parseItems(matchInfo.item_select);
      if (items.length > 0) {
        sendToServer({
          event: "item_select",
          items: items,
          timestamp: Date.now(),
        });
      }
    }
  }

  // Carousel updates
  if (info.info.carousel && info.info.carousel.carousel_pieces) {
    var pieces = parseCarousel(info.info.carousel.carousel_pieces);
    if (pieces.length > 0) {
      sendToServer({
        event: "carousel",
        carousel: pieces,
        timestamp: Date.now(),
      });
    }
  }
}

function onNewEvents(e) {
  if (!e || !e.events) return;

  for (var i = 0; i < e.events.length; i++) {
    var event = e.events[i];

    if (event.name === "match_start") {
      sendToServer({ event: "match_start", timestamp: Date.now() });
    } else if (event.name === "match_end") {
      _lastBoardState = null;
      sendToServer({ event: "match_end", timestamp: Date.now() });
    }
  }
}

// ---------------------------------------------------------------------------
// Game running detection
// ---------------------------------------------------------------------------

function onGameInfoUpdated(res) {
  if (!res || !res.gameInfo) return;

  var isTFT =
    res.gameInfo.isRunning &&
    res.gameInfo.id === TFT_GAME_ID;

  if (isTFT && !_gameRunning) {
    _gameRunning = true;
    console.log("[TFT Coach] TFT detectado — registrando features...");
    registerEvents();
    setFeatures();
  } else if (!isTFT && _gameRunning) {
    _gameRunning = false;
    _featuresSet = false;
    _lastBoardState = null;
    console.log("[TFT Coach] TFT fechado.");
  }
}

function registerEvents() {
  overwolf.games.events.onInfoUpdates2.removeListener(onInfoUpdate);
  overwolf.games.events.onNewEvents.removeListener(onNewEvents);

  overwolf.games.events.onInfoUpdates2.addListener(onInfoUpdate);
  overwolf.games.events.onNewEvents.addListener(onNewEvents);
}

// ---------------------------------------------------------------------------
// Init
// ---------------------------------------------------------------------------

function init() {
  console.log("[TFT Coach] App iniciado — aguardando TFT...");

  // Listener para detectar quando TFT abre/fecha
  overwolf.games.onGameInfoUpdated.addListener(onGameInfoUpdated);

  // Verifica se TFT já está rodando
  overwolf.games.getRunningGameInfo(function (res) {
    if (res && res.id === TFT_GAME_ID && res.isRunning) {
      _gameRunning = true;
      console.log("[TFT Coach] TFT já está rodando — registrando features...");
      registerEvents();
      setFeatures();
    }
  });
}

init();
