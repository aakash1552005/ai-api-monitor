/**
 * Same-origin Cloudflare Pages Function proxy for AI API Monitor live snapshot.
 * - Fetches data/latest.json from GitHub data branch using a bounded 4s timeout.
 * - Enforces 1 MB max body size guard (prevents unbounded heap buffering).
 * - Validates schema keys before returning and strips/ignores CORS & X-Forwarded-Host.
 */

const MAX_BYTES = 1048576;
const UPSTREAM_TIMEOUT_MS = 4000;
const REPO_PATTERN = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;

const SECURITY_HEADERS = {
  "Content-Type": "application/json; charset=utf-8",
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
  "Referrer-Policy": "strict-origin-when-cross-origin",
  "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
  "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
  "X-Robots-Tag": "noindex",
};

function jsonResponse(payload, status, cacheControl) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      ...SECURITY_HEADERS,
      "Cache-Control": cacheControl,
    },
  });
}

function errorResponse(code, status = 502) {
  return jsonResponse({ error: code }, status, "no-store");
}

export async function onRequestGet({ env }) {
  const repo =
    typeof env?.GITHUB_REPO === "string" && REPO_PATTERN.test(env.GITHUB_REPO)
      ? env.GITHUB_REPO
      : "aakash1552005/ai-api-monitor";

  const upstreamUrl = `https://raw.githubusercontent.com/${repo}/data/latest.json`;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), UPSTREAM_TIMEOUT_MS);

  let upstream;
  try {
    upstream = await fetch(upstreamUrl, {
      signal: controller.signal,
      headers: {
        Accept: "application/json",
        "User-Agent": "ai-api-monitor-pages-proxy/3.0",
      },
    });
  } catch (err) {
    clearTimeout(timer);
    console.error(JSON.stringify({ event: "upstream_fetch_failed", detail: String(err) }));
    return errorResponse("upstream_unavailable", 502);
  }
  clearTimeout(timer);

  if (!upstream.ok) {
    console.error(JSON.stringify({ event: "upstream_http_error", status: upstream.status }));
    return errorResponse("upstream_unavailable", 502);
  }

  const contentLength = Number(upstream.headers.get("Content-Length") || "0");
  if (Number.isFinite(contentLength) && contentLength > MAX_BYTES) {
    console.error(JSON.stringify({ event: "upstream_payload_too_large", bytes: contentLength }));
    return errorResponse("upstream_payload_too_large", 502);
  }

  let rawText;
  try {
    rawText = await upstream.text();
  } catch {
    return errorResponse("upstream_unavailable", 502);
  }

  if (rawText.length > MAX_BYTES) {
    return errorResponse("upstream_payload_too_large", 502);
  }

  let parsed;
  try {
    parsed = JSON.parse(rawText);
  } catch {
    return errorResponse("upstream_invalid_json", 502);
  }

  if (
    !parsed ||
    typeof parsed !== "object" ||
    typeof parsed.schema_version !== "string" ||
    typeof parsed.generated_at !== "string" ||
    !Array.isArray(parsed.providers)
  ) {
    return errorResponse("upstream_invalid_schema", 502);
  }

  return jsonResponse(parsed, 200, "public, max-age=60, stale-while-revalidate=300");
}
