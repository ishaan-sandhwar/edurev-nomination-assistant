// One address for the portal that survives a tunnel restart.
//
// The hub runs a quick Cloudflare tunnel, whose random name changes every time
// cloudflared starts. scripts/stable_link.py tells this Worker the new name, signed
// with a secret only the two of them hold, and the Worker sends every visitor on to
// it. It redirects and never proxies: the portal's rate limits and sign-in lockouts
// count each visitor by their own address, and a proxy would make every visitor look
// like this Worker. No page, document or password passes through here.

// A quick tunnel's name: several words joined by hyphens, so api.trycloudflare.com
// (cloudflared's own endpoint) and any other host can never be stored.
const TUNNEL = /^https:\/\/[a-z0-9]+(?:-[a-z0-9]+)+\.trycloudflare\.com$/;
const UPDATE_PATH = "/__link";
const RECORD_KEY = "current";
// A signed update older or newer than this is refused, so a captured one goes stale.
const MAX_SKEW_SECONDS = 300;
const MAX_BODY_BYTES = 1024;
const SIGNATURE = /^[0-9a-f]{64}$/;

const PLAIN = { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" };

function reply(status, text) {
  return new Response(text, { status, headers: PLAIN });
}

function hexToBytes(hex) {
  const bytes = new Uint8Array(hex.length / 2);
  for (let index = 0; index < bytes.length; index += 1) {
    bytes[index] = parseInt(hex.slice(index * 2, index * 2 + 2), 16);
  }
  return bytes;
}

// Constant-time HMAC-SHA256 check of "<ts>\n<url>" under the shared key.
async function signedByHub(key, ts, url, signature) {
  const encoder = new TextEncoder();
  const hmacKey = await crypto.subtle.importKey(
    "raw", encoder.encode(key), { name: "HMAC", hash: "SHA-256" }, false, ["verify"],
  );
  return crypto.subtle.verify("HMAC", hmacKey, hexToBytes(signature), encoder.encode(`${ts}\n${url}`));
}

async function update(request, env) {
  if (request.method !== "POST") return reply(405, "Method not allowed");
  const key = (env.LINK_KEY ?? "").trim();
  if (!key) return reply(503, "This link has no key set yet");
  const declared = Number(request.headers.get("Content-Length") ?? "0");
  if (declared > MAX_BODY_BYTES) return reply(413, "Too large");
  const body = await request.text();
  if (body.length > MAX_BODY_BYTES) return reply(413, "Too large");

  let payload;
  try {
    payload = JSON.parse(body);
  } catch {
    return reply(400, "Bad request");
  }
  const { url, ts, sig } = payload ?? {};
  if (typeof url !== "string" || !TUNNEL.test(url)) return reply(400, "Bad request");
  if (!Number.isSafeInteger(ts) || typeof sig !== "string" || !SIGNATURE.test(sig)) {
    return reply(400, "Bad request");
  }
  if (!(await signedByHub(key, ts, url, sig))) return reply(403, "Forbidden");
  if (Math.abs(Math.floor(Date.now() / 1000) - ts) > MAX_SKEW_SECONDS) {
    return reply(403, "Stale: check the clock on the machine sending it");
  }

  const previous = await env.LINK.get(RECORD_KEY, "json");
  if (previous && Number.isSafeInteger(previous.ts) && ts <= previous.ts) {
    return reply(409, "Older than the link already set");
  }
  await env.LINK.put(RECORD_KEY, JSON.stringify({ url, ts }));
  return reply(200, "ok");
}

const WAITING_PAGE = `<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="20">
<title>EDU Revolution portal</title></head>
<body style="font-family: system-ui, sans-serif; max-width: 32rem; margin: 4rem auto; padding: 0 1rem; line-height: 1.5">
<h1 style="font-size: 1.4rem">The portal is starting</h1>
<p>The server is restarting. This page tries again by itself every 20 seconds.</p>
</body></html>`;

function waiting() {
  return new Response(WAITING_PAGE, {
    status: 503,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Cache-Control": "no-store",
      "Retry-After": "20",
      "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
    },
  });
}

export default {
  async fetch(request, env) {
    const address = new URL(request.url);
    if (address.pathname === UPDATE_PATH) return update(request, env);
    if (request.method !== "GET" && request.method !== "HEAD") return reply(405, "Method not allowed");

    const record = await env.LINK.get(RECORD_KEY, "json");
    if (!record || typeof record.url !== "string" || !TUNNEL.test(record.url)) return waiting();
    // The stored value is only ever scheme + host, so the path cannot change the host.
    return new Response(null, {
      status: 302,
      headers: {
        Location: `${record.url}${address.pathname}${address.search}`,
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
      },
    });
  },
};
