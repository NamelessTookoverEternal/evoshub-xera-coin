// Pi SDK helpers. The SDK only works inside the Pi Browser; elsewhere every call says so plainly.
import { apiFetch } from './hub-api.js';

const SDK_URL = 'https://sdk.minepi.com/pi-sdk.js';
let ready = null;

export const inPiBrowser = () => /PiBrowser/i.test(navigator.userAgent || '');

export function loadPi() {
    if (ready) return ready;
    ready = new Promise((resolve, reject) => {
        if (!inPiBrowser()) return reject(new Error('Open this page in the Pi Browser to use Pi.'));
        const done = () => {
            try { window.Pi.init({ version: '2.0', sandbox: !!window.EVOS_PI_SANDBOX }); resolve(window.Pi); } catch (e) { reject(e); }
        };
        if (window.Pi) return done();
        const s = document.createElement('script'); s.src = SDK_URL; s.onload = done; s.onerror = () => reject(new Error('Could not load Pi. Check your connection.'));
        document.head.appendChild(s);
    });
    ready.catch(() => { ready = null; });
    return ready;
}

// An unfinished payment from an earlier visit is handed to our server to finish safely.
function onIncomplete(payment) {
    const id = payment && payment.identifier; const txid = payment && payment.transaction && payment.transaction.txid;
    if (id && txid) apiFetch('/api/pi/payments/complete', { method: 'POST', body: JSON.stringify({ paymentId: id, txid }) }).catch(() => {});
}

/** Pi sign-in. Returns the access token that our server checks with Pi. */
export async function piToken() {
    const Pi = await loadPi();
    const auth = await Pi.authenticate(['username', 'payments'], onIncomplete);
    return auth.accessToken;
}

/** Ask Pi to start a payment. Resolves with the txid when our server has completed it. */
export async function piPay({ amount, memo, purpose }) {
    const Pi = await loadPi();
    return new Promise((resolve, reject) => {
        Pi.createPayment({ amount, memo, metadata: { purpose } }, {
            onReadyForServerApproval: (paymentId) => {
                apiFetch('/api/pi/payments/approve', { method: 'POST', body: JSON.stringify({ paymentId }) })
                    .then((d) => { if (d && d.detail) reject(new Error(d.detail)); }).catch(reject);
            },
            onReadyForServerCompletion: (paymentId, txid) => {
                apiFetch('/api/pi/payments/complete', { method: 'POST', body: JSON.stringify({ paymentId, txid }) })
                    .then((d) => (d && d.status === 'completed' ? resolve(txid) : reject(new Error((d && d.detail) || 'Could not finish the payment.')))).catch(reject);
            },
            onCancel: (paymentId) => { apiFetch('/api/pi/payments/cancel', { method: 'POST', body: JSON.stringify({ paymentId }) }).catch(() => {}); reject(new Error('Payment cancelled.')); },
            onError: (err) => reject(err instanceof Error ? err : new Error('Pi payment failed.')),
        });
    });
}
