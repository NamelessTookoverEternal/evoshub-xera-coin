"""Profile pictures. The browser shrinks the photo, the server re-encodes it (256px square JPEG, EXIF dropped)
and stores it in user_avatars. Served publicly by user id; the `?v=` number only busts the cache."""
import base64
import io
import re
from datetime import datetime, timezone

from PIL import Image, ImageOps

MAX_RAW = 1_500_000          # bytes of upload after base64 decoding
SIZE = 256
_URL = re.compile(r"^data:image/(jpeg|png|webp);base64,", re.I)


class AvatarError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status, self.msg = status, msg


def process(data_url: str) -> bytes:
    m = _URL.match(data_url or "")
    if not m:
        raise AvatarError(400, "Choose a JPG, PNG or WebP picture.")
    try:
        raw = base64.b64decode(data_url[m.end():], validate=False)
    except Exception:
        raise AvatarError(400, "That picture could not be read.")
    if len(raw) > MAX_RAW:
        raise AvatarError(413, "That picture is too big. Try a smaller one.")
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
        img = ImageOps.exif_transpose(img).convert("RGB")
    except Exception:
        raise AvatarError(400, "That file is not a valid picture.")
    img = ImageOps.fit(img, (SIZE, SIZE), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=82, optimize=True)
    return out.getvalue()


def version_of(ts) -> int:
    try:
        return int(datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp())
    except Exception:
        return 1


def save(db, uid: int, data_url: str) -> int:
    jpg = process(data_url)
    prev = db.table("user_avatars").select("updated_at").eq("user_id", uid).limit(1).execute().data or []
    if prev and datetime.now(timezone.utc).timestamp() - version_of(prev[0]["updated_at"]) < 5:
        raise AvatarError(429, "Please wait a few seconds before changing it again.")
    now = datetime.now(timezone.utc).isoformat()
    db.table("user_avatars").upsert({"user_id": uid, "data_b64": base64.b64encode(jpg).decode(), "updated_at": now}).execute()
    return version_of(now)


def remove(db, uid: int) -> None:
    db.table("user_avatars").delete().eq("user_id", uid).execute()


def versions(db, ids) -> dict:
    ids = sorted({int(i) for i in ids})
    out = {}
    for i in range(0, len(ids), 200):
        for r in db.table("user_avatars").select("user_id,updated_at").in_("user_id", ids[i:i + 200]).execute().data or []:
            out[int(r["user_id"])] = version_of(r["updated_at"])
    return out


def fetch(db, uid: int):
    r = db.table("user_avatars").select("data_b64").eq("user_id", uid).limit(1).execute().data or []
    return base64.b64decode(r[0]["data_b64"]) if r else None
