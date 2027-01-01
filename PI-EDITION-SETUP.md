# Pi edition: setup

The Pi edition is the same app as the Hub. It switches on by itself inside the Pi Browser (or on `pi.evoshub.xyz`, or with `?edition=pi`), hides XERA, and adds "Sign in with Pi", account linking and Pi payments.

## 1. Pi Developer Portal (once)
1. Open the Pi Browser, go to the Develop portal and register the app (or open the one you already made).
2. Set the app URL to your Pi address (for example `https://evoshub.xyz/appevoxera` or the Pi site you deploy).
3. Copy the app's **API key**. Never paste it in chat or in code.

## 2. Render (backend)
Add these environment variables, then redeploy:
- `PI_API_KEY` = the key from the portal.

Run `supabase/migrations/20261236_pi_edition_v1.sql` in Supabase.

## 3. Frontend
Deploy the Hub frontend as usual. Nothing else to set. For a separate Pi site, add the hostname to `PI_HOSTS` in `hub-frontend/public/edition.js`.

## 4. Testing
- In the Pi Browser, sign in with your password, open Profile, enter your password and tap **Link my Pi account**.
- Sign out, then use **Sign in with Pi** on the login page.
- With the app in sandbox mode, tap **Test payment: 0.1 Pi** on the Profile card.

## 5. Showing XERA later
When the XERA token exists on Pi, set `SHOW_XERA = true` in `hub-frontend/public/edition.js`.

## What is sold for Pi
Only the `support` purpose exists today (0.1 to 100 Pi, recorded, nothing delivered). To sell a product for Pi, add it to `PURPOSES` in `python/xera/pi_edition.py` and add its delivery step.

## Safety rules built in
- Linking needs the signed-in session **and** the account password, **and** a Pi sign-in checked with Pi's servers.
- One Pi account per EVOS account, and one EVOS account per Pi account.
- Unlinking needs the password, and a new link is blocked for 24 hours.
- Linking never moves balances.
- Payments are checked against Pi's own record (owner, amount, purpose) before approval and completion.
