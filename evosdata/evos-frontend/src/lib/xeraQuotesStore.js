// XERA discount for EVERY bundle, fetched once when EVOSDATA opens and kept for 60 seconds, so choosing a bundle
// shows its discount straight away instead of asking the server again for each one.
// It is only what the screen shows: the server checks the real balance again when the customer pays.
import API from "../api";

const TTL_MS = 60 * 1000;
let cache = null;      // { uid, at, data }
let inflight = null;   // { uid, promise }

export const quoteKey = (network, bundle) => `${String(network || "").toUpperCase()}|${bundle}`;

export function clearXeraQuotes() { cache = null; inflight = null; }

export function peekXeraQuotes(uid) {
  return cache && cache.uid === uid && Date.now() - cache.at < TTL_MS ? cache.data : null;
}

// Resolves with the server answer, or null when it could not be loaded (callers then ask for one bundle instead).
export function loadXeraQuotes(uid, force = false) {
  if (!uid) return Promise.resolve(null);
  if (!force) {
    const hit = peekXeraQuotes(uid);
    if (hit) return Promise.resolve(hit);
    if (inflight && inflight.uid === uid) return inflight.promise;
  }
  const promise = API.get("/xera-discount/quotes", {
    params: { user_id: uid },
    headers: { "X-User-Token": localStorage.getItem("userToken") || "" },
  })
    .then((res) => {
      const data = res.data || null;
      if (data && !data.unavailable && (data.enabled === false || data.quotes)) {
        cache = { uid, at: Date.now(), data };
        return data;
      }
      return null;
    })
    .catch(() => null)
    .finally(() => { if (inflight && inflight.promise === promise) inflight = null; });
  inflight = { uid, promise };
  return promise;
}
