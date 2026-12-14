"""Same-origin thumbnail proxy helpers for Maaike feed cards."""

from __future__ import annotations

from pathlib import Path

from maaike.feed import feed_card, parse_media_urls
from maaike.repository import StoredPost
from maaike.thumbnails import (
    cache_key,
    cover_api_path,
    media_api_path,
    rewrite_feed_media,
    save_compressed_jpeg,
)


def test_parse_media_skips_permalink_hosts() -> None:
    raw = "https://www.instagram.com/p/abc/\nhttps://scontent.cdninstagram.com/v/t51/x.jpg"
    items = parse_media_urls(raw)
    assert len(items) == 1
    assert items[0]["kind"] == "image"


def test_parse_media_accepts_json_array() -> None:
    raw = '["https://scontent.cdninstagram.com/v/t51/a.jpg", "https://scontent.cdninstagram.com/v/t51/b.mp4"]'
    items = parse_media_urls(raw)
    assert [item["kind"] for item in items] == ["image", "video"]


def test_rewrite_feed_media_uses_proxy_paths() -> None:
    media = [
        {"url": "https://scontent.cdninstagram.com/v/t51/a.jpg", "kind": "image"},
        {"url": "https://scontent.cdninstagram.com/v/t51/b.mp4", "kind": "video"},
        {"url": "https://scontent.cdninstagram.com/v/t51/c.jpg", "kind": "image"},
    ]
    out = rewrite_feed_media(media, client_id=1, post_id=42, has_cover_candidate=True)
    assert out == [
        {"url": media_api_path(1, 42, 0), "kind": "image"},
        {"url": media_api_path(1, 42, 1), "kind": "image"},
    ]


def test_feed_card_cover_is_same_origin_when_client_set() -> None:
    post = StoredPost(
        post_id=9,
        platform="instagram",
        published_at="2026-11-05T18:03:17+0000",
        content_kind="carousel_album",
        permalink="https://www.instagram.com/p/x/",
        views=1,
        likes=2,
        comments=0,
        shares=None,
        saves=None,
        clicks=None,
        last_synced_at=None,
        format_id=None,
        format_name=None,
        pillar_id=None,
        pillar_name=None,
        hook="",
        external_id="17922651387449703",
        account_name="redrock.agency",
        caption="hello",
        media_urls="https://scontent.cdninstagram.com/v/t51/a.jpg",
    )
    card = feed_card(post, client_id=1)
    assert card["cover_url"] == cover_api_path(1, 9)
    assert card["media"][0]["url"].startswith("/api/clients/1/posts/9/media-file/")


class _Body:
    def __init__(self, payload: bytes, headers: dict[str, str]) -> None:
        self.status_code = 200
        self.headers = headers
        self.payload = payload
        self.pulled = 0

    def iter_content(self, chunk_size: int = 1024):
        view = self.payload
        for start in range(0, len(view), chunk_size):
            piece = view[start : start + chunk_size]
            self.pulled += len(piece)
            yield piece

    def close(self) -> None:
        return None


class _Session:
    def __init__(self, response: _Body) -> None:
        self.response = response

    def get(self, *args, **kwargs):
        return self.response


def test_video_download_does_not_read_the_body() -> None:
    from maaike.thumbnails import download_image_bytes

    body = _Body(b"\x00" * 200_000, {"Content-Type": "video/mp4", "Content-Length": "80000000"})
    got = download_image_bytes("https://cdn.example/reel.mp4", session=_Session(body))
    assert got is None
    assert body.pulled == 0


def test_oversized_image_is_dropped_while_streaming() -> None:
    from maaike.thumbnails import MAX_IMAGE_BYTES, download_image_bytes

    body = _Body(b"\xff\xd8" + (b"\x00" * (MAX_IMAGE_BYTES + 50_000)), {"Content-Type": "image/jpeg"})
    got = download_image_bytes("https://cdn.example/huge.jpg", session=_Session(body))
    assert got is None
    assert body.pulled <= MAX_IMAGE_BYTES + 64 * 1024


def test_small_jpeg_is_kept() -> None:
    from PIL import Image
    import io

    from maaike.thumbnails import download_image_bytes

    raw = io.BytesIO()
    Image.new("RGB", (8, 8), color=(10, 20, 30)).save(raw, format="JPEG")
    payload = raw.getvalue()
    body = _Body(payload, {"Content-Type": "image/jpeg", "Content-Length": str(len(payload))})
    got = download_image_bytes("https://cdn.example/cover", session=_Session(body))
    assert got == payload


def test_save_compressed_jpeg_and_cache_key(tmp_path: Path) -> None:
    from PIL import Image

    src = tmp_path / "src.png"
    Image.new("RGB", (32, 32), color=(20, 80, 160)).save(src, format="PNG")
    target = tmp_path / "cover.jpg"
    assert save_compressed_jpeg(src.read_bytes(), target)
    assert target.stat().st_size > 0
    assert cache_key("instagram", "17922651387449703") == "instagram_17922651387449703"
