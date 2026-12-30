# Grok Trading Mini App

Public Telegram Mini App for Pocket Option OTC pairs. The Node server serves the pages and proxies OTCharts. `OTCHARTS_API_KEY` stays on the server and is never sent to the browser.

The repository root `render.yaml` is the existing Telegram bot service. This folder has its own Blueprint at `miniapp/render.yaml`. When creating that Blueprint in Render, set the Blueprint file path to `miniapp/render.yaml`.

## Render

- Build command: `npm install`
- Start command: `node server.js`
- Health check path: `/api/health`
- Environment variable: `OTCHARTS_API_KEY`

If the key is missing or OTCharts is unreachable, the app shows **Market data unavailable** and does not invent prices.

## Run locally

```bash
OTCHARTS_API_KEY=your_key PORT=10000 node server.js
```

## Signal rule

For the selected pair the server loads M1 and M15 candles, then:

- 15-minute trend: latest M15 close versus the close 4 bars earlier
- Support / resistance: nearest of the 20-bar M1 low and high, distance in points
- RSI(14) on M1 closes
- 5-minute range: high-low span of the last 5 M1 bars, in points

HIGHER / LOWER is a score: 15-minute trend counts double, RSI above 55 or below 45 adds a momentum vote, and price sitting on support or resistance adds a level vote. Confidence rises when those readings agree. After the trade timer, the exit price is the latest M1 close.

## OTCharts

- `GET /v1/symbols?venue=otc`
- `GET /v1/candles?venue=otc&symbol=EURUSD_otc&tf=60`
- `GET /v1/candles?venue=otc&symbol=EURUSD_otc&tf=900`

Auth is `Authorization: Bearer` on the server only.
