import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

const ROOT = path.resolve(import.meta.dirname, "..");

async function loadHandler() {
  const modPath = path.join(ROOT, "functions", "api", "latest.json.js");
  return await import(`file://${modPath}?v=${Date.now()}`);
}

test("valid upstream snapshot returns same-origin JSON with safe caching and no CORS reflection", async () => {
  const { onRequestGet } = await loadHandler();
  const samplePayload = {
    schema_version: "3.0",
    generated_at: "2026-12-20T12:00:00Z",
    providers: [],
  };

  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    assert.match(String(url), /^https:\/\/raw\.githubusercontent\.com\/.+\/data\/latest\.json$/);
    assert.equal(init?.headers?.Accept, "application/json");
    return new Response(JSON.stringify(samplePayload), {
      status: 200,
      headers: { "Content-Type": "text/plain; charset=utf-8" },
    });
  };

  try {
    const req = new Request("https://ai-api-monitor.pages.dev/api/latest.json", {
      headers: {
        Origin: "https://evil-probe.invalid",
        "X-Forwarded-Host": "cache-probe.invalid",
      },
    });
    const res = await onRequestGet({
      request: req,
      env: { GITHUB_REPO: "aakash1552005/ai-api-monitor" },
    });

    assert.equal(res.status, 200);
    assert.equal(res.headers.get("Content-Type"), "application/json; charset=utf-8");
    assert.equal(res.headers.get("X-Content-Type-Options"), "nosniff");
    assert.equal(res.headers.get("X-Frame-Options"), "DENY");
    assert.match(res.headers.get("Strict-Transport-Security") || "", /max-age=31536000/);
    assert.match(res.headers.get("Content-Security-Policy") || "", /default-src 'none'/);
    assert.equal(res.headers.get("Cache-Control"), "public, max-age=60, stale-while-revalidate=300");
    assert.equal(res.headers.get("Access-Control-Allow-Origin"), null);

    const parsed = await res.json();
    assert.equal(parsed.schema_version, "3.0");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("rejects non-JSON HTML upstream error pages with 502 no-store", async () => {
  const { onRequestGet } = await loadHandler();
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response("<html><body>GitHub Error</body></html>", {
      status: 200,
      headers: { "Content-Type": "text/html" },
    });

  try {
    const req = new Request("https://ai-api-monitor.pages.dev/api/latest.json");
    const res = await onRequestGet({ request: req, env: {} });
    assert.equal(res.status, 502);
    assert.equal(res.headers.get("Cache-Control"), "no-store");
    const body = await res.json();
    assert.equal(body.error, "upstream_invalid_json");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("fails closed with 502 on upstream fetch rejection or timeout", async () => {
  const { onRequestGet } = await loadHandler();
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => {
    throw new DOMException("The operation was aborted", "AbortError");
  };

  try {
    const req = new Request("https://ai-api-monitor.pages.dev/api/latest.json");
    const res = await onRequestGet({ request: req, env: {} });
    assert.equal(res.status, 502);
    assert.equal(res.headers.get("Cache-Control"), "no-store");
    const body = await res.json();
    assert.equal(body.error, "upstream_unavailable");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("rejects oversized upstream response bodies before JSON parsing", async () => {
  const { onRequestGet } = await loadHandler();
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response('{"schema_version":"3.0","generated_at":"2026-12-20T00:00:00Z","providers":[]}', {
      status: 200,
      headers: { "Content-Length": "5000000" },
    });

  try {
    const req = new Request("https://ai-api-monitor.pages.dev/api/latest.json");
    const res = await onRequestGet({ request: req, env: {} });
    assert.equal(res.status, 502);
    assert.equal(res.headers.get("Cache-Control"), "no-store");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Cloudflare _routes.json and _headers enforce quota isolation and strict CSP", () => {
  const routesRaw = fs.readFileSync(path.join(ROOT, "dashboard", "_routes.json"), "utf8");
  const routes = JSON.parse(routesRaw);
  assert.deepEqual(routes, {
    version: 1,
    include: ["/api/latest.json"],
    exclude: [],
  });

  const headersRaw = fs.readFileSync(path.join(ROOT, "dashboard", "_headers"), "utf8");
  assert.match(headersRaw, /X-Frame-Options:\s*DENY/);
  assert.match(headersRaw, /X-Content-Type-Options:\s*nosniff/);
  assert.match(headersRaw, /script-src\s+'self'/);
  assert.match(headersRaw, /connect-src\s+'self'/);
  assert.match(headersRaw, /object-src\s+'none'/);
  assert.match(headersRaw, /base-uri\s+'self'/);
  assert.match(headersRaw, /form-action\s+'none'/);
  assert.match(headersRaw, /frame-ancestors\s+'none'/);

  const notFoundHtml = fs.readFileSync(path.join(ROOT, "dashboard", "404.html"), "utf8");
  assert.doesNotMatch(notFoundHtml, /style\s*=/i);
  assert.doesNotMatch(notFoundHtml, /<script/i);

  const secTxt = fs.readFileSync(path.join(ROOT, "dashboard", ".well-known", "security.txt"), "utf8");
  assert.match(secTxt, /Contact:\s*https:\/\//);
  assert.match(secTxt, /Expires:\s*20\d{2}-\d{2}-\d{2}T/);
});

test("dashboard HTML/JS satisfy strict CSP, XSS-safe DOM, and matching element IDs", () => {
  const html = fs.readFileSync(path.join(ROOT, "dashboard", "index.html"), "utf8");
  const js = fs.readFileSync(path.join(ROOT, "dashboard", "app.js"), "utf8");
  const css = fs.readFileSync(path.join(ROOT, "dashboard", "style.css"), "utf8");

  // Strict CSP: no inline event handlers, no inline style=, no inline script code.
  assert.doesNotMatch(html, /style\s*=/i);
  assert.doesNotMatch(html, /<script(?![^>]*\bsrc=)[^>]*>[\s\S]*?\S/i);
  // No accidental raw markdown backticks left in static HTML copy.
  assert.doesNotMatch(html, /`/);
  assert.match(html, /<script defer src="\/vendor\/chart\.umd\.min\.js"><\/script>/);
  assert.match(html, /<script defer src="\/app\.js"><\/script>/);
  assert.ok(fs.existsSync(path.join(ROOT, "dashboard", "vendor", "chart.umd.min.js")));
  assert.ok(fs.existsSync(path.join(ROOT, "dashboard", "favicon.svg")));

  // XSS safety: app.js must never assign innerHTML.
  assert.doesNotMatch(js, /\.innerHTML\s*=/);

  // Accessibility & reduced motion markers.
  assert.match(css, /prefers-color-scheme:\s*dark/);
  assert.match(css, /prefers-reduced-motion:\s*reduce/);
  assert.match(css, /tabular-nums/);

  // Every getElementById(...) in app.js must exist in index.html.
  const idMatches = [...js.matchAll(/getElementById\("([^"]+)"\)/g)].map((m) => m[1]);
  assert.ok(idMatches.length > 0);
  for (const id of idMatches) {
    assert.match(html, new RegExp(`id="${id}"`), `Missing id="${id}" in dashboard/index.html`);
  }
});
