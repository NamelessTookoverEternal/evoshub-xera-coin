// Profile card: link or unlink a Pi account, and a small Pi payment test. Shown in the Pi edition only.
import { apiFetch } from './hub-api.js';
import { inPiBrowser, piToken, piPay } from './pi-sdk.js';

const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; if (tag === 'button') n.style.cssText = 'border:0;border-radius:12px;padding:10px 14px;background:#6f42c1;color:#fff;font:600 13px system-ui;cursor:pointer'; return n; };

export async function mountPiCard(box) {
    if (!box || document.documentElement.dataset.edition !== 'pi') return;
    box.hidden = false; box.textContent = '';
    let st = null;
    try { st = await apiFetch('/api/pi/status'); } catch (e) { /* offline */ }
    box.append(el('b', '', 'Pi account'));
    const msg = el('p', 'hp-note', '');
    if (!st || st.detail) { box.append(el('p', 'hp-note', 'Could not check your Pi link just now.')); return; }
    if (!st.configured) box.append(el('p', 'hp-note', 'Pi is not switched on on the server yet.'));
    const pw = el('input'); pw.type = 'password'; pw.placeholder = 'Your EVOS password'; pw.autocomplete = 'current-password'; pw.style.cssText = 'width:100%;margin:8px 0;padding:10px;border-radius:10px';
    const go = async (path, body, ok) => {
        msg.textContent = '';
        try { const d = await apiFetch(path, { method: 'POST', body: JSON.stringify(body) }); if (d && d.detail) throw new Error(d.detail); msg.textContent = ok; setTimeout(() => mountPiCard(box), 900); }
        catch (e) { msg.textContent = e.message || 'Something went wrong.'; }
    };
    if (st.linked) {
        box.append(el('p', '', `Linked to Pi account @${st.pi_username || 'pi'}. You can now sign in with Pi in the Pi Browser.`));
        box.append(pw);
        const un = el('button', 'hub-btn', 'Unlink Pi account'); un.type = 'button';
        un.addEventListener('click', () => go('/api/pi/unlink', { password: pw.value }, 'Unlinked.'));
        box.append(un);
        if (inPiBrowser()) {
            const t = el('button', 'hub-btn', 'Test payment: 0.1 Pi'); t.type = 'button'; t.style.marginLeft = '8px';
            t.addEventListener('click', async () => { msg.textContent = 'Waiting for Pi\u2026'; try { await piPay({ amount: 0.1, memo: 'EVOXERA support', purpose: 'support' }); msg.textContent = 'Payment complete. Thank you!'; } catch (e) { msg.textContent = e.message; } });
            box.append(t);
        }
    } else if (!inPiBrowser()) {
        box.append(el('p', 'hp-note', 'Open EVOXERA in the Pi Browser to link your Pi account.'));
    } else {
        box.append(el('p', 'hp-note', 'Link your Pi account so you can sign in with Pi. Linking never moves your balances.'), pw);
        const ln = el('button', 'hub-btn', 'Link my Pi account'); ln.type = 'button';
        ln.addEventListener('click', async () => {
            if (!pw.value) { msg.textContent = 'Enter your EVOS password first.'; return; }
            try { const accessToken = await piToken(); await go('/api/pi/link', { accessToken, password: pw.value }, 'Linked.'); } catch (e) { msg.textContent = e.message; }
        });
        box.append(ln);
    }
    box.append(msg);
}
