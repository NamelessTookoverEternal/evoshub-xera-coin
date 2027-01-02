import { useEffect, useState, useRef } from "react";
import API, { verifyNumber } from "../api";
import { asset } from "../lib/basePath";
import { getCachedPrices, subscribePrices, refreshPrices, startAutoRefresh } from "../lib/pricesStore";
import LaneStrip from "../components/LaneStrip";
import { userApi } from "../lib/userApi";
import { loadXeraQuotes, clearXeraQuotes, quoteKey } from "../lib/xeraQuotesStore";
import { hubSignInUrl } from "../lib/hubSession";
import { IS_HUB_MOUNT } from "../lib/basePath";
import { isGhanaPhone, toGhanaPhone, GHANA_ONLY_MSG } from "../lib/ghanaPhone";

import FloatingSupport from "../components/FloatingSupport";
export default function Shop({ setPage } = {}) {
  const [step, setStep] = useState(1);
  const [network, setNetwork] = useState("");
  const [bundle, setBundle] = useState("");
  const [bundlePrice, setBundlePrice] = useState(0);
  const [phone, setPhone] = useState("");
  const [email, setEmail] = useState(localStorage.getItem("email") || "");
  const [prices, setPrices] = useState(getCachedPrices); // instant: saved copy / build snapshot
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [pendingMsg, setPendingMsg] = useState(""); // ← new
  const [agree, setAgree] = useState(false);
  const [chatOpen, setChatOpen] = useState(false);
  const [verifyInfo, setVerifyInfo] = useState(null); // { checked, servable, recommendation, message }
  const [verifying, setVerifying] = useState(false);
  const [verifyTimedOut, setVerifyTimedOut] = useState(false); // watchdog: unblocks Buy if check is slow
  const [showVerifyResult, setShowVerifyResult] = useState(false); // popup stays up until the user proceeds or cancels
  const resultTimerRef = useRef(null);

  const user = JSON.parse(localStorage.getItem("user") || "{}");
  const user_id = (user?.id && localStorage.getItem("userToken")) ? user.id : null;   // no token = treat as guest (stale login)

  // ── XERA discount (hidden unless the server says it is switched on) ──
  const [xeraQuote, setXeraQuote] = useState(null);   // server answer for this bundle
  const [xeraState, setXeraState] = useState("loading");   // loading | ready | off | failed  (keeps the strip in place instead of popping in)
  const [xeraNote, setXeraNote] = useState("");          // "no_discount" = signed in, but this bundle has no XERA discount
  const staleLogin = !!user?.id && !user_id;            // an account is saved on this phone but its login token is gone
  const [quoteTick, setQuoteTick] = useState(0);            // bump to ask the server again ("Try again")
  const [hideOffer, setHideOffer] = useState(() => { try { return localStorage.getItem("evos_xera_hide_offer") === "1"; } catch { return false; } });
  const [offerOpen, setOfferOpen] = useState(false);        // "Use your XERA discount?" popup when tapping Pay
  const [offerTick, setOfferTick] = useState(false);        // "Don't show this again" ticked
  const [continueAfterOffer, setContinueAfterOffer] = useState(false);
  const xeraSeen = (() => { try { return localStorage.getItem("evos_xera_seen") === "1"; } catch { return false; } })();
  // Saved on the account (best effort): a failed save never blocks an order, this browser still remembers the choice.
  const savePref = (body) => {
    if (!user_id) return;
    API.post("/wallet/xera-pref", { user_id, ...body }, { headers: { "X-User-Token": localStorage.getItem("userToken") || "" } }).catch(() => {});
  };
  // Fixed discount strip with three choices (remembered on this device):
  //   always = every order until the XERA runs out   |   once = this order only   |   off = no discount
  // "Every order" / "Off" are saved. "Just this one" is not: the next bundle goes back to the saved choice.
  // If the balance is too low the discount is simply not applied; it switches back on by itself when XERA is enough.
  const readSaved = () => {
    try {
      const m = localStorage.getItem("evos_xera_mode");
      if (m === "always" || m === "off") return m;
      if (localStorage.getItem("evos_xera_on") === "1" || localStorage.getItem("evos_xera_pref") === "always") return "always";   // carry over older choices
    } catch { /* ignore */ }
    return "off";
  };
  const [xeraMode, setXeraMode] = useState(readSaved);   // always | once | off
  const chooseXera = (m) => {
    setXeraMode(m);
    if (m !== "once") {
      try { localStorage.setItem("evos_xera_mode", m); } catch { /* ignore */ }
      savePref({ mode: m });
    }
  };
  const useXera = xeraMode === "always" || xeraMode === "once";

  useEffect(() => { setXeraMode((m) => (m === "once" ? readSaved() : m)); }, [network, bundle]);   // eslint-disable-line react-hooks/exhaustive-deps

  // The account's saved choice wins over what this browser remembers, so it follows the customer across devices.
  useEffect(() => {
    if (!user_id) return undefined;
    let cancelled = false;
    API.get("/wallet/xera-pref", { params: { user_id }, headers: { "X-User-Token": localStorage.getItem("userToken") || "" } })
      .then((res) => {
        if (cancelled || res.data?.status !== "ok") return;
        const m = res.data.mode;
        if (m === "always" || m === "off") {
          setXeraMode((cur) => (cur === "once" ? cur : m));
          try { localStorage.setItem("evos_xera_mode", m); } catch { /* ignore */ }
        }
        if (typeof res.data.hide_popup === "boolean") {
          setHideOffer(res.data.hide_popup);
          try { localStorage.setItem("evos_xera_hide_offer", res.data.hide_popup ? "1" : "0"); } catch { /* ignore */ }
        }
      })
      .catch(() => { /* keep this browser's own saved choice */ });
    return () => { cancelled = true; };
  }, [user_id]);

  // EVOSDATA just opened: work out the discount for every bundle once, in the background.
  useEffect(() => { if (user_id) loadXeraQuotes(user_id); }, [user_id]);

  useEffect(() => {
    setXeraQuote(null);
    setXeraNote("");
    if (!user_id || !network || !bundle || !(Number(bundlePrice) > 0)) { setXeraState("off"); return undefined; }
    setXeraState("loading");
    let cancelled = false;
    let timer = null;
    const ask = async (tries, force) => {
      try {
        let data = null;
        // Normally the answer for every bundle was fetched once when EVOSDATA opened, so there is no wait here.
        const all = await loadXeraQuotes(user_id, force);
        if (cancelled) return;
        if (all) {
          if (all.enabled === false) { setXeraState("off"); return; }
          data = all.quotes?.[quoteKey(network, bundle)] || null;
          if (!data) { setXeraNote("no_discount"); setXeraState("off"); return; }         // no discount on this bundle
        } else {
          // The all-bundles answer was not available: ask for this one bundle, as before.
          const res = await API.get("/xera-discount/quote", {
            params: { network, bundle, user_id },
            headers: { "X-User-Token": localStorage.getItem("userToken") || "" },
          });
          if (cancelled) return;
          data = res.data;
          if (!data?.enabled) { setXeraState("off"); return; }
        }
        try { localStorage.setItem("evos_xera_seen", "1"); } catch { /* ignore */ }
        setXeraQuote(data);
        if (data.reason === "unavailable") {
          // The server could not look the discount up for a moment: ask again quietly (twice at most).
          if (tries > 0) timer = setTimeout(() => ask(tries - 1, true), 3000);
          else setXeraState("failed");
          return;
        }
        setXeraState("ready");
      } catch {
        if (cancelled) return;
        if (tries > 0) timer = setTimeout(() => ask(tries - 1, true), 3000);
        else setXeraState("failed");   // quote is optional: the normal price still works
      }
    };
    ask(2, quoteTick > 0);
    return () => { cancelled = true; if (timer) clearTimeout(timer); };
  }, [user_id, network, bundle, bundlePrice, quoteTick]);

  const xeraOn = !!(useXera && xeraQuote?.eligible);

  // Server-side price info (kept for the fee percentage used by the XERA fallback below).
  const [psInfo, setPsInfo] = useState(null);
  useEffect(() => {
    setPsInfo(null);
    if (!network || !bundle) return undefined;
    let cancelled = false;
    API.get("/wallet/price", { params: { network, bundle } })
      .then((res) => { if (!cancelled && res.data?.status === "ok") setPsInfo(res.data); })
      .catch(() => { /* falls back to the base price below */ });
    return () => { cancelled = true; };
  }, [network, bundle, bundlePrice]);
  // Fallback only (XERA-discounted price + fee when the wallet answer is missing): half-up rounding, same as the server.
  // Same rule as the server: the fee may eat at most half the discount, so Paystack is never dearer than the table price.
  const capFee = (final, list) => {
    const f = Number(final), l = Number(list);
    if (!(l > f)) return withFee(f);
    return Math.max(f, Math.min(withFee(f), Math.round((l - (l - f) / 2) * 100) / 100, Math.round((l - 0.01) * 100) / 100));
  };
  const withFee = (x) => Math.round(Number(x) * (1 + Number(psInfo?.surcharge_percent ?? 3) / 100) * 100 + 1e-6) / 100;

  // ── Wallet: the "scan". Asks the server if the wallet can pay (with or without the XERA discount). ──
  const [wallet, setWallet] = useState(null);          // server answer for this bundle
  const [walletErr, setWalletErr] = useState("");       // why the wallet could not be checked (shown, never silent)
  const [shortPopup, setShortPopup] = useState(null);  // { balance, needed } when the wallet can't cover the order
  const [done, setDone] = useState(null);              // wallet order confirmation
  const [payChoice, setPayChoice] = useState("wallet");  // wallet | paystack
  const [showEmail, setShowEmail] = useState(false);     // email box is tucked away until asked for
  const [myBalance, setMyBalance] = useState(null);      // balance shown in the wallet chip on the first screens

  useEffect(() => {
    if (!user_id) { setMyBalance(null); return undefined; }
    let off = false;
    (async () => {
      const r = await userApi(user, `/wallet/me?user_id=${user_id}`);
      if (!off && r.ok && r.data?.status === "ok") setMyBalance(Number(r.data.balance));
    })();
    return () => { off = true; };
  }, [user_id, done]);   // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    setWallet(null);
    setWalletErr("");
    if (!user_id || !network || !bundle || !(Number(bundlePrice) > 0)) return undefined;
    let cancelled = false;
    (async () => {
      try {
        const res = await API.get("/wallet/quote", {
          params: { user_id, network, bundle },
          headers: { "X-User-Token": localStorage.getItem("userToken") || "" },
        });
        if (!cancelled && res.data?.status === "ok") setWallet(res.data);
      } catch (e) {
        if (cancelled) return;
        const code = e?.response?.status;
        if (code === 401 || code === 403) return;   // expired login: show nothing, they can still pay by Paystack
        setWalletErr("Wallet could not be checked right now. You can still pay with Paystack.");
      }
    })();
    return () => { cancelled = true; };
  }, [user_id, network, bundle, bundlePrice]);

  // Normal price (guest or signed in, no XERA discount) = the exact table price, no fee.
  // Only an XERA-discounted order pays discounted price + the Paystack fee.
  const payAmount = (user_id && xeraOn)
    ? Number(wallet?.paystack_price_with_xera ?? capFee(xeraQuote.final_price, xeraQuote.list_price))
    : Number(bundlePrice);
  const walletAmount = wallet ? Number(xeraOn ? (wallet.wallet_price_with_xera ?? wallet.wallet_price) : wallet.wallet_price) : 0;
  // One stable number: no flicker between fee-added guesses while the server answers.
  const priceReady = !user_id || !!wallet || !!walletErr;
  const shownAmount = !user_id ? Number(bundlePrice) : wallet ? walletAmount : walletErr ? payAmount : Number(bundlePrice);
  const walletEnough = !!wallet && (xeraOn && wallet.enough_with_xera !== null ? wallet.enough_with_xera : wallet.enough);
  const walletBalance = wallet ? Number(wallet.balance) : 0;
  // Wallet or Paystack is chosen on the checkout screen itself. The wallet is used only when it can really cover the order.
  const payWithWallet = !!wallet && walletEnough && payChoice === "wallet";
  const dueNow = payWithWallet ? walletAmount : payAmount;
  useEffect(() => {
    const saved = localStorage.getItem("selectedNetwork");
    if (saved) {
      setNetwork(saved);
      setStep(2);
      localStorage.removeItem("selectedNetwork");
    }

    // Background refresh: the saved list is already on screen; this only swaps it if prices,
    // stock or a new bundle size changed on the server.
    const off = subscribePrices(setPrices);
    refreshPrices();
    const stop = startAutoRefresh(60000);   // stock can change while the page is open
    return () => { off(); stop(); };
  }, []);

  const OUT_OF_STOCK = [];
  const isOutOfStock = (name) => OUT_OF_STOCK.includes(name);

  // MashUp: what each package contains (data, minutes, SMS, validity), from our backend.
  const [mashInfo, setMashInfo] = useState({});
  useEffect(() => {
    if (network !== "MASHUP") return;
    API.get("/mashup/packages").then((r) => {
      const m = {};
      (r.data?.packages || []).forEach((p) => { m[p.bundle] = p; });
      setMashInfo(m);
    }).catch(() => {});
  }, [network]);
  const mashText = (p) => {
    if (!p) return "";
    const bits = [];
    if (p.mb) bits.push(p.mb >= 1024 ? `${(p.mb / 1024).toFixed(p.mb % 1024 ? 1 : 0)}GB` : `${p.mb}MB`);
    if (p.onnetMins) bits.push(`${p.onnetMins} min MTN`);
    if (p.offnetMins) bits.push(`${p.offnetMins} min other`);
    if (p.sms) bits.push(`${p.sms} SMS`);
    if (p.validityDays) bits.push(`${p.validityDays} days`);
    return bits.join(" · ");
  };

  const bundles = prices
    .filter((p) => p.network === network)
    .sort((a, b) => Number(a.price) - Number(b.price));

  const validPhone = (num) => isGhanaPhone(num);

  // Informational-only pre-check — never blocks a purchase, just warns.
  // Fired once, on submit (see handleBuy) rather than as-you-type, so the
  // scarce 2-checks/minute vendor quota is spent on real checkout attempts
  // instead of being burned by every keystroke.
  const checkNumber = async (num) => {
    if (network !== "MTN" || !validPhone(num)) return null;
    setVerifying(true);
    setVerifyTimedOut(false);
    if (resultTimerRef.current) clearTimeout(resultTimerRef.current);
    setShowVerifyResult(false);
    try {
      const res = await verifyNumber(num, network); // 7s timeout, see api.js
      setVerifyInfo(res.data);
      if (res.data?.known_number) return res.data;   // delivered to this number before: no popup, straight to payment
      // Keep the result up until the user acts on it (Proceed/Cancel) —
      // this is no longer a passive toast, it's the gate before payment.
      setShowVerifyResult(true);
      return res.data;
    } catch {
      setVerifyInfo(null);
      setShowVerifyResult(true);
      return null;
    } finally {
      setVerifying(false);
    }
  };

  // Watchdog: pure safety net in case the request hangs outside axios's own
  // control. Set comfortably past verifyNumber's 12s timeout (see api.js) so
  // it never fires before the real check has a chance to resolve — firing
  // early would flash the popup away and briefly re-enable Pay mid-check.
  useEffect(() => {
    if (!verifying) return;
    const t = setTimeout(() => setVerifyTimedOut(true), 13000);
    return () => clearTimeout(t);
  }, [verifying]);

  // True only while we should keep the Buy button hidden behind the popup.
  const checkingBlocking = verifying && !verifyTimedOut;

  const handleBuy = async () => {
    setError("");
    setPendingMsg("");
    if (!network || !bundle) { setError("Select network and bundle"); return; }
    if (!phone) { setError("Enter phone number"); return; }
    if (!validPhone(phone)) { setError(GHANA_ONLY_MSG); return; }
    if (!agree) { setError("You must confirm the refund policy"); return; }

    // MTN: run the verify check first and stop — the popup then shows the
    // outcome (verified / on hold / unavailable) with its own Proceed
    // button, so the user always sees the status before paying instead of
    // it silently deciding for them.
    if (network === "MTN") {
      const info = await checkNumber(phone);
      if (!info?.known_number) return;      // new number: the popup shows its result first. Known number: carry on to payment.
    }

    // MTN Express: DataMart's free check runs BEFORE payment, so nobody pays for a number Express can't serve.
    if (network === "MTN_EXPRESS") {
      try {
        const r = await API.post("/express-check", { phoneNumber: phone, bundle });
        if (r.data?.eligible !== true) { setError(r.data?.message || "Express check is busy right now. Please try again in a few seconds."); return; }
      } catch {
        setError("Express check is busy right now. Please try again in a few seconds.");
        return;
      }
    }

    // Other networks and known MTN numbers: no check needed, go straight to payment.
    await submitOrder();
  };

  // Signed-in customers with a wallet get the popup; guests go straight to Paystack.
  const submitOrder = async (skipOffer) => {
    setShowVerifyResult(false);
    // Discount is available but switched off: offer it once here (unless they ticked "don't show this again").
    if (skipOffer !== true && user_id && xeraQuote?.eligible && !useXera && !hideOffer) {
      setOfferTick(false);
      setOfferOpen(true);
      return;
    }
    await doSubmit(payWithWallet ? "wallet" : "paystack");
  };

  const answerOffer = (choice) => {
    setOfferOpen(false);
    if (offerTick) {
      setHideOffer(true);
      try { localStorage.setItem("evos_xera_hide_offer", "1"); } catch { /* ignore */ }
      savePref({ hide_popup: true });
    }
    if (choice === "always" || choice === "once") chooseXera(choice);   // "no thanks": the discount stays off
    setContinueAfterOffer(true);
  };
  // Carries on to payment once the new choice has been applied to the screen.
  useEffect(() => {
    if (!continueAfterOffer) return;
    setContinueAfterOffer(false);
    submitOrder(true);
  });

  const doSubmit = async (method) => {
    clearXeraQuotes();   // the XERA balance may change with this order: the saved answers must be asked again next time
    try {
      setLoading(true);

      const res = await API.post("/orders/create", {
        user_id, network, bundle, phone: toGhanaPhone(phone),
        email: email || "guest@evoshub.com",
        ...(xeraOn ? { use_xera: true } : {}),   // the server works out the price; this only asks for it
        ...(method === "wallet" ? { pay_with: "wallet" } : {}),
      });

      const data = res.data;

      if (data?.paid_with === "wallet") {          // paid from the wallet: no redirect
        setLoading(false);
        setDone({ message: data.message, balance: data.new_wallet_balance, charged: data.charged, reference: data.reference });
        return;
      }

      const paymentUrl =
        data?.payment_url ||
        data?.authorization_url ||
        data?.data?.authorization_url;

      if (!paymentUrl) {
        setLoading(false);
        setError("Payment link not received");
        return;
      }

      localStorage.setItem("email", email);

      // ── Pending order found — show message then redirect ──
      if (data?.pending) {
        setPendingMsg(data.message);
        setTimeout(() => {
          window.location.href = paymentUrl;
        }, 2500);
        return;
      }

      window.location.href = paymentUrl;

    } catch (err) {
      setLoading(false);
      const d = err.response?.data?.detail;
      if (d && typeof d === "object") {
        if (d.code === "insufficient_wallet") {      // balance moved since the scan: show the same popup
          setShortPopup({ balance: Number(d.balance), needed: Number(d.needed) });
          return;
        }
        setError(d.message || "Order failed");
        return;
      }
      setError(
        err.response?.data?.detail ||
        err.response?.data?.message ||
        "Order failed"
      );
    }
  };

  const networks = [
    {
      name: "MTN", label: "MTN", emoji: "🟡", color: "#FFC107",
      bg: "linear-gradient(135deg, rgba(255,193,7,0.18), rgba(255,193,7,0.06))",
      border: "rgba(255,193,7,0.4)", desc: "Ghana's largest network",
      tile: "#FFCC00", ink: "#16130a", mark: "MTN", logo: "images/mtn.png",
    },
    {
      name: "TELECEL", label: "Telecel", emoji: "🔴", color: "#ef4444",
      bg: "linear-gradient(135deg, rgba(239,68,68,0.18), rgba(239,68,68,0.06))",
      border: "rgba(239,68,68,0.4)", desc: "Formerly Vodafone Ghana",
      tile: "#FF5A5A", ink: "#ffffff", mark: "t", logo: "images/telecel.png",
    },
    {
      name: "AIRTELTIGO", label: "AirtelTigo", emoji: "🔵", color: "#2dd4bf",
      bg: "linear-gradient(135deg, rgba(45,212,191,0.18), rgba(45,212,191,0.06))",
      border: "rgba(45,212,191,0.4)", desc: "Nationwide coverage",
      tile: "#4D9AFF", ink: "#ffffff", mark: "at", logo: "images/airteltigo.png",
    },
    {
      name: "MTN_EXPRESS", label: "MTN Express", emoji: "⚡", color: "#FFC107",
      bg: "linear-gradient(135deg, rgba(255,193,7,0.18), rgba(255,193,7,0.06))",
      border: "rgba(255,193,7,0.4)", desc: "Instant MTN, Evos lane",
      tile: "#1b1b1f", ink: "#FFCC00", mark: "⚡ EXPRESS", logo: null, express: true,
    },
    {
      name: "MASHUP", label: "MashUp", emoji: "🎁", color: "#FFC107",
      bg: "linear-gradient(135deg, rgba(255,193,7,0.18), rgba(255,193,7,0.06))",
      border: "rgba(255,193,7,0.4)", desc: "Data + minutes + SMS",
      tile: "#7c3aed", ink: "#ffffff", mark: "MASHUP", logo: null, express: true,
    },
  ].filter((n) => !n.express || prices.some((p) => p.network === n.name));   // Express / MashUp show only while DataMart offers them

  const selectedNetwork = networks.find((n) => n.name === network);

  return (
    <div style={styles.container}>
      <style>{`@keyframes evos-spin { to { transform: rotate(360deg); } }
.sh-head { margin: 0 0 16px; }
.sh-head h2 { margin: 0; font-size: 24px; color: #f4f6f9; }
.sh-head p { margin: 4px 0 10px; font-size: 13px; color: #8b98ab; font-weight: 600; }
.sh-bar { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; }
.sh-bar i { height: 4px; border-radius: 4px; background: rgba(255,255,255,.1); }
.sh-bar i.on { background: linear-gradient(90deg,#ffcf5a,#ffb020); }
.sh-tabs { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
.sh-tabs.four { grid-template-columns: repeat(2, 1fr); }
.sh-tab { position: relative; min-height: 84px; padding: 10px 6px; border: 2px solid transparent; border-radius: 16px; background: var(--tile); color: var(--ink); font: 800 15px var(--font-display); cursor: pointer; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 6px; transition: transform .12s, box-shadow .12s; }
.sh-tab .mk { width: 62px; height: 34px; border-radius: 10px; display: grid; place-items: center; background: #fff; color: var(--tile); font: 900 12px var(--font-display); text-transform: lowercase; letter-spacing: -.02em; }
.sh-tab .mk { position: relative; overflow: hidden; }
.sh-tab .mk img, .sh-row .top i img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; background: #fff; padding: 3px; box-sizing: border-box; }
.sh-tab .mk b { font: inherit; }
.sh-row .top i { position: relative; overflow: hidden; }
.sh-tab[data-n="MTN"] .mk { color: #16130a; text-transform: uppercase; font-size: 10px; }
.sh-tab small { font-size: 10px; font-weight: 700; color: var(--ink); opacity: .85; }
.sh-tab.on { border-color: #fff; box-shadow: 0 0 0 2px rgba(255,255,255,.35), 0 8px 22px -8px var(--tile); }
.sh-tab.on::after { content: ""; position: absolute; right: 8px; top: 8px; width: 9px; height: 9px; border-radius: 50%; background: #fff; box-shadow: 0 0 0 2px rgba(0,0,0,.18); }
.sh-tab:active:not(:disabled) { transform: scale(.97); }
.sh-tab:disabled { opacity: .4; cursor: not-allowed; filter: grayscale(.6); }
.sh-hint { margin: 22px 0; text-align: center; font-size: 14px; color: var(--faint); }
.sh-sub { margin: 20px 0 0; font: 800 16px var(--font-display); color: #f4f6f9; }
.sh-list { display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px; margin-top: 12px; }
.sh-row { min-width: 0; display: flex; flex-direction: column; align-items: flex-start; gap: 4px; padding: 14px; border: 0; border-radius: 20px; background: var(--tile); color: var(--ink); font-family: inherit; cursor: pointer; text-align: left; transition: transform .12s, filter .12s; }
.sh-row:hover:not(:disabled) { filter: brightness(1.06); }
.sh-row:active:not(:disabled) { transform: scale(.97); }
.sh-row:disabled { opacity: .5; cursor: not-allowed; filter: grayscale(.7); }
.sh-row .top { display: flex; align-items: center; gap: 8px; font: 700 14px var(--font-display); opacity: .92; }
.sh-row .top i { width: 38px; height: 22px; border-radius: 7px; display: grid; place-items: center; background: rgba(255,255,255,.92); color: var(--tile); font: 900 9px var(--font-display); font-style: normal; text-transform: lowercase; }
.sh-size { font: 900 clamp(22px, 6.5vw, 28px) var(--font-display); margin-top: 6px; }
.sh-price { font-weight: 800; font-size: 13.5px; padding: 4px 11px; border-radius: 50px; background: rgba(0,0,0,.16); margin-top: 4px; }
.sh-out { font-size: 12px; font-weight: 800; }
.sh-note { margin-top: 14px; text-align: center; font-size: 12px; color: #8b98ab; }
.sh-tab:focus-visible, .sh-row:focus-visible { outline: 2px solid var(--lime); outline-offset: 2px; }
.sh-top { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.sh-chip { display: inline-flex; align-items: center; gap: 6px; padding: 7px 8px 7px 11px; border-radius: 99px; background: rgba(255,176,32,.12); border: 1px solid rgba(255,176,32,.35); color: #ffb020; font: 800 13px inherit; font-family: inherit; cursor: pointer; }
.sh-chip i { font-style: normal; width: 18px; height: 18px; border-radius: 50%; display: grid; place-items: center; background: #ffb020; color: #2a1c00; font-size: 14px; line-height: 1; }
.sh-list { grid-template-columns: repeat(3, 1fr); gap: 8px; }
.sh-row { align-items: center; text-align: center; padding: 12px 4px; border-radius: 16px; gap: 2px; }
.sh-row .top { display: none; }
.sh-row .sh-size { margin-top: 0; font-size: clamp(18px, 5.4vw, 22px); }
.sh-row .sh-price { margin-top: 4px; padding: 3px 8px; font-size: 11.5px; white-space: nowrap; }
.ck-top { display: flex; align-items: center; gap: 6px; margin: 0 0 12px; }
.ck-top h3 { margin: 0; font-size: 20px; color: #f4f6f9; }
.ck-back { background: none; border: 0; color: #8b98ab; font-size: 28px; line-height: 1; padding: 0 8px 2px 0; cursor: pointer; }
.ck-order { display: flex; align-items: center; gap: 12px; padding: 12px 14px; margin: 0 0 12px; border-radius: 16px; background: linear-gradient(135deg, rgba(255,255,255,.07), rgba(255,255,255,.02)); border: 1px solid color-mix(in srgb, var(--tile, #ffb020) 55%, transparent); }
.ck-logo { position: relative; overflow: hidden; flex: none; width: 46px; height: 46px; border-radius: 12px; display: grid; place-items: center; background: var(--tile, #ffb020); color: var(--ink, #2a1c00); font-style: normal; font-size: 11px; }
.ck-logo img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; background: #fff; padding: 4px; box-sizing: border-box; }
.ck-what b { display: block; font-size: 17px; color: #f4f6f9; }
.ck-what span { font-size: 12px; color: #8b98ab; }
.ck-amt { margin-left: auto; text-align: right; font-weight: 900; font-size: 20px; color: #ffb020; white-space: nowrap; }
.ck-amt s { display: block; font-size: 12px; font-weight: 600; color: #8b98ab; }
.ck-pay { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin: 4px 0 8px; }
.ck-opt { text-align: left; font-family: inherit; color: #e5e7eb; padding: 10px 11px; border-radius: 14px; background: rgba(255,255,255,.04); border: 1.5px solid rgba(255,255,255,.1); cursor: pointer; display: flex; flex-direction: column; gap: 2px; }
.ck-opt.on { border-color: #22c55e; background: rgba(34,197,94,.1); }
.ck-opt.dis { opacity: .55; cursor: not-allowed; }
.ck-opt .n { font-weight: 800; font-size: 14px; display: flex; align-items: center; gap: 6px; }
.ck-opt .n em { font-style: normal; font-size: 9.5px; font-weight: 900; background: #22c55e; color: #052e16; border-radius: 99px; padding: 2px 7px; }
.ck-opt .pr { font-weight: 900; font-size: 18px; }
.ck-opt .s { font-size: 11px; color: #8b98ab; }
.ck-link { display: block; background: none; border: 0; padding: 6px 0; margin: 0 0 6px; color: #ffb020; font: 700 13px inherit; font-family: inherit; cursor: pointer; text-align: left; }
.ck-agree { display: flex; gap: 10px; align-items: flex-start; margin: 6px 0 10px; font-size: 12.5px; line-height: 1.45; color: #b3bece; cursor: pointer; }
.ck-agree strong { color: #f87171; }
.ck-bar { position: sticky; bottom: var(--dock, 0px); z-index: 4; margin: 0 -18px -20px; padding: 12px 18px 16px; background: linear-gradient(180deg, rgba(22,30,41,0), #161e29 24%); }
.ck-note { margin: 8px 0 0; text-align: center; font-size: 12px; color: #6c7a8f; }
`}</style>

      {/* HEADER */}
      <div className="sh-head">
        <div className="sh-top">
          <h2>Buy data</h2>
          {user_id && myBalance !== null && step < 3 && (
            <button type="button" className="sh-chip" aria-label={`Wallet balance GH₵ ${myBalance.toFixed(2)}. Top up`} onClick={() => setPage && setPage("wallet-topup")}>
              <span aria-hidden="true">👛</span> GH₵ {myBalance.toFixed(2)} <i aria-hidden="true">+</i>
            </button>
          )}
        </div>
        <p>
          <span>{selectedNetwork?.label || "Network"}</span>
          <i> › </i>
          <span>{step === 3 ? bundle : "Bundle"}</span>
          <i> › </i>
          <span>Pay</span>
        </p>
        <div className="sh-bar" aria-hidden="true"><i className="on" /><i className={step >= 2 && network ? "on" : ""} /><i className={step === 3 ? "on" : ""} /></div>
      </div>

      {/* PENDING ORDER NOTICE */}
      {pendingMsg && (
        <div style={styles.pendingNotice}>
          {pendingMsg}
        </div>
      )}

      {/* ERROR */}
      {error && (
        <div style={styles.error}>
          {error}
        </div>
      )}

      <div style={styles.wrapper}>

        {/* ============ NETWORK + BUNDLE (one screen) ============ */}
        {step < 3 && (
          <div className="sh-pick">
            <LaneStrip network={network} />
            <div className={`sh-tabs ${networks.length > 3 ? "four" : ""}`} role="tablist" aria-label="Network">
              {networks.map((n) => {
                const disabled = isOutOfStock(n.name);
                return (
                  <button
                    key={n.name}
                    role="tab"
                    aria-selected={network === n.name}
                    disabled={disabled}
                    className={`sh-tab ${network === n.name ? "on" : ""}`}
                    data-n={n.name}
                    style={{ "--tile": n.tile, "--ink": n.ink }}
                    onClick={() => { setNetwork(n.name); setStep(2); }}
                  >
                    <span className="mk" aria-hidden="true">{n.logo && <img src={asset(n.logo)} alt="" onError={(e) => { e.currentTarget.style.display = "none"; }} />}<b>{n.mark}</b></span>
                    {n.label}
                    {disabled && <small>Out of stock</small>}
                  </button>
                );
              })}
            </div>

            {!network && <p className="sh-hint">Choose a network to see its bundles.</p>}

            {network && bundles.length === 0 && (
              <p className="sh-hint">{prices.length === 0 ? "Loading bundles…" : "No bundles available for this network."}</p>
            )}

            {network && bundles.length > 0 && <h3 className="sh-sub">Choose a bundle</h3>}
            <div className="sh-list" style={selectedNetwork ? { "--tile": selectedNetwork.tile, "--ink": selectedNetwork.ink } : undefined}>
              {bundles.map((b, i) => {
                const soldOut = b.in_stock === false;
                return (
                  <button
                    key={i}
                    className="sh-row"
                    disabled={soldOut}
                    onClick={() => {
                      setBundle(b.bundle);
                      setBundlePrice(b.price);
                      setStep(3);
                    }}
                  >
                    <span className="top"><i aria-hidden="true">{selectedNetwork?.logo && <img src={asset(selectedNetwork.logo)} alt="" onError={(e) => { e.currentTarget.style.display = "none"; }} />}</i>{selectedNetwork?.label}</span>
                    <span className="sh-size">{network === "MASHUP" ? `GH₵${String(b.bundle).replace(/\D/g, "")}` : b.bundle}</span>
                    {network === "MASHUP" && mashInfo[b.bundle] && <span style={{ fontSize: 11, opacity: 0.85, lineHeight: 1.35 }}>{mashText(mashInfo[b.bundle])}</span>}
                    {soldOut ? <span className="sh-out">Out of stock</span> : <span className="sh-price">GH₵ {Number(b.price).toFixed(2)}</span>}
                  </button>
                );
              })}
            </div>

            <p className="sh-note">Paid through Paystack. Delivered automatically.</p>
          </div>
        )}

        {/* ============ STEP 3 — CHECKOUT ============ */}
        {step === 3 && done && (
          <div style={{ ...styles.box, textAlign: "center" }}>
            <p style={{ fontSize: 44, margin: "0 0 6px" }}>✅</p>
            <p style={{ ...styles.stepLabel, marginBottom: 6 }}>Order placed</p>
            <p style={{ fontSize: 14, opacity: 0.85, margin: "0 0 4px" }}>{done.message}</p>
            <p style={{ fontSize: 13, opacity: 0.65, margin: "0 0 18px" }}>
              Paid GH₵ {Number(done.charged).toFixed(2)} · wallet balance GH₵ {Number(done.balance).toFixed(2)}
            </p>
            <button style={styles.buyBtn} onClick={() => { setDone(null); setStep(1); setBundle(""); setPhone(""); setAgree(false); }}>
              Buy another
            </button>
            {setPage && (
              <button style={styles.verifyPopupCancelBtn} onClick={() => setPage("orders")}>View my orders</button>
            )}
          </div>
        )}

        {step === 3 && !done && (
          <div style={styles.box} className="ck">
            <div className="ck-top">
              <button type="button" className="ck-back" aria-label="Back to bundles" onClick={() => setStep(2)}>‹</button>
              <h3>Checkout</h3>
            </div>

            <div className="ck-order" style={selectedNetwork ? { "--tile": selectedNetwork.tile, "--ink": selectedNetwork.ink } : undefined}>
              <i className="ck-logo" aria-hidden="true"><b>{selectedNetwork?.mark}</b><img src={asset(selectedNetwork?.logo)} alt="" onError={(e) => { e.currentTarget.style.display = "none"; }} /></i>
              <div className="ck-what"><b>{bundle}</b><span>{selectedNetwork?.label} · delivered in minutes</span></div>
              <div className="ck-amt">
                {xeraOn && <s>GH₵ {Number(bundlePrice).toFixed(2)}</s>}
                GH₵ {(priceReady ? dueNow : Number(bundlePrice)).toFixed(2)}
              </div>
            </div>

            <label style={styles.inputLabel}>Recipient phone number</label>
            <input
              style={{
                ...styles.input,
                borderColor: phone && !validPhone(phone)
                  ? "rgba(239,68,68,0.6)"
                  : phone && validPhone(phone)
                  ? "rgba(34,197,94,0.6)"
                  : "rgba(255,255,255,0.08)",
              }}
              type="tel"
              placeholder="e.g. 0244000000"
              value={phone}
              maxLength={16}
              onChange={(e) => {
                setPhone(e.target.value);
                setVerifyInfo(null);
                setVerifyTimedOut(false);
                setShowVerifyResult(false);
              }}
            />
            {phone.length > 0 && !validPhone(phone) && (
              <p style={styles.phoneHint}>Enter a Ghana number (EVOS Data is Ghana only), e.g. 0551234567</p>
            )}
            {phone.length > 0 && validPhone(phone) && (
              <p style={styles.phoneHintGood}>Looks good</p>
            )}
            {checkingBlocking && (
              <p style={styles.verifyChecking}>Checking number...</p>
            )}
            {!checkingBlocking && verifyInfo?.checked && verifyInfo?.recommendation === "activate_first" && (
              <p style={styles.verifyWarning}>{verifyInfo.message}</p>
            )}
            {!checkingBlocking && verifyInfo?.checked && verifyInfo?.recommendation === "sell_any" && (
              <p style={styles.phoneHintGood}>Number is active on MTN's network</p>
            )}


            {user_id && wallet && (
              <>
                <div className="ck-pay" role="radiogroup" aria-label="Pay with">
                  <button type="button" role="radio" aria-checked={payWithWallet} disabled={!walletEnough}
                          className={`ck-opt${payWithWallet ? " on" : ""}${!walletEnough ? " dis" : ""}`} onClick={() => setPayChoice("wallet")}>
                    <span className="n">👛 Wallet{walletEnough && walletAmount < payAmount && <em>CHEAPER</em>}</span>
                    <span className="pr">GH₵ {walletAmount.toFixed(2)}</span>
                    <span className="s">{walletEnough ? `Balance GH₵ ${walletBalance.toFixed(2)}` : `Balance GH₵ ${walletBalance.toFixed(2)} · need GH₵ ${(walletAmount - walletBalance).toFixed(2)} more`}</span>
                  </button>
                  <button type="button" role="radio" aria-checked={!payWithWallet}
                          className={`ck-opt${!payWithWallet ? " on" : ""}`} onClick={() => setPayChoice("paystack")}>
                    <span className="n">💳 Paystack</span>
                    <span className="pr">GH₵ {payAmount.toFixed(2)}</span>
                    <span className="s">MoMo or card</span>
                  </button>
                </div>
                {!walletEnough && setPage && (
                  <button type="button" className="ck-link" onClick={() => setPage("wallet-topup")}>+ Top up wallet</button>
                )}
              </>
            )}

            {staleLogin && (
              <div style={{ margin: "0 0 12px", padding: "9px 11px", borderRadius: 12, border: "1px solid rgba(255,255,255,0.14)", background: "rgba(255,255,255,0.05)" }}>
                <div style={{ fontSize: 12.5, fontWeight: 700 }}>XERA discount</div>
                <div style={{ fontSize: 11, opacity: 0.72, marginTop: 2, lineHeight: 1.45 }}>Sign in again to use your XERA discount on this order.</div>
                <button type="button" onClick={() => { if (IS_HUB_MOUNT) window.location.href = hubSignInUrl(); else if (setPage) setPage("login"); }}
                        style={{ marginTop: 7, padding: "6px 14px", borderRadius: 50, fontSize: 11.5, fontWeight: 800, cursor: "pointer", border: "none", background: "linear-gradient(135deg,#ffcf5a,#ffb020)", color: "#2a1c00" }}>
                  Sign in
                </button>
              </div>
            )}

            {user_id && ((xeraState === "off" && xeraNote === "no_discount") || (xeraState === "ready" && xeraQuote?.reason === "no_discount")) && (
              <div style={{ margin: "0 0 12px", padding: "9px 11px", borderRadius: 12, border: "1px solid rgba(255,255,255,0.14)", background: "rgba(255,255,255,0.05)" }}>
                <div style={{ display: "flex", alignItems: "center", fontSize: 12.5, fontWeight: 700 }}>
                  <span>XERA discount</span>
                  <span style={{ marginLeft: "auto", color: "#b3bece" }}>Not on this bundle</span>
                </div>
              </div>
            )}

            {user_id && ((xeraState === "loading" && xeraSeen) || xeraState === "failed") && (
              <div style={{ position: "sticky", top: 8, zIndex: 5, margin: "0 0 12px", padding: "9px 11px", borderRadius: 12,
                            border: "1px solid rgba(255,255,255,0.14)", background: "rgba(255,255,255,0.05)" }}>
                <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12.5, fontWeight: 700 }}>
                  <span>XERA discount</span>
                  <span style={{ marginLeft: "auto", color: "#b3bece" }}>{xeraState === "loading" ? "Checking…" : "Not checked"}</span>
                </div>
                <div style={{ fontSize: 11, opacity: 0.72, marginTop: 2, lineHeight: 1.45 }}>
                  {xeraState === "loading"
                    ? "Checking your XERA discount…"
                    : "We couldn't check your discount just now. You can pay the normal price, or try again."}
                </div>
                {xeraState === "failed" && (
                  <button type="button" onClick={() => setQuoteTick((n) => n + 1)}
                          style={{ marginTop: 7, padding: "6px 12px", borderRadius: 9, fontSize: 11, fontWeight: 700, cursor: "pointer",
                                   border: "1px solid rgba(255,255,255,0.14)", background: "rgba(255,255,255,0.06)", color: "#b3bece" }}>
                    Try again
                  </button>
                )}
              </div>
            )}

            {xeraState === "ready" && xeraQuote && (xeraQuote.eligible || xeraQuote.reason === "insufficient_xera") && (() => {
              const can = !!xeraQuote.eligible;
              const on = can && useXera;
              const opts = [["always", "Every order"], ["once", "Just this one"], ["off", "Off"]];
              return (
                <div style={{ position: "sticky", top: 8, zIndex: 5, margin: "0 0 12px", padding: "9px 11px", borderRadius: 12, backdropFilter: "blur(6px)",
                              border: `1px solid ${on ? "rgba(34,197,94,0.4)" : "rgba(255,255,255,0.14)"}`,
                              background: on ? "rgba(34,197,94,0.10)" : "rgba(255,255,255,0.05)" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12.5, fontWeight: 700 }}>
                    <span>XERA discount</span>
                    <span style={{ marginLeft: "auto", color: on ? "#22c55e" : "#b3bece" }}>
                      {on ? (xeraMode === "once" ? "ON · this order" : "ON") : "OFF"}
                    </span>
                  </div>
                  <div style={{ fontSize: 11, opacity: 0.72, marginTop: 2, lineHeight: 1.45 }}>
                    {can
                      ? `${Number(xeraQuote.xera_amount)} XERA → GH₵ ${Number(xeraQuote.discount_ghs).toFixed(2)} off · balance ${Number(xeraQuote.spendable)}`
                      : `Need ${Number(xeraQuote.xera_amount)} XERA, you have ${Number(xeraQuote.spendable)}${useXera ? ". It applies again as soon as you have enough." : ""}`}
                  </div>
                  <div style={{ display: "flex", gap: 4, marginTop: 7, opacity: can ? 1 : 0.55 }}>
                    {opts.map(([k, label]) => {
                      const sel = can ? xeraMode === k : (k === "off" ? !useXera : xeraMode === k);
                      return (
                        <button key={k} type="button" aria-pressed={sel} onClick={() => chooseXera(k)}
                                style={{ flex: 1, padding: "6px 2px", borderRadius: 9, fontSize: 11, fontWeight: 700, cursor: "pointer",
                                         border: `1px solid ${sel ? "#22c55e" : "rgba(255,255,255,0.1)"}`,
                                         background: sel ? "#22c55e" : "rgba(255,255,255,0.06)", color: sel ? "#06210f" : "#b3bece" }}>
                          {label}
                        </button>
                      );
                    })}
                  </div>
                  {on && (
                    <div style={{ fontSize: 10.5, opacity: 0.6, marginTop: 6 }}>
                      Complete payment within {Number(xeraQuote.hold_minutes) || 60} minutes.
                    </div>
                  )}
                  {can && xeraQuote.verified === false && Number(xeraQuote.xera_if_verified) < Number(xeraQuote.xera_amount) && (
                    <div style={{ fontSize: 10.5, opacity: 0.8, marginTop: 4 }}>
                      Verify your identity in the XERA app to pay only {Number(xeraQuote.xera_if_verified)} XERA.
                    </div>
                  )}
                </div>
              );
            })()}

            {xeraQuote && !xeraQuote.eligible && xeraQuote.message && !["disabled", "no_discount", "insufficient_xera", "unavailable"].includes(xeraQuote.reason) && (
              <p style={{ fontSize: 12, opacity: 0.65, margin: "0 0 14px" }}>{xeraQuote.message}</p>
            )}

            {!wallet && walletErr && (
              <p style={{ fontSize: 12, opacity: 0.7, margin: "0 0 14px" }}>{walletErr}</p>
            )}

            {showEmail ? (
              <>
                <label style={styles.inputLabel}>Email (for your receipt)</label>
                <input
                  style={styles.input}
                  type="email"
                  placeholder="your@email.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                />
              </>
            ) : (
              <button type="button" className="ck-link" onClick={() => setShowEmail(true)}>
                {email ? `Receipt to ${email} · Change` : "+ Add email for a receipt (optional)"}
              </button>
            )}

            <label className="ck-agree">
              <input
                type="checkbox"
                checked={agree}
                onChange={() => setAgree(!agree)}
                style={{ accentColor: "#ffb020", width: 17, height: 17, flexShrink: 0, marginTop: 1 }}
              />
              <span>This number is correct. <strong>Wrong numbers are not refunded.</strong></span>
            </label>

            <div className="ck-bar">
              {checkingBlocking ? (
                <button disabled style={{ ...styles.buyBtn, opacity: 0.4, cursor: "not-allowed", marginBottom: 0 }}>
                  Verifying number...
                </button>
              ) : showVerifyResult ? (
                <button disabled style={{ ...styles.buyBtn, opacity: 0.4, cursor: "not-allowed", marginBottom: 0 }}>
                  See popup to continue
                </button>
              ) : (
                <button
                  onClick={handleBuy}
                  disabled={loading || !priceReady}
                  style={{ ...styles.buyBtn, marginBottom: 0, opacity: loading || !priceReady ? 0.6 : 1 }}
                >
                  {loading
                    ? pendingMsg ? "Redirecting to payment..." : "Processing..."
                    : !priceReady
                      ? "Checking price…"
                      : payWithWallet
                        ? `Pay GH₵ ${walletAmount.toFixed(2)} from wallet`
                        : (user_id && wallet)
                          ? `Pay GH₵ ${payAmount.toFixed(2)} with Paystack`
                          : `Pay GH₵ ${payAmount.toFixed(2)} via Paystack`}
                </button>
              )}
              <p className="ck-note">{payWithWallet ? `Wallet balance after: GH₵ ${Math.max(0, walletBalance - walletAmount).toFixed(2)}` : "Secured and encrypted by Paystack"}</p>
            </div>
          </div>
        )}
      </div>

      {/* USE YOUR XERA DISCOUNT? (only when it is available but switched off) */}
      {offerOpen && xeraQuote?.eligible && (() => {
        const final = Number(xeraQuote.final_price);
        const walletWith = Number(wallet?.wallet_price_with_xera ?? final);
        const paystackWith = Number(wallet?.paystack_price_with_xera ?? capFee(final, xeraQuote.list_price));
        const btn = { width: "100%", padding: "11px 12px", borderRadius: 12, fontSize: 14, fontWeight: 800, cursor: "pointer", marginTop: 8 };
        return (
          <div style={styles.verifyOverlay}>
            <div style={styles.verifyPopup}>
              <p style={styles.verifyPopupText}>🪙 Use your XERA discount?</p>
              <p style={styles.verifyPopupSub}>
                GH₵ {Number(xeraQuote.discount_ghs).toFixed(2)} off this bundle for {Number(xeraQuote.xera_amount)} XERA.
                {" "}{wallet ? `Wallet GH₵ ${walletWith.toFixed(2)} · Paystack GH₵ ${paystackWith.toFixed(2)}` : `Paystack GH₵ ${paystackWith.toFixed(2)} (includes the payment fee)`}
                {" "}instead of GH₵ {Number(bundlePrice).toFixed(2)}.
              </p>
              <button type="button" onClick={() => answerOffer("always")}
                      style={{ ...btn, border: "none", background: "#22c55e", color: "#06210f" }}>Use for every order</button>
              <button type="button" onClick={() => answerOffer("once")}
                      style={{ ...btn, border: "1px solid rgba(255,255,255,0.2)", background: "transparent", color: "#f4f6f9" }}>Just this order</button>
              <button type="button" onClick={() => answerOffer("no")}
                      style={{ ...btn, border: "none", background: "transparent", color: "#8b98ab", fontWeight: 600 }}>No thanks, pay GH₵ {Number(bundlePrice).toFixed(2)}</button>
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, color: "#8b98ab", marginTop: 10, cursor: "pointer" }}>
                <input type="checkbox" checked={offerTick} onChange={(e) => setOfferTick(e.target.checked)} />
                Don't show this again
              </label>
            </div>
          </div>
        );
      })()}

      {/* WALLET TOO LOW POPUP */}
      {shortPopup && (
        <div style={styles.verifyOverlay}>
          <div style={styles.verifyPopup}>
            <p style={styles.verifyPopupText}>👛 Wallet balance too low</p>
            <p style={styles.verifyPopupSub}>
              You have GH₵ {Number(shortPopup.balance).toFixed(2)}; this order needs GH₵ {Number(shortPopup.needed).toFixed(2)}.
              Top up to get the cheaper wallet price, or pay with Paystack now.
            </p>
            <div style={styles.verifyPopupActions}>
              {setPage && (
                <button style={styles.verifyPopupProceedBtn}
                  onClick={() => { setShortPopup(null); setPage("wallet-topup"); }}>Top up wallet</button>
              )}
              <button style={styles.verifyPopupCancelBtn}
                onClick={() => { setShortPopup(null); doSubmit("paystack"); }}>Pay with Paystack instead</button>
            </div>
          </div>
        </div>
      )}

      {/* VERIFY NUMBER POPUP */}
      {(checkingBlocking || showVerifyResult) && (
        <div style={styles.verifyOverlay}>
          <div style={styles.verifyPopup}>
            {checkingBlocking ? (
              <>
                <div style={styles.verifySpinner} />
                <p style={styles.verifyPopupText}>Checking number...</p>
                <p style={styles.verifyPopupSub}>Confirming this MTN number is active</p>
              </>
            ) : verifyInfo?.checked && verifyInfo?.recommendation === "activate_first" ? (
              <>
                <p style={styles.verifyPopupText}>⚠️ On hold — activation needed</p>
                <p style={styles.verifyPopupSub}>{verifyInfo.message}</p>
              </>
            ) : verifyInfo?.checked && verifyInfo?.recommendation === "sell_any" ? (
              <>
                <p style={styles.verifyPopupText}>✅ Number verified</p>
                <p style={styles.verifyPopupSub}>Active on MTN — any bundle size will deliver instantly</p>
              </>
            ) : (
              <>
                <p style={styles.verifyPopupText}>ℹ️ Couldn't confirm status</p>
                <p style={styles.verifyPopupSub}>{verifyInfo?.message || "You can still continue with your order"}</p>
              </>
            )}

            {showVerifyResult && !checkingBlocking && (
              <div style={styles.verifyPopupActions}>
                <button
                  onClick={() => {
                    setShowVerifyResult(false);
                  }}
                  style={styles.verifyPopupCancelBtn}
                >
                  Change number
                </button>
                <button
                  onClick={submitOrder}
                  disabled={loading}
                  style={{ ...styles.verifyPopupProceedBtn, opacity: loading ? 0.6 : 1 }}
                >
                  {loading
                    ? "⏳ Processing..."
                    : verifyInfo?.checked && verifyInfo?.recommendation === "activate_first"
                    ? "Proceed anyway"
                    : "Proceed to payment"}
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {/* FLOATING SUPPORT */}
      <FloatingSupport open={chatOpen} setOpen={setChatOpen} btnStyle={styles.floatBtn} popup={<>
        {chatOpen && (
          <div style={styles.chatPopup}>
            <div style={styles.chatHeader}>
              <span style={{ fontWeight: 800, fontSize: 14, color: "#e5e7eb" }}>💬 EVOS Support</span>
              <button style={styles.chatClose} onClick={() => setChatOpen(false)}>✕</button>
            </div>
            <p style={styles.chatMsg}>Hi! Need help with your order? Choose an option below 👇</p>
            <div style={styles.chatOptions}>
              <button style={styles.chatOption}
                onClick={() => window.open("https://wa.me/233537314125", "_blank")}>
                💬 WhatsApp Chat
              </button>
              <button style={styles.chatOption}
                onClick={() => window.open("https://whatsapp.com/channel/0029VaTrnsZEgGfFXkIcjt1M", "_blank")}>
                👥 Community
              </button>
              <button style={styles.chatOption}
                onClick={() => window.location.href = "mailto:support@evoshub.xyz"}>
                📧 Email Support
              </button>
            </div>
          </div>
        )}</>} />

    </div>
  );
}

const styles = {
  container: {
    padding: "24px 18px 60px", color: "#e5e7eb",
    fontFamily: "ui-sans-serif, system-ui, Arial", minHeight: "auto",
  },
  header: { textAlign: "center", marginBottom: 28 },
  headerBadge: {
    display: "inline-block", padding: "5px 16px", borderRadius: 50,
    background: "rgba(255,176,32,0.15)", border: "1px solid rgba(255,176,32,0.3)",
    color: "#ffb020", fontSize: 12, fontWeight: 700, marginBottom: 12,
  },
  title: { fontSize: 26, fontWeight: 900, color: "#f4f6f9", margin: "0 0 6px" },
  subtitle: { fontSize: 14, color: "#8b98ab", margin: 0 },

  progressWrap: {
    display: "flex", justifyContent: "center", alignItems: "center",
    gap: 0, marginBottom: 28, position: "relative",
    maxWidth: 340, margin: "0 auto 28px",
  },
  progressItem: {
    display: "flex", flexDirection: "column", alignItems: "center",
    gap: 6, flex: 1, position: "relative", zIndex: 1,
  },
  progressDot: {
    width: 32, height: 32, borderRadius: "50%",
    display: "flex", alignItems: "center", justifyContent: "center",
    fontSize: 13, fontWeight: 800, color: "white", transition: "all 0.3s",
  },
  progressLabel: { fontSize: 11, fontWeight: 700, transition: "color 0.3s" },
  progressLine: {
    position: "absolute", top: 16, left: "16%", right: "16%",
    height: 2, background: "rgba(255,255,255,0.08)", zIndex: 0,
  },

  pendingNotice: {
    background: "rgba(255,176,32,0.1)", border: "1px solid rgba(255,176,32,0.3)",
    color: "#ffb020", padding: "12px 16px", borderRadius: 12,
    marginBottom: 16, fontSize: 14, maxWidth: 480,
    margin: "0 auto 16px", textAlign: "center", fontWeight: 700,
  },
  error: {
    background: "rgba(239,68,68,0.1)", border: "1px solid rgba(239,68,68,0.3)",
    color: "#f87171", padding: "12px 16px", borderRadius: 12,
    marginBottom: 16, fontSize: 14, maxWidth: 480,
    margin: "0 auto 16px", textAlign: "center",
  },

  wrapper: { maxWidth: 480, margin: "0 auto" },
  box: {
    background: "#161e29", padding: "20px 18px",
    borderRadius: 22, border: "1px solid rgba(255,255,255,0.07)",
  },
  stepLabel: {
    fontSize: 17, color: "#f4f6f9", fontWeight: 800,
    margin: "0 0 16px",
  },

  networkGrid: { display: "flex", flexDirection: "column", gap: 12, marginBottom: 20 },
  networkCard: {
    padding: "16px 18px", borderRadius: 16, cursor: "pointer",
    display: "flex", alignItems: "center", gap: 14,
    transition: "transform 0.15s", position: "relative",
  },
  networkEmoji: { fontSize: 26, flexShrink: 0 },
  networkName: { fontWeight: 800, fontSize: 16, flex: 1 },
  networkDesc: { fontSize: 12, color: "#8b98ab" },
  networkArrow: { fontSize: 18, fontWeight: 900 },
  stockBadge: {
    position: "absolute", right: 14, top: "50%", transform: "translateY(-50%)",
    background: "rgba(239,68,68,0.15)", border: "1px solid rgba(239,68,68,0.3)",
    color: "#ef4444", fontSize: 11, fontWeight: 800, padding: "3px 10px", borderRadius: 50,
  },
  infoRow: { display: "flex", justifyContent: "center", gap: 20 },
  infoText: { fontSize: 12, color: "#6c7a8f", fontWeight: 600 },

  backBtn: {
    background: "none", border: "none", color: "#ffb020",
    fontSize: 14, fontWeight: 700, cursor: "pointer", fontFamily: "inherit",
    padding: 0, marginBottom: 12, display: "block",
  },
  networkPill: {
    display: "inline-block", padding: "6px 16px", borderRadius: 50,
    fontSize: 13, fontWeight: 800, marginBottom: 18,
  },
  emptyText: { color: "#6c7a8f", fontSize: 14, textAlign: "center", padding: "20px 0" },
  bundleGrid: { display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 8 },
  bundleCard: {
    background: "rgba(11,16,23,0.7)", border: "1px solid rgba(255,255,255,0.08)",
    borderRadius: 16, padding: "16px 14px", cursor: "pointer",
    textAlign: "center", transition: "border-color 0.15s",
  },
  bundleSize: { fontWeight: 900, fontSize: 18, color: "#f4f6f9", marginBottom: 6 },
  bundlePrice: { fontWeight: 800, fontSize: 16, color: "#ffb020", marginBottom: 8 },
  bundleTap: { fontSize: 11, color: "#ffb020", opacity: 0.6 },

  summaryCard: {
    background: "#0b1017", border: "1px solid rgba(255,255,255,0.06)",
    borderRadius: 16, padding: "4px 16px", marginBottom: 20,
  },
  summaryRow: {
    display: "flex", justifyContent: "space-between", alignItems: "center",
    padding: "12px 0", borderBottom: "1px solid rgba(255,255,255,0.05)",
  },
  summaryLabel: { fontSize: 13, color: "#8b98ab" },
  summaryVal: { fontSize: 15, fontWeight: 700, color: "#e5e7eb" },

  inputLabel: { display: "block", fontSize: 12, color: "#8b98ab", fontWeight: 700, marginBottom: 6 },
  input: {
    width: "100%", padding: "14px 16px", marginBottom: 6, borderRadius: 14,
    border: "1.5px solid rgba(255,255,255,0.08)", background: "#0b1017",
    color: "#fff", outline: "none", fontSize: 15, boxSizing: "border-box",
    transition: "border-color 0.2s",
  },
  phoneHint: { fontSize: 12, color: "#f87171", margin: "0 0 14px", paddingLeft: 2 },
  phoneHintGood: { fontSize: 12, color: "#22c55e", margin: "0 0 14px", paddingLeft: 2 },
  verifyChecking: { fontSize: 12, color: "#8b98ab", margin: "0 0 14px", paddingLeft: 2 },
  verifyWarning: { fontSize: 12, color: "#f59e0b", margin: "0 0 14px", paddingLeft: 2, lineHeight: 1.5 },

  checkWrap: {
    display: "flex", gap: 10, alignItems: "flex-start",
    background: "rgba(245,158,11,0.08)", border: "1px solid rgba(245,158,11,0.25)",
    padding: "12px 14px", borderRadius: 12, marginBottom: 16, cursor: "pointer", marginTop: 8,
  },
  checkText: { fontSize: 13, color: "#b3bece", lineHeight: 1.55 },
  buyBtn: {
    width: "100%", padding: "15px", borderRadius: 50, border: "none",
    background: "linear-gradient(135deg,#ffcf5a,#ffb020)", color: "#2a1c00",
    fontWeight: 800, fontSize: 15.5, cursor: "pointer", marginBottom: 12,
  },
  secureNote: { textAlign: "center", fontSize: 12, color: "#6c7a8f", margin: 0 },

  verifyOverlay: {
    position: "fixed", inset: 0, background: "rgba(11,16,23,0.7)",
    backdropFilter: "blur(2px)", display: "flex",
    alignItems: "center", justifyContent: "center", zIndex: 2000,
  },
  verifyPopup: {
    background: "#161e29", border: "1px solid rgba(255,255,255,0.1)",
    borderRadius: 20, padding: "28px 32px", textAlign: "center",
    boxShadow: "0 20px 60px rgba(0,0,0,0.5)", maxWidth: 280,
  },
  verifySpinner: {
    width: 34, height: 34, margin: "0 auto 14px", borderRadius: "50%",
    border: "3px solid rgba(255,176,32,0.2)", borderTopColor: "#ffb020",
    animation: "evos-spin 0.8s linear infinite",
  },
  verifyPopupText: { fontSize: 15, fontWeight: 800, color: "#f4f6f9", margin: "0 0 4px" },
  verifyPopupSub: { fontSize: 12, color: "#8b98ab", margin: 0 },
  verifyPopupActions: {
    display: "flex", flexDirection: "column", gap: 8, marginTop: 18,
  },
  verifyPopupProceedBtn: {
    background: "linear-gradient(135deg,#ffcf5a,#ffb020)", color: "#2a1c00",
    border: "none", borderRadius: 50, padding: "12px 16px",
    fontSize: 14, fontWeight: 800, cursor: "pointer",
  },
  verifyPopupCancelBtn: {
    background: "transparent", color: "#b3bece",
    border: "1px solid rgba(255,255,255,0.12)", borderRadius: 50,
    padding: "10px 16px", fontSize: 13, fontWeight: 700, cursor: "pointer",
  },

  floatWrap: {
    position: "fixed", bottom: "calc(var(--dock, 0px) + 20px)", right: 16, zIndex: 9999,
    display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 10,
  },
  chatPopup: {
    background: "#161e29", border: "1px solid rgba(255,255,255,0.1)",
    borderRadius: 18, padding: 18, width: 270, boxShadow: "0 8px 32px rgba(0,0,0,0.5)",
  },
  chatHeader: { display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 },
  chatClose: { background: "none", border: "none", color: "#8b98ab", cursor: "pointer", fontSize: 14 },
  chatMsg: { fontSize: 13, color: "#b3bece", lineHeight: 1.55, margin: "0 0 12px" },
  chatOptions: { display: "flex", flexDirection: "column", gap: 8 },
  chatOption: {
    padding: "10px 14px", borderRadius: 10, border: "1px solid rgba(255,255,255,0.08)",
    background: "rgba(255,255,255,0.04)", color: "#e5e7eb",
    fontSize: 13, fontWeight: 700, cursor: "pointer", textAlign: "left",
  },
  floatBtn: {
    width: 54, height: 54, borderRadius: "50%",
    background: "linear-gradient(135deg, #25D366, #128C7E)",
    border: "none", color: "white", fontSize: 22, cursor: "pointer",
    boxShadow: "0 4px 20px rgba(37,211,102,0.45)",
    display: "flex", alignItems: "center", justifyContent: "center",
  },
};
