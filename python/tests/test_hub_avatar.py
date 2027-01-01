import base64, io
import pytest
from PIL import Image
from tests.test_hub_chat import DB
from xera import hub_avatar as av


def png(w=600, h=300):
    b = io.BytesIO(); Image.new("RGB", (w, h), (10, 120, 200)).save(b, "PNG")
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


def test_process_squares_and_shrinks():
    out = Image.open(io.BytesIO(av.process(png())))
    assert out.size == (256, 256) and out.format == "JPEG"


@pytest.mark.parametrize("bad", ["", "hello", "data:image/gif;base64,AAAA", "data:image/png;base64,AAAA", "data:text/html;base64,PGI+"])
def test_rejects_non_images(bad):
    with pytest.raises(av.AvatarError):
        av.process(bad)


def test_rejects_huge():
    with pytest.raises(av.AvatarError) as e:
        av.process("data:image/png;base64," + base64.b64encode(b"0" * (av.MAX_RAW + 10)).decode())
    assert e.value.status == 413


def test_save_fetch_versions_remove_and_cooldown():
    db = DB({"user_avatars": []})
    v = av.save(db, 7, png())
    assert v > 1 and av.fetch(db, 7)[:2] == b"\xff\xd8"
    assert av.versions(db, [7, 8]) == {7: v}
    with pytest.raises(av.AvatarError) as e:
        av.save(db, 7, png())
    assert e.value.status == 429
    av.remove(db, 7)
    assert av.fetch(db, 7) is None
