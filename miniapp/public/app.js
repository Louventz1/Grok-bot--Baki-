(() => {
  const CFG = window.APP_CONFIG;
  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;

  const FLAG = {
    EUR: "eu", USD: "us", GBP: "gb", JPY: "jp", AUD: "au", CAD: "ca", CHF: "ch", NZD: "nz",
  };

  let ASSETS = [];

  function assetFromSymbol(row) {
    const id = row.id || pairFromSymbol(row.symbol);
    const base = id.slice(0, 3);
    const quote = id.slice(4, 7);
    return {
      id,
      symbol: row.symbol,
      base: FLAG[base] || "us",
      quote: FLAG[quote] || "eu",
      market: "Currencies",
      session: "OTC",
      price: null,
      digits: quote === "JPY" ? 3 : 5,
      open: row.open !== false,
    };
  }

  function pairFromSymbol(symbol) {
    const raw = String(symbol || "").replace(/_otc$/, "");
    return raw.length === 6 ? `${raw.slice(0, 3)}/${raw.slice(3)}` : raw;
  }

  const TIMEFRAMES = [
    { id: "S3", sec: 3, label: "3 sec" },
    { id: "S5", sec: 5, label: "5 sec" },
    { id: "S15", sec: 15, label: "15 sec" },
    { id: "S30", sec: 30, label: "30 sec" },
    { id: "M1", sec: 60, label: "1 min" },
    { id: "M3", sec: 180, label: "3 min" },
    { id: "M5", sec: 300, label: "5 min" },
    { id: "M10", sec: 600, label: "10 min" },
    { id: "M30", sec: 1800, label: "30 min" },
    { id: "H1", sec: 3600, label: "1 h" },
  ];

  const STAGES = [
    "Reading the trend...",
    "Finding levels...",
    "Checking momentum...",
    "Measuring volatility...",
    "Cross-checking models...",
    "Signal found!",
  ];

  const SCAN_CARDS = [
    { key: "trend", title: "Trend · 15 min", icon: "trend" },
    { key: "levels", title: "Levels", icon: "levels" },
    { key: "rsi", title: "Momentum · RSI", icon: "rsi" },
    { key: "range", title: "5-min range", icon: "range" },
  ];

  const state = {
    tab: "signal",
    screen: "result",
    asset: null,
    tf: TIMEFRAMES[4],
    signal: null,
    analysis: null,
    snapshot: null,
    marketError: "",
    loading: true,
    presenceMode: "online",
    enterLeft: 0,
    tradeLeft: 0,
    frozen: false,
  };

  const els = {
    chrome: document.getElementById("tgChrome"),
    signal: document.getElementById("viewSignal"),
    account: document.getElementById("viewAccount"),
    help: document.getElementById("viewHelp"),
    watermark: document.getElementById("watermark"),
    presenceBtn: document.getElementById("presenceBtn"),
    presenceIcon: document.getElementById("presenceIcon"),
    presenceCount: document.getElementById("presenceCount"),
    presenceLabel: document.getElementById("presenceLabel"),
    refreshBtn: document.getElementById("refreshBtn"),
    themeBtn: document.getElementById("themeBtn"),
    sheetBackdrop: document.getElementById("sheetBackdrop"),
    assetSheet: document.getElementById("assetSheet"),
    assetList: document.getElementById("assetList"),
    modal: document.getElementById("signalModal"),
  };

  function haptic(style) {
    try {
      if (tg && tg.HapticFeedback) tg.HapticFeedback.impactOccurred(style || "light");
    } catch (_) {}
  }

  function setupTelegram() {
    const inTelegram = !!(tg && tg.initData !== undefined && (tg.initData || tg.platform));
    if (tg) {
      try {
        tg.ready();
        tg.expand();
        tg.setHeaderColor("#000000");
        tg.setBackgroundColor("#000000");
        if (tg.setBottomBarColor) tg.setBottomBarColor("#000000");
        if (tg.disableVerticalSwipes) tg.disableVerticalSwipes();
        const applyH = () => {
          const h = tg.viewportStableHeight || tg.viewportHeight || window.innerHeight;
          document.documentElement.style.setProperty("--app-h", h + "px");
        };
        applyH();
        tg.onEvent("viewportChanged", applyH);
      } catch (_) {}
    }
    const showChrome = !(tg && tg.platform && tg.platform !== "unknown");
    els.chrome.hidden = !showChrome;
    if (!showChrome) document.body.classList.add("in-telegram");
  }

  function flagSvg(code) {
    const flags = {
      eu: `<svg viewBox="0 0 24 24"><rect width="24" height="24" fill="#003399"/><g fill="#FFCC00"><circle cx="12" cy="5.2" r="1"/><circle cx="16.2" cy="6.6" r="1"/><circle cx="18.8" cy="10.2" r="1"/><circle cx="18.8" cy="14.2" r="1"/><circle cx="16.2" cy="17.6" r="1"/><circle cx="12" cy="18.8" r="1"/><circle cx="7.8" cy="17.6" r="1"/><circle cx="5.2" cy="14.2" r="1"/><circle cx="5.2" cy="10.2" r="1"/><circle cx="7.8" cy="6.6" r="1"/></g></svg>`,
      us: `<svg viewBox="0 0 24 24"><rect width="24" height="24" fill="#fff"/><g fill="#B22234"><rect y="0" width="24" height="2"/><rect y="4" width="24" height="2"/><rect y="8" width="24" height="2"/><rect y="12" width="24" height="2"/><rect y="16" width="24" height="2"/><rect y="20" width="24" height="2"/></g><rect width="11" height="12" fill="#3C3B6E"/></svg>`,
      gb: `<svg viewBox="0 0 24 24"><rect width="24" height="24" fill="#012169"/><path d="M0 0l24 24M24 0L0 24" stroke="#fff" stroke-width="4"/><path d="M0 0l24 24M24 0L0 24" stroke="#C8102E" stroke-width="2"/><path d="M12 0v24M0 12h24" stroke="#fff" stroke-width="6"/><path d="M12 0v24M0 12h24" stroke="#C8102E" stroke-width="3"/></svg>`,
      au: `<svg viewBox="0 0 24 24"><rect width="24" height="24" fill="#012169"/><rect width="12" height="12" fill="#012169"/><path d="M0 0h12v12H0z" fill="#012169"/><path d="M0 0l12 12M12 0L0 12" stroke="#fff" stroke-width="2"/><path d="M6 0v12M0 6h12" stroke="#fff" stroke-width="3"/><path d="M6 0v12M0 6h12" stroke="#C8102E" stroke-width="1.4"/></svg>`,
      ca: `<svg viewBox="0 0 24 24"><rect width="24" height="24" fill="#fff"/><rect width="6" height="24" fill="#FF0000"/><rect x="18" width="6" height="24" fill="#FF0000"/><path d="M12 5l1.2 3.2 3.3-.4-2 2.6 2 2.6-3.3-.4L12 16l-1.2-3.4-3.3.4 2-2.6-2-2.6 3.3.4z" fill="#FF0000"/></svg>`,
      jp: `<svg viewBox="0 0 24 24"><rect width="24" height="24" fill="#fff"/><circle cx="12" cy="12" r="6" fill="#BC002D"/></svg>`,
      ch: `<svg viewBox="0 0 24 24"><rect width="24" height="24" fill="#FF0000"/><rect x="10" y="5" width="4" height="14" fill="#fff"/><rect x="5" y="10" width="14" height="4" fill="#fff"/></svg>`,
      nz: `<svg viewBox="0 0 24 24"><rect width="24" height="24" fill="#012169"/><path d="M0 0h12v12H0z" fill="#012169"/><path d="M0 0l12 12M12 0L0 12" stroke="#fff" stroke-width="2"/><path d="M6 0v12M0 6h12" stroke="#C8102E" stroke-width="1.5"/></svg>`,
    };
    return flags[code] || flags.us;
  }

  function flagsHtml(asset) {
    return `<span class="flags"><span class="flag a">${flagSvg(asset.base)}</span><span class="flag b">${flagSvg(asset.quote)}</span></span>`;
  }

  function fmtPrice(asset, price) {
    const digits = asset && asset.digits != null ? asset.digits : 5;
    return Number(price).toFixed(digits);
  }

  async function apiGet(path) {
    const res = await fetch(path, { headers: { Accept: "application/json" } });
    let body = null;
    try {
      body = await res.json();
    } catch (_) {
      body = null;
    }
    if (!res.ok) {
      const reason = body && body.reason;
      const detail = body && body.detail;
      let message = "OTCharts did not return market data.";
      if (reason === "missing_key") message = "The OTCharts API key is not set on the server.";
      else if (reason === "timeout" || reason === "unreachable") message = "OTCharts could not be reached.";
      else if (detail) message = String(detail);
      const err = new Error(message);
      err.status = res.status;
      throw err;
    }
    return body;
  }

  function signalFromSnapshot(snap, phase) {
    return {
      dir: snap.dir,
      confidence: snap.confidence,
      rsi: snap.rsiDisplay,
      range: snap.rangePts,
      pts: snap.levelPts,
      levelLabel: snap.levelLabel,
      levelValue: snap.levelValue,
      tag: snap.tag,
      trend: snap.trend,
      trendUp: snap.trendUp,
      phase: phase || "finished",
      entryPrice: snap.entryPrice,
      exitPrice: null,
      outcome: "",
    };
  }

  function fmtClock(total) {
    const s = Math.max(0, Math.floor(total));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${m}:${String(r).padStart(2, "0")}`;
  }

  function durationPhrase(tf) {
    if (tf.sec < 60) return `${tf.sec} sec`;
    if (tf.sec === 60) return "1 min";
    if (tf.sec < 3600) return `${tf.sec / 60} min`;
    return "1 h";
  }

  function nowUtcPlus1() {
    const d = new Date(Date.now() + 60 * 60 * 1000);
    const hh = String(d.getUTCHours()).padStart(2, "0");
    const mm = String(d.getUTCMinutes()).padStart(2, "0");
    const ss = String(d.getUTCSeconds()).padStart(2, "0");
    return `${hh}:${mm}:${ss}`;
  }

  function arrowSvg(up) {
    return up
      ? `<svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="#5dff8a" stroke-width="2.4"><path d="M7 17L17 7"/><path d="M9 7h8v8"/></svg>`
      : `<svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="#ff5a52" stroke-width="2.4"><path d="M7 7l10 10"/><path d="M9 17h8V9"/></svg>`;
  }

  function logoMark(size) {
    return `<svg viewBox="0 0 32 32" width="${size}" height="${size}"><path fill="#fff" d="M16.2 4.2c-6.1 0-10.8 4.5-10.8 10.6 0 6.2 4.6 10.8 10.9 10.8 4.4 0 8-2.1 9.7-5.6h-4.1c-1.1 1.7-3 2.7-5.6 2.7-3.9 0-6.8-2.9-6.8-7.5 0-4.5 2.9-7.4 6.7-7.4 2.8 0 4.8 1.3 5.8 3.4h4.2C24.7 7.1 21 4.2 16.2 4.2z"/><path fill="#fff" d="M15.1 14.1h10.4v3.3H15.1z"/><path fill="#fff" d="M20.6 5.1 23.4 7 12.2 24.6 9.4 22.7z"/></svg>`;
  }

  function statusHtml(sig) {
    if (sig.phase === "enter") {
      return `<span class="dir-status"><span>◷</span> Enter within <b>${fmtClock(state.enterLeft)}</b></span>`;
    }
    if (sig.phase === "progress") {
      return `<span class="dir-status"><span>◷</span> Trade in progress <b>${fmtClock(state.tradeLeft)}</b></span>`;
    }
    const move = sig.outcome ? ` · ${sig.outcome}` : "";
    return `<span class="dir-status"><span>◷</span> Trade finished${move} <span class="ok">✓</span></span>`;
  }

  function renderUnavailable() {
    els.signal.innerHTML = `
      <div class="card unavailable">
        <h2>Market data unavailable</h2>
        <p>${escapeHtml(state.marketError || "OTCharts did not return candles for this pair.")}</p>
        <button class="btn-gold" id="retryMarket" type="button">Try again</button>
      </div>
    `;
    document.getElementById("retryMarket").onclick = () => {
      haptic("medium");
      bootMarket();
    };
  }

  function renderResult() {
    const sig = state.signal;
    const up = sig.dir === "HIGHER";
    const word = up ? "Higher" : "Lower";
    els.signal.innerHTML = `
      <div class="card">
        <div class="asset-row">
          ${flagsHtml(state.asset)}
          <span class="pair">${state.asset.id}</span>
          <span class="pill">OTC</span>
          <span class="pill">${state.tf.id}</span>
          <span class="pill ready ${up ? "green" : ""}" style="margin-left:auto">SIGNAL READY</span>
        </div>
        <div class="signal-box ${up ? "up" : ""}">
          <div class="dir-ring">${arrowSvg(up)}</div>
          <div class="dir-copy">
            <div class="dir-word">${sig.dir}</div>
            ${statusHtml(sig)}
          </div>
        </div>
        <div class="hint">Open "<b class="${up ? "up" : "down"}">${word}</b>" for ${durationPhrase(state.tf)} in Pocket Option</div>
        <div class="section-head">
          <h2>Readings · live market</h2>
          <span class="tag">${sig.tag}</span>
        </div>
        <div class="grid-2">
          <div class="read-card"><div class="k">Trend · 15 min</div><div class="v ${sig.trendUp ? "up" : "down"}">${sig.trend} ${sig.trendUp ? "↑" : "↓"}</div></div>
          <div class="read-card"><div class="k">${sig.levelLabel}</div><div class="v">${sig.levelValue}</div></div>
          <div class="read-card"><div class="k">Momentum · RSI</div><div class="v">RSI ${sig.rsi}</div></div>
          <div class="read-card"><div class="k">5-min range</div><div class="v">±${sig.range} pts</div></div>
        </div>
        <div class="conf-row"><span>Confidence</span><strong>${sig.confidence.toFixed(1)}%</strong></div>
        <div class="bar"><i style="width:${sig.confidence}%"></i></div>
        <div class="disclaimer">Signals are indicator-based, not financial advice.</div>
        <div class="clock">Current time (UTC+1): <b id="liveClock">${nowUtcPlus1()}</b></div>
        <button class="btn-gold" id="openPo" type="button">
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 5h5v5"/><path d="M10 14L19 5"/><path d="M19 13v6H5V5h6"/></svg>
          Open Pocket Option
        </button>
        <button class="btn-dark" id="newSignal" type="button">↻ New signal</button>
        <button class="linkish" id="changeAsset" type="button">Change · Asset</button>
      </div>
    `;
    document.getElementById("openPo").onclick = () => {
      haptic("medium");
      openPocket();
    };
    document.getElementById("newSignal").onclick = () => {
      haptic("medium");
      goConfig();
    };
    document.getElementById("changeAsset").onclick = () => {
      haptic("light");
      openAssetSheet();
    };
  }

  function renderConfig() {
    els.signal.innerHTML = `
      <div class="status-row">
        <div class="connected"><i></i> Account connected</div>
        <div class="ultra">◎ GPT Ultra</div>
      </div>
      <div class="card">
        <button class="back-link" id="backResult" type="button">‹ Back</button>
        <button class="asset-pick" id="pickAsset" type="button" style="width:100%">
          <span class="asset-left">
            ${flagsHtml(state.asset)}
            <span>
              <div style="display:flex;gap:6px;align-items:center"><span class="pair">${state.asset.id}</span><span class="pill">OTC</span></div>
              <div class="pair-sub">${state.asset.market}</div>
            </span>
          </span>
          <span class="chev">›</span>
        </button>
        <div class="label">Trade time</div>
        <div class="tf-grid" id="tfGrid">
          ${TIMEFRAMES.map((tf) => `<button class="tf-chip ${tf.id === state.tf.id ? "on" : ""}" data-tf="${tf.id}" type="button">${tf.id}</button>`).join("")}
        </div>
        <div class="tune-head"><span class="label" style="margin:0">Fine tuning</span><strong id="tuneLabel">${state.tf.label}</strong></div>
        <div class="slider-wrap">
          <input id="tuneSlider" type="range" min="0" max="${TIMEFRAMES.length - 1}" step="1" value="${TIMEFRAMES.findIndex((t) => t.id === state.tf.id)}" />
          <div class="slider-ends"><span>3 sec</span><span>1 h</span></div>
        </div>
        <button class="btn-get" id="getSignal" type="button">Get signal</button>
      </div>
    `;
    document.getElementById("backResult").onclick = () => {
      haptic("light");
      state.screen = "result";
      render();
    };
    document.getElementById("pickAsset").onclick = () => {
      haptic("light");
      openAssetSheet();
    };
    document.getElementById("tfGrid").onclick = (e) => {
      const btn = e.target.closest("[data-tf]");
      if (!btn) return;
      haptic("light");
      state.tf = TIMEFRAMES.find((t) => t.id === btn.dataset.tf);
      renderConfig();
    };
    document.getElementById("tuneSlider").oninput = (e) => {
      state.tf = TIMEFRAMES[Number(e.target.value)];
      document.getElementById("tuneLabel").textContent = state.tf.label;
      document.querySelectorAll(".tf-chip").forEach((el) => el.classList.toggle("on", el.dataset.tf === state.tf.id));
    };
    document.getElementById("getSignal").onclick = () => {
      haptic("medium");
      startAnalysis();
    };
  }

  function scanIcon(kind) {
    if (kind === "trend") return "↗";
    if (kind === "levels") return "⌁";
    if (kind === "rsi") return "∿";
    return "↕";
  }

  function renderAnalysis() {
    const a = state.analysis;
    if (!a) return;
    const filled = a.filled;
    els.signal.innerHTML = `
      <div class="card" style="padding-bottom:14px">
        <div class="asset-row-stack">
          <div class="asset-left">
            ${flagsHtml(state.asset)}
            <span>
              <div style="display:flex;gap:6px;align-items:center"><span class="pair">${state.asset.id}</span><span class="pill">OTC</span></div>
              <div class="pair-sub">${state.asset.market} · ${state.asset.session}</div>
            </span>
          </div>
          <div class="tf-pill">${state.tf.id}</div>
        </div>
        <div class="analyze-card">
          <div class="analyze-top">
            <div style="display:flex;gap:10px;align-items:center">
              <div class="radar">${logoMark(22)}</div>
              <div class="analyze-copy">
                <h3>Analyzing ...</h3>
                <p id="stageText">${a.stage}</p>
              </div>
            </div>
            <div class="price-tag" id="priceTag" ${a.showPrice ? "" : "hidden"}>${fmtPrice(state.asset, a.price)}</div>
          </div>
          <div class="chart-wrap"><canvas id="liveChart"></canvas></div>
        </div>
        <div class="ticker" id="ticker" ${a.showPrice ? "" : "hidden"}>
          <span>${state.asset.id} OTC</span>
          <b id="tickPrice">${fmtPrice(state.asset, a.price)}</b>
          <span>· ${state.tf.id}</span>
          <span class="up" id="tickChg">+${a.change.toFixed(2)}%</span>
          <span>· RSI 14</span>
          <b id="tickRsi">${a.rsi.toFixed(1)}</b>
        </div>
        <div class="section-head">
          <h2>Readings · live market</h2>
          <span class="counter" id="scanCount">${filled} / 4</span>
        </div>
        <div class="grid-2" id="scanGrid">
          ${SCAN_CARDS.map((c, i) => {
            const done = i < filled;
            const pending = i > filled;
            return `<div class="scan-card ${done ? "filled" : ""} ${pending ? "pending" : ""}" data-scan="${i}">
              <div class="k"><span>${scanIcon(c.icon)}</span>${c.title}${done ? '<span class="check">✓</span>' : ""}</div>
              ${done ? `<div class="spark"><canvas data-spark="${c.key}"></canvas></div><div class="mini-bar"></div>` : `<div class="skel-line"></div><div class="skel-dots">···</div>`}
            </div>`;
          }).join("")}
        </div>
        ${
          a.ready
            ? `<button class="btn-ready" id="signalReady" type="button"><span>Signal ready ✓</span></button>`
            : `<button class="btn-scan" type="button"><i class="fill" id="scanFill" style="width:${a.progress}%"></i><span>AI is scanning the market...</span></button>`
        }
      </div>
    `;
    drawLiveChart();
    document.querySelectorAll("[data-spark]").forEach((cv) => drawSpark(cv, cv.dataset.spark));
    const readyBtn = document.getElementById("signalReady");
    if (readyBtn) {
      readyBtn.onclick = () => {
        haptic("medium");
        revealSignal();
      };
    }
  }

  function renderAccount() {
    const user = tg && tg.initDataUnsafe && tg.initDataUnsafe.user ? tg.initDataUnsafe.user : null;
    const name = user ? [user.first_name, user.last_name].filter(Boolean).join(" ") : "Guest";
    const username = user && user.username ? "@" + user.username : "Open inside Telegram to load your profile";
    const photo = user && user.photo_url ? safePhotoUrl(user.photo_url) : "";
    const initial = escapeHtml((name || "G").slice(0, 1).toUpperCase());
    els.account.innerHTML = `
      <div class="card account-card">
        <div class="avatar" id="accountAvatar">${initial}</div>
        <div class="account-name">${escapeHtml(name)}</div>
        <div class="account-user">${escapeHtml(username)}</div>
        <div class="stat-grid">
          <div class="stat"><div class="k">Status</div><div class="v">GPT Ultra</div></div>
          <div class="stat"><div class="k">Account</div><div class="v">Connected</div></div>
          <div class="stat"><div class="k">Asset</div><div class="v">${escapeHtml(state.asset ? state.asset.id : "—")}</div></div>
          <div class="stat"><div class="k">Trade time</div><div class="v">${escapeHtml(state.tf.id)}</div></div>
        </div>
      </div>
    `;
    if (photo) {
      const avatar = document.getElementById("accountAvatar");
      const img = document.createElement("img");
      img.className = "avatar";
      img.alt = "";
      img.referrerPolicy = "no-referrer";
      img.src = photo;
      avatar.replaceWith(img);
    }
  }

  function renderHelp() {
    els.help.innerHTML = `
      <div class="card help-card">
        <h3>Help</h3>
        <p>Grok Trading reads Pocket Option OTC candles from OTCharts. HIGHER or LOWER follows the 15-minute trend, RSI(14) on M1, and the nearer support or resistance. This is not financial advice.</p>
        <ul>
          <li>Tap New signal, choose a trade time, then Get signal.</li>
          <li>Wait for the scan to finish. The signal modal shows HIGHER or LOWER.</li>
          <li>Enter within the countdown, then follow the trade timer.</li>
          <li>Open Pocket Option to place the trade yourself.</li>
        </ul>
      </div>
    `;
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function safePhotoUrl(url) {
    try {
      const parsed = new URL(String(url), window.location.href);
      if (parsed.protocol !== "https:") return "";
      return parsed.href;
    } catch (_) {
      return "";
    }
  }

  function renderPresence() {
    const live = !state.marketError && !state.loading;
    els.presenceIcon.className = "presence-icon" + (live ? " online" : "");
    els.presenceIcon.innerHTML = live
      ? ""
      : `<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="8" r="3"/><path d="M5.5 19c1.2-3.2 3.4-4.8 6.5-4.8s5.3 1.6 6.5 4.8"/></svg>`;
    els.presenceCount.textContent = live ? "OTC" : "—";
    els.presenceLabel.textContent = live ? "live" : "offline";
  }

  function renderTabs() {
    document.querySelectorAll(".tab").forEach((tab) => {
      tab.classList.toggle("active", tab.dataset.tab === state.tab);
    });
    els.signal.classList.toggle("hidden", state.tab !== "signal");
    els.account.classList.toggle("hidden", state.tab !== "account");
    els.help.classList.toggle("hidden", state.tab !== "help");
  }

  function render() {
    renderTabs();
    if (state.tab === "account") renderAccount();
    if (state.tab === "help") renderHelp();
    document.body.classList.toggle("modal-open", state.screen === "modal");
    if (state.tab === "signal") {
      if (state.loading) {
        els.signal.innerHTML = `<div class="card unavailable"><h2>Loading market data</h2><p>Reading OTCharts candles.</p></div>`;
      } else if (state.marketError || !state.asset || !state.signal) {
        renderUnavailable();
      } else if (state.screen === "config") renderConfig();
      else if (state.screen === "analyzing" || state.screen === "modal") renderAnalysis();
      else renderResult();
    }
  }

  function openPocket() {
    const url = CFG.POCKET_OPTION_URL;
    if (tg && tg.openLink) tg.openLink(url);
    else window.open(url, "_blank", "noopener");
  }

  function goConfig() {
    state.screen = "config";
    state.tab = "signal";
    render();
  }

  async function startAnalysis() {
    state.screen = "analyzing";
    state.loading = true;
    state.marketError = "";
    render();
    try {
      const snap = await apiGet(`/api/snapshot?symbol=${encodeURIComponent(state.asset.symbol)}`);
      state.snapshot = snap;
      state.asset.price = snap.price;
      state.asset.digits = snap.digits;
      state.pendingSignal = signalFromSnapshot(snap, "enter");
      state.loading = false;
      state.analysis = {
        stage: STAGES[0],
        filled: 0,
        progress: 4,
        price: snap.price,
        change: snap.changePct,
        rsi: snap.rsi,
        showPrice: false,
        ready: false,
        started: Date.now(),
        points: snap.closes.slice(),
        reveal: Math.max(8, Math.floor(snap.closes.length * 0.35)),
      };
      render();
      if (!state.frozen) runAnalysisLoop();
    } catch (err) {
      state.loading = false;
      state.marketError = err.message || "Market data unavailable";
      state.screen = "result";
      renderPresence();
      render();
    }
  }

  let analysisTimer = null;
  function runAnalysisLoop() {
    clearInterval(analysisTimer);
    const started = Date.now();
    analysisTimer = setInterval(() => {
      if (state.screen !== "analyzing" || !state.analysis) {
        clearInterval(analysisTimer);
        return;
      }
      const a = state.analysis;
      const t = (Date.now() - started) / 1000;
      a.progress = Math.min(100, (t / 6.2) * 100);
      a.showPrice = t > 0.7;
      const full = state.snapshot && state.snapshot.closes ? state.snapshot.closes : a.points;
      const shown = Math.min(full.length, a.reveal + Math.floor(t * 6));
      a.points = full.slice(Math.max(0, full.length - shown));
      a.price = full[full.length - 1];
      a.change = state.snapshot ? state.snapshot.changePct : 0;
      a.rsi = state.snapshot ? state.snapshot.rsi : a.rsi;
      if (t > 0.9) a.filled = 1;
      if (t > 2.0) a.filled = 2;
      if (t > 3.2) a.filled = 3;
      if (t > 4.4) a.filled = 4;
      const stageIdx = Math.min(STAGES.length - 1, Math.floor(t / 1.0));
      a.stage = STAGES[stageIdx];
      if (t > 5.6) {
        a.stage = "Signal found!";
        a.ready = true;
        a.progress = 100;
        a.filled = 4;
      }
      patchAnalysis();
      if (a.ready && t > 6.4) {
        clearInterval(analysisTimer);
        revealSignal();
      }
    }, 120);
  }

  function patchAnalysis() {
    if (state.screen !== "analyzing") return;
    const a = state.analysis;
    const stage = document.getElementById("stageText");
    const count = document.getElementById("scanCount");
    const fill = document.getElementById("scanFill");
    const tag = document.getElementById("priceTag");
    const ticker = document.getElementById("ticker");
    if (stage) stage.textContent = a.stage;
    if (count) count.textContent = `${a.filled} / 4`;
    if (fill) fill.style.width = a.progress + "%";
    if (tag) {
      tag.hidden = !a.showPrice;
      tag.textContent = fmtPrice(state.asset, a.price);
    }
    if (ticker) ticker.hidden = !a.showPrice;
    const tickPrice = document.getElementById("tickPrice");
    const tickRsi = document.getElementById("tickRsi");
    const tickChg = document.getElementById("tickChg");
    if (tickPrice) tickPrice.textContent = fmtPrice(state.asset, a.price);
    if (tickRsi) tickRsi.textContent = a.rsi.toFixed(1);
    if (tickChg) {
      const chg = Number(a.change) || 0;
      tickChg.textContent = `${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%`;
      tickChg.className = chg >= 0 ? "up" : "down";
    }
    const cards = document.querySelectorAll("[data-scan]");
    let needsRebuild = false;
    cards.forEach((card, i) => {
      const done = i < a.filled;
      if (done && !card.classList.contains("filled")) needsRebuild = true;
    });
    if (needsRebuild || (a.ready && !document.getElementById("signalReady"))) {
      renderAnalysis();
      return;
    }
    drawLiveChart();
  }

  function drawLiveChart() {
    const canvas = document.getElementById("liveChart");
    if (!canvas || !state.analysis) return;
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth || 320;
    const h = canvas.clientHeight || 92;
    canvas.width = w * dpr;
    canvas.height = h * dpr;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const pts = state.analysis.points;
    const min = Math.min(...pts);
    const max = Math.max(...pts);
    const span = Math.max(0.00001, max - min);
    const xy = pts.map((p, i) => {
      const x = (i / (pts.length - 1)) * w;
      const y = h - 8 - ((p - min) / span) * (h - 18);
      return [x, y];
    });
    const grad = ctx.createLinearGradient(0, 0, 0, h);
    grad.addColorStop(0, "rgba(243,167,56,0.38)");
    grad.addColorStop(1, "rgba(243,167,56,0)");
    ctx.beginPath();
    ctx.moveTo(xy[0][0], h);
    xy.forEach(([x, y]) => ctx.lineTo(x, y));
    ctx.lineTo(xy[xy.length - 1][0], h);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();
    ctx.beginPath();
    xy.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    ctx.strokeStyle = "#f6c453";
    ctx.lineWidth = 2;
    ctx.shadowColor = "rgba(243,167,56,0.7)";
    ctx.shadowBlur = 8;
    ctx.stroke();
    const last = xy[xy.length - 1];
    ctx.beginPath();
    ctx.arc(last[0] - 1, last[1], 3, 0, Math.PI * 2);
    ctx.fillStyle = "#fff4cc";
    ctx.fill();
  }

  function drawSpark(canvas, kind) {
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth || 140;
    const h = canvas.clientHeight || 36;
    canvas.width = w * dpr;
    canvas.height = h * dpr;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const snap = state.snapshot || {};
    if (kind === "range") {
      const bars = snap.ranges && snap.ranges.length ? snap.ranges : [];
      if (!bars.length) return;
      const max = Math.max(...bars);
      const gap = 3;
      const bw = (w - gap * (bars.length - 1)) / bars.length;
      bars.forEach((b, i) => {
        const bh = Math.max(2, (b / max) * (h - 4));
        ctx.fillStyle = "#f0c36a";
        ctx.fillRect(i * (bw + gap), h - bh, bw, bh);
      });
      return;
    }
    const series = kind === "trend" ? snap.m15Closes : kind === "rsi" ? snap.rsiSeries : snap.closes;
    if (!series || series.length < 2) return;
    const min = Math.min(...series);
    const max = Math.max(...series);
    const span = Math.max(0.0000001, max - min);
    ctx.beginPath();
    series.forEach((value, i) => {
      const x = (i / (series.length - 1)) * w;
      const y = h - 4 - ((value - min) / span) * (h - 8);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = "#f6c453";
    ctx.lineWidth = 1.8;
    ctx.stroke();
  }

  function revealSignal() {
    if (state.screen !== "analyzing" && state.screen !== "modal") return;
    clearInterval(analysisTimer);
    if (!state.pendingSignal) return;
    state.signal = state.pendingSignal;
    state.pendingSignal = null;
    state.enterLeft = 5;
    state.tradeLeft = state.tf.sec;
    state.signal.phase = "enter";
    state.screen = "modal";
    render();
    showModal();
    if (!state.frozen) {
      setTimeout(() => closeModalToResult(), 2200);
    }
  }

  function showModal() {
    const sig = state.signal;
    const up = sig.dir === "HIGHER";
    const word = up ? "Higher" : "Lower";
    els.modal.classList.remove("hidden");
    els.modal.innerHTML = `
      <div class="modal-card ${up ? "" : "down"}" id="modalCard">
        <div class="modal-pill">${flagsHtml(state.asset)} ${state.asset.id} · OTC · ${state.tf.id}</div>
        <div class="modal-ring">${arrowSvg(up)}</div>
        <div class="modal-word">${sig.dir}</div>
        <div class="modal-hint">Open "<b class="${up ? "up" : "down"}">${word}</b>" for ${durationPhrase(state.tf)} in Pocket Option</div>
        <div class="enter-pill">◷ Enter within <b id="modalEnter">${fmtClock(state.enterLeft)}</b></div>
        <div class="modal-progress"><i id="modalBar" style="width:${(state.enterLeft / 5) * 100}%"></i></div>
      </div>
    `;
  }

  function closeModalToResult() {
    const card = document.getElementById("modalCard");
    if (card) card.classList.add("shrink");
    setTimeout(() => {
      els.modal.classList.add("hidden");
      els.modal.innerHTML = "";
      state.screen = "result";
      state.tab = "signal";
      render();
    }, 420);
  }

  function openAssetSheet() {
    if (!ASSETS.length) {
      els.assetList.innerHTML = `<div class="unavailable"><p>Market data unavailable</p></div>`;
    } else {
      els.assetList.innerHTML = ASSETS.map(
        (a) => `<button class="asset-item" data-asset="${escapeHtml(a.id)}" type="button">
        ${flagsHtml(a)}
        <span><div class="pair">${escapeHtml(a.id)}</div><div class="meta">${a.open ? "Currencies · OTC" : "Closed · OTC"}</div></span>
      </button>`
      ).join("");
    }
    els.sheetBackdrop.classList.remove("hidden");
    els.assetSheet.classList.remove("hidden");
  }
  function closeSheets() {
    els.sheetBackdrop.classList.add("hidden");
    els.assetSheet.classList.add("hidden");
  }

  function tickTimers() {
    if (state.frozen) return;
    if (state.signal && (state.screen === "result" || state.screen === "modal") && state.signal.phase === "enter") {
      state.enterLeft -= 1;
      if (state.enterLeft <= 0) {
        state.enterLeft = 0;
        state.signal.phase = "progress";
        state.tradeLeft = state.tf.sec;
      }
      refreshTimers();
    } else if (state.signal && state.screen === "result" && state.signal.phase === "progress") {
      state.tradeLeft -= 1;
      if (state.tradeLeft <= 0) {
        state.tradeLeft = 0;
        state.signal.phase = "finished";
        settleTrade();
      }
      refreshTimers();
    }
    const clock = document.getElementById("liveClock");
    if (clock) clock.textContent = nowUtcPlus1();
  }

  function refreshTimers() {
    if (state.screen === "result" && state.tab === "signal" && state.signal) {
      const box = document.querySelector(".dir-status");
      if (box) box.outerHTML = statusHtml(state.signal);
    }
    const modalEnter = document.getElementById("modalEnter");
    const modalBar = document.getElementById("modalBar");
    if (modalEnter) modalEnter.textContent = fmtClock(state.enterLeft);
    if (modalBar) modalBar.style.width = `${(state.enterLeft / 5) * 100}%`;
  }

  async function settleTrade() {
    if (!state.signal || !state.asset) return;
    try {
      const quote = await apiGet(`/api/quote?symbol=${encodeURIComponent(state.asset.symbol)}`);
      const entry = state.signal.entryPrice;
      const exit = quote.price;
      state.signal.exitPrice = exit;
      const point = state.snapshot && state.snapshot.point ? state.snapshot.point : 0.0001;
      const pts = Math.round((exit - entry) / point);
      const movedUp = exit > entry;
      const movedDown = exit < entry;
      const won = (state.signal.dir === "HIGHER" && movedUp) || (state.signal.dir === "LOWER" && movedDown);
      if (!movedUp && !movedDown) state.signal.outcome = "flat";
      else state.signal.outcome = `${won ? "with signal" : "against signal"} ${pts > 0 ? "+" : ""}${pts} pts`;
      if (state.screen === "result" && state.tab === "signal") render();
    } catch (_) {
      state.signal.outcome = "exit price unavailable";
      if (state.screen === "result" && state.tab === "signal") render();
    }
  }

  async function bootMarket() {
    state.loading = true;
    state.marketError = "";
    renderPresence();
    render();
    try {
      const listed = await apiGet("/api/symbols");
      ASSETS = (listed.symbols || []).map(assetFromSymbol);
      if (!ASSETS.length) throw new Error("Market data unavailable");
      const preferred = ASSETS.find((a) => a.id === "EUR/USD" && a.open) || ASSETS.find((a) => a.open) || ASSETS[0];
      state.asset = preferred;
      const snap = await apiGet(`/api/snapshot?symbol=${encodeURIComponent(state.asset.symbol)}`);
      state.snapshot = snap;
      state.asset.price = snap.price;
      state.asset.digits = snap.digits;
      state.signal = signalFromSnapshot(snap, "finished");
      state.screen = "result";
      state.loading = false;
      state.marketError = "";
    } catch (err) {
      state.loading = false;
      state.marketError = err.message || "Market data unavailable";
      state.signal = null;
    }
    renderPresence();
    render();
  }

  function bindChrome() {
    document.querySelectorAll(".tab").forEach((tab) => {
      tab.onclick = () => {
        haptic("light");
        state.tab = tab.dataset.tab;
        render();
      };
    });
    els.refreshBtn.onclick = () => {
      haptic("light");
      bootMarket();
    };
    els.themeBtn.onclick = () => haptic("light");
    els.presenceBtn.onclick = () => haptic("light");
    els.sheetBackdrop.onclick = closeSheets;
    els.assetList.onclick = (e) => {
      const btn = e.target.closest("[data-asset]");
      if (!btn) return;
      haptic("light");
      state.asset = ASSETS.find((a) => a.id === btn.dataset.asset) || state.asset;
      closeSheets();
      if (state.screen === "config") render();
      else bootMarketForAsset();
    };
    els.watermark.textContent = CFG.BOT_HANDLE;
    document.title = CFG.APP_NAME;
  }

  async function bootMarketForAsset() {
    if (!state.asset) return bootMarket();
    state.loading = true;
    state.marketError = "";
    render();
    try {
      const snap = await apiGet(`/api/snapshot?symbol=${encodeURIComponent(state.asset.symbol)}`);
      state.snapshot = snap;
      state.asset.price = snap.price;
      state.asset.digits = snap.digits;
      state.signal = signalFromSnapshot(snap, "finished");
      state.screen = "result";
      state.loading = false;
    } catch (err) {
      state.loading = false;
      state.marketError = err.message || "Market data unavailable";
      state.signal = null;
    }
    renderPresence();
    render();
  }

  function boot() {
    setupTelegram();
    bindChrome();
    const preview = new URLSearchParams(location.search).get("state");
    if (preview === "account") state.tab = "account";
    if (preview === "help") state.tab = "help";
    renderPresence();
    render();
    bootMarket();
    setInterval(tickTimers, 1000);
    window.addEventListener("resize", () => {
      if (state.screen === "analyzing") {
        drawLiveChart();
        document.querySelectorAll("[data-spark]").forEach((cv) => drawSpark(cv, cv.dataset.spark));
      }
    });
  }

  boot();
})();
