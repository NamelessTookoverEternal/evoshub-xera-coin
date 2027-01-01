// "Sign in with Pi" on the login page. Shown only in the Pi Browser. Works once a Pi account has been linked.
import { inPiBrowser, piToken } from './pi-sdk.js';
import { XERA_API } from './xera-public.js';
import { safeNext, notifyAuthChange, TOKEN_KEY, USER_KEY } from './evos-session.js';

if (inPiBrowser()) {
    const form = document.getElementById('loginForm');
    if (form) {
        const wrap = document.createElement('div'); wrap.style.cssText = 'margin:14px 0 0;text-align:center';
        wrap.innerHTML = '<button type="button" class="btn" id="piSignIn" style="background:#6f42c1">Sign in with Pi</button><p class="auth-error" id="piErr" role="alert"></p><p class="auth-foot">First time? Sign in with your password, then link Pi in Profile.</p>';
        form.after(wrap);
        const err = wrap.querySelector('#piErr'); const btn = wrap.querySelector('#piSignIn');
        btn.addEventListener('click', async () => {
            err.textContent = ''; btn.disabled = true;
            try {
                const accessToken = await piToken();
                const res = await fetch(`${XERA_API}/api/pi/auth`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ accessToken }) });
                const d = await res.json();
                if (!res.ok) throw new Error(d.detail || 'Pi sign-in failed.');
                if (!d.linked) throw new Error('This Pi account is not linked yet. Sign in with your password, then link Pi in Profile.');
                localStorage.setItem(TOKEN_KEY, d.token); localStorage.setItem(USER_KEY, JSON.stringify(d.user)); notifyAuthChange();
                location.assign(safeNext(new URLSearchParams(location.search).get('next') || '', '/appevoxera'));
            } catch (e) { err.textContent = e.message || 'Pi sign-in failed.'; btn.disabled = false; }
        });
    }
}
