const OTCHARTS = "https://otcharts.com";
const VENUE = "otc";
const UA = "GrokTrading/1.0";

const SYMBOL_CACHE_MS = 30 * 60 * 1000;
const SNAPSHOT_CACHE_MS = 15 * 1000;
const QUOTE_CACHE_MS = 3 * 1000;

const cache = {
  symbols: { at: 0, data: null },
  snapshots: new Map(),
  quotes: new Map(),
};

const RATE_WINDOW_MS = 60 * 1000;
const RATE_MAX = 40;
const rateHits = new Map();

function apiKey() {
  return (process.env.OTCHARTS_API_KEY || "").trim();
}

function sendJson(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
    },
  });
}

function unavailable(reason, detail) {
  return sendJson(503, {
    error: "Market data unavailable",
    reason,
    detail: detail || null,
  });
}

async function otcGet(pathname, params) {
  const key = apiKey();
  if (!key) {
    const err = new Error("missing_key");
    err.code = "missing_key";
    throw err;
  }
  const url = new URL(pathname, OTCHARTS);
  Object.entries(params || {}).forEach(([k, v]) => url.searchParams.set(k, String(v)));
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 12000);
  try {
    const res = await fetch(url, {
      headers: {
        Authorization: `Bearer ${key}`,
        Accept: "application/json",
        "User-Agent": UA,
      },
      signal: ctrl.signal,
    });
    const text = await res.text();
    let body = null;
    try {
      body = text ? JSON.parse(text) : null;
    } catch (_) {
      body = { error: text.slice(0, 180) };
    }
    if (!res.ok) {
      const err = new Error((body && body.error) || `otcharts_${res.status}`);
      err.status = res.status;
      err.body = body;
      throw err;
    }
    return body;
  } catch (err) {
    if (err.name === "AbortError") {
      const timeout = new Error("timeout");
      timeout.code = "timeout";
      throw timeout;
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

function isCurrencyPair(symbol) {
  return /^[A-Z]{6}_otc$/.test(symbol);
}

function pairId(symbol) {
  const raw = symbol.replace(/_otc$/, "");
  return `${raw.slice(0, 3)}/${raw.slice(3)}`;
}

function pointSize(symbol, price) {
  if (symbol.includes("JPY") || price >= 20) return 0.01;
  return 0.0001;
}

function digitsFor(symbol, price) {
  if (symbol.includes("JPY") || price >= 20) return 3;
  return 5;
}

function rsiWilder(closes, period) {
  if (!closes || closes.length < period + 1) return null;
  let gain = 0;
  let loss = 0;
  for (let i = 1; i <= period; i++) {
    const delta = closes[i] - closes[i - 1];
    if (delta >= 0) gain += delta;
    else loss -= delta;
  }
  let avgGain = gain / period;
  let avgLoss = loss / period;
  for (let i = period + 1; i < closes.length; i++) {
    const delta = closes[i] - closes[i - 1];
    avgGain = (avgGain * (period - 1) + Math.max(delta, 0)) / period;
    avgLoss = (avgLoss * (period - 1) + Math.max(-delta, 0)) / period;
  }
  if (avgLoss === 0) return 100;
  const rs = avgGain / avgLoss;
  return 100 - 100 / (1 + rs);
}

function rsiSeries(closes, period) {
  const out = [];
  for (let i = period + 1; i <= closes.length; i++) {
    const value = rsiWilder(closes.slice(0, i), period);
    if (value != null) out.push(value);
  }
  return out;
}

function computeSnapshot(symbol, m1, m15) {
  if (!m1 || m1.length < 20 || !m15 || m15.length < 5) {
    const err = new Error("insufficient_candles");
    err.code = "insufficient_candles";
    throw err;
  }
  const closes = m1.map((c) => c.close);
  const price = closes[closes.length - 1];
  const prev = closes[closes.length - 2];
  const point = pointSize(symbol, price);
  const rsi = rsiWilder(closes, 14);
  if (rsi == null) {
    const err = new Error("insufficient_candles");
    err.code = "insufficient_candles";
    throw err;
  }

  const m15Closes = m15.map((c) => c.close);
  const trendUp = m15Closes[m15Closes.length - 1] > m15Closes[m15Closes.length - 5];
  const trendFlat = m15Closes[m15Closes.length - 1] === m15Closes[m15Closes.length - 5];

  const window = m1.slice(-20);
  const support = Math.min(...window.map((c) => c.low));
  const resistance = Math.max(...window.map((c) => c.high));
  const supportPts = Math.max(0, Math.round((price - support) / point));
  const resistancePts = Math.max(0, Math.round((resistance - price) / point));
  const nearerSupport = supportPts <= resistancePts;

  const last5 = m1.slice(-5);
  const rangeHigh = Math.max(...last5.map((c) => c.high));
  const rangeLow = Math.min(...last5.map((c) => c.low));
  const rangePts = Math.max(1, Math.round((rangeHigh - rangeLow) / point));

  let score = 0;
  if (!trendFlat) score += trendUp ? 2 : -2;
  if (rsi >= 55) score += 1;
  else if (rsi <= 45) score -= 1;
  if (nearerSupport && supportPts <= Math.max(8, Math.round(rangePts * 0.35))) score += 1;
  if (!nearerSupport && resistancePts <= Math.max(8, Math.round(rangePts * 0.35))) score -= 1;

  let dir;
  if (score > 0) dir = "HIGHER";
  else if (score < 0) dir = "LOWER";
  else if (!trendFlat) dir = trendUp ? "HIGHER" : "LOWER";
  else dir = price >= prev ? "HIGHER" : "LOWER";

  const agreesTrend = (dir === "HIGHER" && trendUp) || (dir === "LOWER" && !trendUp && !trendFlat);
  const agreesRsi = (dir === "HIGHER" && rsi >= 52) || (dir === "LOWER" && rsi <= 48);
  const agreesLevel = (dir === "HIGHER" && nearerSupport) || (dir === "LOWER" && !nearerSupport);
  let confidence = 52;
  if (agreesTrend) confidence += 8;
  if (agreesRsi) confidence += 7;
  if (agreesLevel) confidence += 6;
  confidence += Math.min(4, Math.abs(score) * 1.5);
  confidence = Math.round(Math.min(84, confidence) * 10) / 10;

  const levelLabel = nearerSupport ? "Support" : "Resistance";
  const levelPts = nearerSupport ? supportPts : resistancePts;
  const levelValue = nearerSupport ? `${supportPts} pts below` : `${resistancePts} pts above`;
  const near = levelPts <= Math.max(12, Math.round(rangePts * 0.4));
  const tag = near ? "level nearby" : Math.abs(rsi - 50) >= 12 ? "strong momentum" : "indicator read";

  const changePct = prev ? ((price - prev) / prev) * 100 : 0;

  return {
    symbol,
    id: pairId(symbol),
    price,
    prev,
    changePct,
    digits: digitsFor(symbol, price),
    point,
    rsi: Math.round(rsi * 10) / 10,
    rsiDisplay: Math.round(rsi),
    trend: trendFlat ? "Sideways" : trendUp ? "Uptrend" : "Downtrend",
    trendUp: trendFlat ? price >= prev : trendUp,
    levelLabel,
    levelValue,
    levelPts,
    rangePts,
    tag,
    dir,
    confidence,
    score,
    entryPrice: price,
    closes: closes.slice(-48),
    m15Closes: m15Closes.slice(-16),
    rsiSeries: rsiSeries(closes, 14).slice(-24),
    ranges: m1.slice(-12).map((c) => Math.max(point, c.high - c.low)),
    asOf: m1[m1.length - 1].time,
  };
}

async function loadSymbols() {
  const now = Date.now();
  if (cache.symbols.data && now - cache.symbols.at < SYMBOL_CACHE_MS) return cache.symbols.data;
  const body = await otcGet("/v1/symbols", { venue: VENUE });
  const symbols = (body.symbols || [])
    .filter((row) => row && isCurrencyPair(row.symbol))
    .map((row) => ({
      symbol: row.symbol,
      id: pairId(row.symbol),
      name: row.name || pairId(row.symbol),
      open: row.open !== false,
      payout: row.payout == null ? null : row.payout,
    }));
  if (!symbols.length) {
    const err = new Error("no_pairs");
    err.code = "no_pairs";
    throw err;
  }
  cache.symbols = { at: now, data: symbols };
  return symbols;
}

async function loadSnapshot(symbol) {
  const hit = cache.snapshots.get(symbol);
  if (hit && Date.now() - hit.at < SNAPSHOT_CACHE_MS) return hit.data;
  const [m1Body, m15Body] = await Promise.all([
    otcGet("/v1/candles", { venue: VENUE, symbol, tf: 60, limit: 80 }),
    otcGet("/v1/candles", { venue: VENUE, symbol, tf: 900, limit: 16 }),
  ]);
  const data = computeSnapshot(symbol, m1Body.candles || [], m15Body.candles || []);
  data.open = m1Body.open !== false;
  cache.snapshots.set(symbol, { at: Date.now(), data });
  cache.quotes.set(symbol, { at: Date.now(), data: { symbol, price: data.price, time: data.asOf } });
  return data;
}

async function loadQuote(symbol) {
  const hit = cache.quotes.get(symbol);
  if (hit && Date.now() - hit.at < QUOTE_CACHE_MS) return hit.data;
  const body = await otcGet("/v1/candles", { venue: VENUE, symbol, tf: 60, limit: 2 });
  const candles = body.candles || [];
  if (!candles.length) {
    const err = new Error("insufficient_candles");
    err.code = "insufficient_candles";
    throw err;
  }
  const last = candles[candles.length - 1];
  const data = { symbol, price: last.close, time: last.time };
  cache.quotes.set(symbol, { at: Date.now(), data });
  return data;
}

function validSymbol(symbol) {
  return typeof symbol === "string" && /^[A-Z0-9#._-]{3,32}$/.test(symbol);
}

function handleApiError(err) {
  if (err.code === "missing_key") return unavailable("missing_key");
  if (err.code === "timeout" || err.code === "insufficient_candles" || err.code === "no_pairs") {
    return unavailable(err.code);
  }
  if (err.status === 401 || err.status === 403 || err.status === 429 || err.status === 502 || err.status === 400 || err.status === 404) {
    return unavailable(`otcharts_${err.status}`, err.body && err.body.error);
  }
  return unavailable("unreachable");
}

function requestUrl(request) {
  return new URL(request.url || "/", "http://localhost");
}

function clientKey(request) {
  const forwarded = request.headers.get("x-forwarded-for") || request.headers.get("x-real-ip");
  if (forwarded && forwarded.trim()) return forwarded.split(",")[0].trim();
  return "unknown";
}

function allowRequest(request) {
  const now = Date.now();
  const key = clientKey(request);
  const recent = (rateHits.get(key) || []).filter((at) => now - at < RATE_WINDOW_MS);
  if (recent.length >= RATE_MAX) {
    rateHits.set(key, recent);
    return false;
  }
  recent.push(now);
  rateHits.set(key, recent);
  if (rateHits.size > 2000) {
    for (const [id, stamps] of rateHits) {
      if (!stamps.length || now - stamps[stamps.length - 1] >= RATE_WINDOW_MS) rateHits.delete(id);
    }
  }
  return true;
}

async function handleApi(request, pathname) {
  const parsed = requestUrl(request);
  const path = pathname || parsed.pathname;
  if (path === "/api/health") {
    return sendJson(200, { ok: true, configured: Boolean(apiKey()), venue: VENUE });
  }
  if (!allowRequest(request)) {
    return sendJson(429, { error: "Market data unavailable", reason: "rate_limited", detail: null });
  }
  if (!apiKey()) return unavailable("missing_key");

  try {
    if (path === "/api/symbols") {
      const symbols = await loadSymbols();
      return sendJson(200, { venue: VENUE, symbols });
    }
    const symbol = parsed.searchParams.get("symbol") || "";
    if (!validSymbol(symbol)) {
      return sendJson(400, { error: "Invalid symbol" });
    }
    if (path === "/api/snapshot") {
      return sendJson(200, await loadSnapshot(symbol));
    }
    if (path === "/api/quote") {
      return sendJson(200, await loadQuote(symbol));
    }
    return sendJson(404, { error: "Not found" });
  } catch (err) {
    return handleApiError(err);
  }
}

module.exports = {
  VENUE,
  apiKey,
  computeSnapshot,
  rsiWilder,
  handleApi,
  requestUrl,
};
