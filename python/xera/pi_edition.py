"""Pi edition rules: verify a Pi sign-in, link a Pi account to an EVOS account, and approve / complete Pi payments.

Pure logic with an injected `db` and `pi` (a small client), so it is tested without Supabase or the Pi servers.
Nothing the phone says is trusted: the Pi user id always comes from Pi's own /v2/me answer, and a payment's
amount and owner always come from Pi's own payment record.
"""
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Optional

RELINK_HOURS = 24
# purpose -> limits. Add a product here when it is ready to be sold for Pi. "support" just records the payment.
PURPOSES: Dict[str, dict] = {"support": {"min": 0.1, "max": 100.0}}


class PiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


class PiClient:
    """Talks to api.minepi.com. `http(method, path, headers, json)` returns (status, body)."""

    def __init__(self, http: Callable, api_key: str):
        self.http, self.key = http, api_key

    def me(self, access_token: str) -> dict:
        status, body = self.http("GET", "/v2/me", {"Authorization": f"Bearer {access_token}"}, None)
        if status != 200 or not isinstance(body, dict) or not body.get("uid"):
            raise PiError(401, "Pi could not confirm this sign-in. Open the app in the Pi Browser and try again.")
        return {"uid": str(body["uid"]), "username": str(body.get("username") or "")[:60]}

    def payment(self, payment_id: str) -> dict:
        status, body = self.http("GET", f"/v2/payments/{payment_id}", {"Authorization": f"Key {self.key}"}, None)
        if status != 200 or not isinstance(body, dict):
            raise PiError(404, "Payment not found at Pi.")
        return body

    def approve(self, payment_id: str) -> None:
        status, _ = self.http("POST", f"/v2/payments/{payment_id}/approve", {"Authorization": f"Key {self.key}"}, {})
        if status >= 300:
            raise PiError(502, "Pi did not accept the approval.")

    def complete(self, payment_id: str, txid: str) -> None:
        status, _ = self.http("POST", f"/v2/payments/{payment_id}/complete", {"Authorization": f"Key {self.key}"}, {"txid": txid})
        if status >= 300:
            raise PiError(502, "Pi did not accept the completion.")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def link_of_user(db, user_id: int) -> Optional[dict]:
    r = db.table("pi_accounts").select("*").eq("user_id", user_id).limit(1).execute().data or []
    return r[0] if r else None


def link_of_pi(db, pi_uid: str) -> Optional[dict]:
    r = db.table("pi_accounts").select("*").eq("pi_uid", pi_uid).limit(1).execute().data or []
    return r[0] if r else None


def sign_in(db, pi: PiClient, access_token: str) -> dict:
    """Who is this Pi user, and which EVOS account (if any) is linked to them."""
    who = pi.me(access_token)
    row = link_of_pi(db, who["uid"])
    return {"pi": who, "user_id": int(row["user_id"]) if row else None}


def link(db, pi: PiClient, user_id: int, access_token: str) -> dict:
    """Caller has already proven the EVOS side (session + password). This proves the Pi side and joins them."""
    who = pi.me(access_token)
    if link_of_user(db, user_id):
        raise PiError(409, "This account already has a Pi account linked. Unlink it first.")
    if link_of_pi(db, who["uid"]):
        raise PiError(409, "This Pi account is already linked to another EVOS account.")
    since = (_now() - timedelta(hours=RELINK_HOURS)).isoformat()
    recent = db.table("pi_unlink_log").select("at").eq("user_id", user_id).gte("at", since).limit(1).execute().data or []
    if recent:
        raise PiError(429, f"You unlinked a Pi account recently. Please wait {RELINK_HOURS} hours before linking again.")
    db.table("pi_accounts").insert({"user_id": user_id, "pi_uid": who["uid"], "pi_username": who["username"]}).execute()
    return who


def unlink(db, user_id: int) -> None:
    row = link_of_user(db, user_id)
    if not row:
        raise PiError(404, "No Pi account is linked.")
    db.table("pi_unlink_log").insert({"user_id": user_id, "pi_uid": row["pi_uid"]}).execute()
    db.table("pi_accounts").delete().eq("user_id", user_id).execute()


def _check_payment(db, user_id: int, p: dict) -> dict:
    link_row = link_of_user(db, user_id)
    if not link_row:
        raise PiError(403, "Link your Pi account before paying with Pi.")
    if str(p.get("user_uid")) != str(link_row["pi_uid"]):
        raise PiError(403, "This payment belongs to a different Pi account.")
    purpose = str((p.get("metadata") or {}).get("purpose") or "")
    rules = PURPOSES.get(purpose)
    if not rules:
        raise PiError(400, "This payment is not for something we sell.")
    amount = float(p.get("amount") or 0)
    if not (rules["min"] <= amount <= rules["max"]):
        raise PiError(400, f"Amount must be between {rules['min']} and {rules['max']} Pi.")
    return {"purpose": purpose, "amount": amount, "pi_uid": link_row["pi_uid"], "memo": str(p.get("memo") or "")[:140]}


def approve_payment(db, pi: PiClient, user_id: int, payment_id: str) -> dict:
    existing = (db.table("pi_payments").select("*").eq("payment_id", payment_id).limit(1).execute().data or [None])[0]
    if existing:
        if int(existing["user_id"]) != user_id:
            raise PiError(403, "This payment belongs to someone else.")
        return {"status": existing["status"]}
    p = pi.payment(payment_id)
    info = _check_payment(db, user_id, p)
    status = p.get("status") or {}
    if status.get("developer_approved") or status.get("cancelled") or status.get("user_cancelled"):
        raise PiError(409, "This payment can no longer be approved.")
    pi.approve(payment_id)
    db.table("pi_payments").insert({"payment_id": payment_id, "user_id": user_id, "pi_uid": info["pi_uid"], "purpose": info["purpose"],
                                    "amount": info["amount"], "memo": info["memo"], "status": "approved"}).execute()
    return {"status": "approved"}


def complete_payment(db, pi: PiClient, user_id: int, payment_id: str, txid: str) -> dict:
    row = (db.table("pi_payments").select("*").eq("payment_id", payment_id).limit(1).execute().data or [None])[0]
    if not row:
        # An unfinished payment from an earlier visit: check it against Pi and take it in now.
        p = pi.payment(payment_id)
        info = _check_payment(db, user_id, p)
        row = {"payment_id": payment_id, "user_id": user_id, "pi_uid": info["pi_uid"], "purpose": info["purpose"],
               "amount": info["amount"], "memo": info["memo"], "status": "approved"}
        db.table("pi_payments").insert(row).execute()
    if int(row["user_id"]) != user_id:
        raise PiError(403, "This payment belongs to someone else.")
    if row["status"] == "completed":
        return {"status": "completed"}
    p = pi.payment(payment_id)
    tx = p.get("transaction") or {}
    if not txid or str(tx.get("txid") or txid) != str(txid) or tx.get("verified") is False:
        raise PiError(400, "The blockchain transaction could not be verified.")
    pi.complete(payment_id, txid)
    db.table("pi_payments").update({"status": "completed", "txid": txid, "completed_at": _now().isoformat()}).eq("payment_id", payment_id).execute()
    return {"status": "completed", "purpose": row["purpose"]}


def cancel_payment(db, user_id: int, payment_id: str) -> None:
    db.table("pi_payments").update({"status": "cancelled"}).eq("payment_id", payment_id).eq("user_id", user_id).eq("status", "approved").execute()
