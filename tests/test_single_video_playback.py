"""End-to-end desktop & mobile verification for single-video playback across Samarth Graphics."""

from __future__ import annotations

import base64
import io
import json
import socket
import threading
from pathlib import Path

import pytest
from flask_migrate import upgrade as alembic_upgrade
from PIL import Image
from playwright.sync_api import sync_playwright
from werkzeug.datastructures import FileStorage
from werkzeug.serving import make_server

from app import create_app
from app.extensions import db
from app.models import (
    Admin,
    PortfolioCategory,
    PortfolioMedia,
    PortfolioProject,
    PortfolioTranslation,
    Role,
)
from app.services.media_service import (
    save_validated_catalog_image,
    save_validated_showcase_video,
)
from app.services.public_cache import invalidate_public_cache
from app.services.seed_service import seed_portfolio_catalog, seed_rbac


def _make_png_bytes(width: int = 320, height: int = 180) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=(229, 167, 67)).save(buf, format="PNG")
    return buf.getvalue()


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _generate_playable_webm_bytes() -> bytes:
    """Create a real playable multi-second WebM video via headless Chromium MediaRecorder."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            data_b64 = page.evaluate(
                """async () => {
                    const canvas = document.createElement('canvas');
                    canvas.width = 64;
                    canvas.height = 64;
                    const ctx = canvas.getContext('2d');
                    const stream = canvas.captureStream(10);
                    const recorder = new MediaRecorder(stream, { mimeType: 'video/webm' });
                    const chunks = [];
                    recorder.ondataavailable = (event) => {
                        if (event.data && event.data.size > 0) chunks.push(event.data);
                    };
                    const stopped = new Promise((resolve) => {
                        recorder.onstop = resolve;
                    });
                    recorder.start();
                    for (let i = 0; i < 16; i += 1) {
                        ctx.fillStyle = i % 2 === 0 ? '#E5A743' : '#171717';
                        ctx.fillRect(0, 0, 64, 64);
                        ctx.fillStyle = '#FFFFFF';
                        ctx.fillText(String(i), 20, 36);
                        await new Promise((r) => setTimeout(r, 250));
                    }
                    recorder.stop();
                    await stopped;
                    const blob = new Blob(chunks, { type: 'video/webm' });
                    const bytes = new Uint8Array(await blob.arrayBuffer());
                    let bin = '';
                    for (const byte of bytes) {
                        bin += String.fromCharCode(byte);
                    }
                    return btoa(bin);
                }"""
            )
            return base64.b64decode(data_b64)
        finally:
            browser.close()


@pytest.fixture(scope="module")
def playable_webm_bytes() -> bytes:
    return _generate_playable_webm_bytes()


@pytest.fixture(scope="module")
def live_video_site(tmp_path_factory: Path, playable_webm_bytes: bytes):
    """Launch an isolated Flask test server with homepage, gallery, portfolio, detail & admin videos."""
    root_dir = tmp_path_factory.mktemp("single_video_site")
    db_file = root_dir / "single_video.db"
    upload_dir = root_dir / "uploads"

    test_app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "UPLOAD_FOLDER": str(upload_dir),
            "WTF_CSRF_ENABLED": True,
        },
    )

    with test_app.app_context():
        invalidate_public_cache()
        alembic_upgrade()
        seed_rbac()
        seed_portfolio_catalog()

        admin_role = db.session.query(Role).filter_by(slug="super-admin").one()
        admin = Admin(
            username="video_admin",
            email="video-admin@samarth.test",
            full_name="Video Admin",
            is_active=True,
        )
        admin.set_password("AdminPass!2026")
        admin.roles.append(admin_role)
        db.session.add(admin)

        cat_video = db.session.query(PortfolioCategory).filter_by(slug="bailgada-videos").one()

        with test_app.test_request_context():
            thumb_saved = save_validated_catalog_image(
                FileStorage(
                    io.BytesIO(_make_png_bytes(320, 180)),
                    filename="video-cover.png",
                    content_type="image/png",
                ),
                bucket="portfolio",
            )
            video_paths = [
                save_validated_showcase_video(
                    FileStorage(
                        io.BytesIO(playable_webm_bytes),
                        filename=f"clip-{idx}.webm",
                        content_type="video/webm",
                    )
                ).video_media_path
                for idx in range(1, 13)
            ]

        # First 2 videos on homepage: uploaded videos (lazy click-to-load)
        # 3rd video on homepage: YouTube embed (lazy click-to-load)
        # Videos 4..11: uploaded videos (so /videos/ has 11+ items across 2 pages)
        # Video 12: detail showcase project with BOTH uploaded video AND Vimeo embed
        created_projects: list[PortfolioProject] = []
        for idx in range(1, 13):
            is_yt_only = idx == 3
            proj = PortfolioProject(
                category_id=cat_video.id,
                slug=f"showcase-video-{idx:02d}",
                portfolio_domain="bailgada_video",
                is_published=True,
                is_featured=(idx <= 3),
                display_order=idx,
                video_media_path=None if is_yt_only else video_paths[idx - 1],
                external_embed_url=(
                    "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
                    if is_yt_only
                    else ("https://vimeo.com/12345678" if idx == 12 else None)
                ),
            )
            proj.translations.extend(
                [
                    PortfolioTranslation(
                        language_code="en",
                        title=f"Showcase Video {idx:02d}",
                        description=f"Test video project {idx:02d}.",
                    ),
                    PortfolioTranslation(
                        language_code="mr",
                        title=f"व्हिडिओ {idx:02d}",
                        description=f"चाचणी व्हिडिओ {idx:02d}.",
                    ),
                ]
            )
            proj.media_items.append(
                PortfolioMedia(
                    image_path=thumb_saved.image_path,
                    alt_text_en=f"Thumb {idx:02d}",
                    is_cover=True,
                )
            )
            db.session.add(proj)
            created_projects.append(proj)

        db.session.commit()
        detail_slug = "showcase-video-12"
        edit_project_id = created_projects[0].id

    port = _find_free_port()
    server = make_server("127.0.0.1", port, test_app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        yield {
            "app": test_app,
            "base_url": f"http://127.0.0.1:{port}",
            "detail_slug": detail_slug,
            "edit_project_id": edit_project_id,
        }
    finally:
        server.shutdown()
        thread.join(timeout=5)
        with test_app.app_context():
            invalidate_public_cache()
            db.session.remove()
            db.engine.dispose()


def _assert_single_playing_in_page(page, expected_index: int | None) -> None:
    states = page.evaluate(
        "() => Array.from(document.querySelectorAll('video')).map((v) => ({ paused: v.paused, ended: v.ended }))"
    )
    assert len(states) > 0
    if expected_index is not None:
        assert len(states) > expected_index
    for idx, state in enumerate(states):
        if expected_index is not None and idx == expected_index:
            assert state["paused"] is False, f"Expected video[{idx}] to be playing, got {state}"
        else:
            assert state["paused"] is True, f"Expected video[{idx}] to be paused, got {state}"


def test_video_manager_assets_served_and_wired(live_video_site):
    """Centralized video playback manager module is served cleanly and wired in main.js and admin.js."""
    client = live_video_site["app"].test_client()

    vm_resp = client.get("/static/js/video_manager.js")
    assert vm_resp.status_code == 200
    vm_js = vm_resp.get_data(as_text=True)
    for token in (
        "class VideoPlaybackManager",
        "initVideoPlaybackManager",
        "prepareLazyEmbedUrl",
        "new WeakSet()",
        "MutationObserver",
        "addEventListener('play'",
    ):
        assert token in vm_js

    main_js = client.get("/static/js/main.js").get_data(as_text=True)
    assert "./video_manager.js" in main_js
    assert "initVideoPlaybackManager" in main_js

    admin_js = client.get("/static/js/admin.js").get_data(as_text=True)
    assert "./video_manager.js" in admin_js
    assert "initVideoPlaybackManager" in admin_js


@pytest.mark.parametrize(
    ("mode", "context_kwargs"),
    [
        ("desktop", {"viewport": {"width": 1280, "height": 800}}),
        ("mobile", {"viewport": {"width": 390, "height": 844}, "has_touch": True, "is_mobile": True}),
    ],
)
def test_single_video_playback_across_site_desktop_and_mobile(
    live_video_site, mode: str, context_kwargs: dict
):
    """Verify single-video playback on homepage, /videos/ (paginated + dynamic), /portfolio/, and detail."""
    base_url = live_video_site["base_url"]
    detail_slug = live_video_site["detail_slug"]
    edit_project_id = live_video_site["edit_project_id"]

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(**context_kwargs)
        page = context.new_page()

        console_errors: list[str] = []
        page_errors: list[str] = []
        page.on(
            "console",
            lambda msg: console_errors.append(f"[{page.url}] ({msg.location}) {msg.text}")
            if msg.type == "error"
            else None,
        )
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        # Stub third-party YouTube / Vimeo embed requests so tests are fast, offline-safe, and inspectable.
        yt_stub_html = """<!doctype html><html><body>
            <div id="yt-mock">YouTube Mock</div>
            <script>
                window.__received = [];
                window.addEventListener('message', (event) => {
                    window.__received.push(event.data);
                    document.getElementById('yt-mock').setAttribute('data-messages', JSON.stringify(window.__received));
                });
            </script>
        </body></html>"""
        vimeo_stub_html = """<!doctype html><html><body>
            <div id="vimeo-mock">Vimeo Mock</div>
            <script>
                window.__received = [];
                window.addEventListener('message', (event) => {
                    window.__received.push(event.data);
                    document.getElementById('vimeo-mock').setAttribute('data-messages', JSON.stringify(window.__received));
                });
            </script>
        </body></html>"""
        page.route(
            "https://www.youtube-nocookie.com/**",
            lambda route: route.fulfill(
                status=200,
                content_type="text/html",
                body=yt_stub_html,
            ),
        )
        page.route(
            "https://player.vimeo.com/**",
            lambda route: route.fulfill(
                status=200,
                content_type="text/html",
                body=vimeo_stub_html,
            ),
        )
        page.route(
            "https://fonts.googleapis.com/**",
            lambda route: route.fulfill(status=200, content_type="text/css", body=""),
        )
        page.route(
            "https://fonts.gstatic.com/**",
            lambda route: route.fulfill(status=200, content_type="font/woff2", body=b""),
        )

        # ------------------------------------------------------------------
        # 1. VIDEO GALLERY (/en/videos/) + PAGINATION + DYNAMIC VIDEOS
        # ------------------------------------------------------------------
        page.goto(f"{base_url}/en/videos/", wait_until="networkidle")
        assert page.locator("video.video-card__player").count() >= 3

        # Track loadstart counts on the first 3 videos to prove we never reload unnecessarily.
        page.evaluate(
            """() => {
                window.__loadStarts = [0, 0, 0];
                const videos = Array.from(document.querySelectorAll('video.video-card__player')).slice(0, 3);
                videos.forEach((v, idx) => {
                    v.addEventListener('loadstart', () => { window.__loadStarts[idx] += 1; });
                });
            }"""
        )

        # Direct surface tap/click parity (desktop mouse click & mobile touch tap)
        videos = page.locator("video.video-card__player")
        videos.nth(0).scroll_into_view_if_needed()
        box0 = videos.nth(0).bounding_box()
        assert box0 is not None
        tap0_x = box0["x"] + box0["width"] / 2
        tap0_y = box0["y"] + box0["height"] / 2
        if mode == "mobile":
            page.touchscreen.tap(tap0_x, tap0_y)
        else:
            page.mouse.click(tap0_x, tap0_y)
        page.wait_for_function("() => !document.querySelectorAll('video.video-card__player')[0].paused")
        _assert_single_playing_in_page(page, 0)

        videos.nth(1).scroll_into_view_if_needed()
        box1 = videos.nth(1).bounding_box()
        assert box1 is not None
        tap1_x = box1["x"] + box1["width"] / 2
        tap1_y = box1["y"] + box1["height"] / 2
        if mode == "mobile":
            page.touchscreen.tap(tap1_x, tap1_y)
        else:
            page.mouse.click(tap1_x, tap1_y)
        page.wait_for_function("() => !document.querySelectorAll('video.video-card__player')[1].paused")
        _assert_single_playing_in_page(page, 1)

        # Tapping/clicking the active video again pauses it
        videos.nth(1).scroll_into_view_if_needed()
        box1_again = videos.nth(1).bounding_box()
        assert box1_again is not None
        if mode == "mobile":
            page.touchscreen.tap(
                box1_again["x"] + box1_again["width"] / 2,
                box1_again["y"] + box1_again["height"] / 2,
            )
        else:
            page.mouse.click(
                box1_again["x"] + box1_again["width"] / 2,
                box1_again["y"] + box1_again["height"] / 2,
            )
        page.wait_for_function("() => document.querySelectorAll('video.video-card__player')[1].paused")
        _assert_single_playing_in_page(page, None)

        if mode == "mobile":
            # Vertical swipe gesture across video[0] must NOT accidentally start playback
            videos.nth(0).scroll_into_view_if_needed()
            page.evaluate(
                """() => {
                    const v = document.querySelectorAll('video.video-card__player')[0];
                    const r = v.getBoundingClientRect();
                    const x = r.left + r.width / 2;
                    const y = r.top + r.height * 0.35;
                    const tStart = new Touch({ identifier: 101, target: v, clientX: x, clientY: y });
                    const tMove = new Touch({ identifier: 101, target: v, clientX: x, clientY: y + 30 });
                    v.dispatchEvent(new TouchEvent('touchstart', { bubbles: true, cancelable: true, touches: [tStart], changedTouches: [tStart] }));
                    v.dispatchEvent(new TouchEvent('touchmove', { bubbles: true, cancelable: true, touches: [tMove], changedTouches: [tMove] }));
                    v.dispatchEvent(new TouchEvent('touchend', { bubbles: true, cancelable: true, touches: [], changedTouches: [tMove] }));
                }"""
            )
            page.wait_for_timeout(150)
            _assert_single_playing_in_page(page, None)

        # Play Video A -> Video A plays
        page.evaluate("() => document.querySelectorAll('video.video-card__player')[0].play()")
        page.wait_for_function("() => !document.querySelectorAll('video.video-card__player')[0].paused")
        _assert_single_playing_in_page(page, 0)

        # Let Video A advance briefly so we can verify resume keeps position without reload
        page.wait_for_timeout(180)

        # Play Video B -> Video A pauses immediately and Video B starts playing
        page.evaluate("() => document.querySelectorAll('video.video-card__player')[1].play()")
        page.wait_for_function(
            "() => document.querySelectorAll('video.video-card__player')[0].paused && !document.querySelectorAll('video.video-card__player')[1].paused"
        )
        _assert_single_playing_in_page(page, 1)

        paused_time_a = page.evaluate(
            "() => document.querySelectorAll('video.video-card__player')[0].currentTime"
        )
        assert paused_time_a > 0

        # Play Video C -> Video B pauses immediately and Video C starts playing
        page.evaluate("() => document.querySelectorAll('video.video-card__player')[2].play()")
        page.wait_for_function(
            "() => document.querySelectorAll('video.video-card__player')[1].paused && !document.querySelectorAll('video.video-card__player')[2].paused"
        )
        _assert_single_playing_in_page(page, 2)

        # Replay Video A -> Video C pauses immediately, Video A resumes without reload
        page.evaluate("() => document.querySelectorAll('video.video-card__player')[0].play()")
        page.wait_for_function(
            "() => document.querySelectorAll('video.video-card__player')[2].paused && !document.querySelectorAll('video.video-card__player')[0].paused"
        )
        _assert_single_playing_in_page(page, 0)
        load_starts = page.evaluate("() => window.__loadStarts")
        assert max(load_starts) <= 1, f"Videos reloaded unnecessarily: {load_starts}"

        # Dynamic gallery injection + synchronous play + DOM removal cleanup
        page.evaluate(
            """() => {
                const grid = document.querySelector('.video-grid');
                const existingSrc = document.querySelector('video.video-card__player source').getAttribute('src');
                const dynVideo = document.createElement('video');
                dynVideo.id = 'dynamic-test-video';
                dynVideo.className = 'video-card__player';
                dynVideo.controls = true;
                dynVideo.playsInline = true;
                dynVideo.src = existingSrc;
                grid.appendChild(dynVideo);
                // Synchronous play before MutationObserver microtask
                dynVideo.play();
            }"""
        )
        page.wait_for_function(
            "() => document.querySelectorAll('video.video-card__player')[0].paused && !document.getElementById('dynamic-test-video').paused"
        )
        dyn_count = page.locator("video.video-card__player").count()
        _assert_single_playing_in_page(page, dyn_count - 1)

        # Removing an actively playing dynamic video pauses it cleanly
        removed_paused = page.evaluate(
            """() => {
                const v = document.getElementById('dynamic-test-video');
                v.remove();
                return new Promise((resolve) => setTimeout(() => resolve(v.paused), 50));
            }"""
        )
        assert removed_paused is True

        # Navigate to Page 2 of paginated video gallery
        page2_link = page.locator('.pagination__control[href*="page=2"]')
        page2_link.scroll_into_view_if_needed()
        if mode == "mobile":
            page2_link.tap()
        else:
            page2_link.click()
        page.wait_for_url("**/videos/?page=2")
        page.wait_for_load_state("networkidle")
        assert page.locator("video.video-card__player").count() >= 2

        page.evaluate("() => document.querySelectorAll('video.video-card__player')[0].play()")
        page.wait_for_function("() => !document.querySelectorAll('video.video-card__player')[0].paused")
        _assert_single_playing_in_page(page, 0)

        page.evaluate("() => document.querySelectorAll('video.video-card__player')[1].play()")
        page.wait_for_function(
            "() => document.querySelectorAll('video.video-card__player')[0].paused && !document.querySelectorAll('video.video-card__player')[1].paused"
        )
        _assert_single_playing_in_page(page, 1)

        # Simulate custom video player control button calling video.play()
        page.evaluate(
            """() => {
                const targetVideo = document.querySelectorAll('video.video-card__player')[0];
                const customBtn = document.createElement('button');
                customBtn.id = 'custom-control-play';
                customBtn.type = 'button';
                customBtn.textContent = 'Custom Play';
                customBtn.addEventListener('click', () => targetVideo.play());
                targetVideo.parentElement.appendChild(customBtn);
            }"""
        )
        if mode == "mobile":
            page.locator("#custom-control-play").tap()
        else:
            page.locator("#custom-control-play").click()
        page.wait_for_function(
            "() => !document.querySelectorAll('video.video-card__player')[0].paused && document.querySelectorAll('video.video-card__player')[1].paused"
        )
        _assert_single_playing_in_page(page, 0)

        # ------------------------------------------------------------------
        # 2. HOMEPAGE LAZY VIDEO MOSAIC (/en/)
        # ------------------------------------------------------------------
        page.goto(f"{base_url}/en/", wait_until="networkidle")
        assert page.locator("#videos video").count() == 0
        assert page.locator("#videos iframe").count() == 0

        file_triggers = page.locator("#videos [data-video-file-load]")
        embed_triggers = page.locator("#videos [data-video-load]")
        assert file_triggers.count() == 2
        assert embed_triggers.count() == 1

        # Trigger lazy Video A by tapping/clicking play button
        first_file_btn = file_triggers.nth(0)
        first_file_btn.scroll_into_view_if_needed()
        if mode == "mobile":
            first_file_btn.tap()
        else:
            first_file_btn.click()
        page.wait_for_function("() => document.querySelectorAll('#videos video').length === 1 && !document.querySelector('#videos video').paused")
        assert page.locator("#videos video").first.get_attribute("playsinline") is not None
        assert page.locator("#videos video").first.get_attribute("webkit-playsinline") is not None

        # Trigger lazy Video B (sub-tile) — verify caption does not hijack tap and playback starts inline
        second_file_box = page.locator("#videos .video-lazy-box[data-video-src]:has([data-video-file-load])").first
        second_file_box.scroll_into_view_if_needed()
        if mode == "mobile":
            second_file_box.tap()
        else:
            second_file_box.click()
        page.wait_for_function(
            """() => {
                const vids = document.querySelectorAll('#videos video');
                return vids.length === 2 && vids[0].paused && !vids[1].paused;
            }"""
        )

        # Replay Video A using custom/direct controls -> Video B pauses
        page.evaluate("() => document.querySelectorAll('#videos video')[0].play()")
        page.wait_for_function(
            """() => {
                const vids = document.querySelectorAll('#videos video');
                return !vids[0].paused && vids[1].paused;
            }"""
        )

        # Trigger lazy YouTube embed Video C -> Video A pauses and iframe mounts with enablejsapi=1
        embed_btn = embed_triggers.first
        embed_btn.scroll_into_view_if_needed()
        if mode == "mobile":
            embed_btn.tap()
        else:
            embed_btn.click()
        page.wait_for_function(
            """() => {
                const vids = document.querySelectorAll('#videos video');
                const frames = document.querySelectorAll('#videos iframe');
                return vids.length === 2 && vids[0].paused && vids[1].paused && frames.length === 1;
            }"""
        )
        iframe_src = page.locator("#videos iframe").first.get_attribute("src") or ""
        assert "enablejsapi=1" in iframe_src
        assert "playsinline=1" in iframe_src
        assert "youtube-nocookie.com/embed/dQw4w9WgXcQ" in iframe_src

        # Track iframe load count and wait for mock iframe to be ready
        page.frame_locator("#videos iframe").locator("#yt-mock").wait_for(state="attached")
        page.evaluate(
            """() => {
                const frame = document.querySelector('#videos iframe');
                window.__iframeLoadCount = 0;
                frame.addEventListener('load', () => { window.__iframeLoadCount += 1; });
            }"""
        )

        # Replay Video B -> must send pauseVideo postMessage to YouTube iframe without reloading it
        page.evaluate("() => document.querySelectorAll('#videos video')[1].play()")
        page.wait_for_function("() => !document.querySelectorAll('#videos video')[1].paused")
        page.frame_locator("#videos iframe").locator(
            '#yt-mock[data-messages*="pauseVideo"]'
        ).wait_for(state="attached")
        yt_messages_json = (
            page.frame_locator("#videos iframe")
            .locator("#yt-mock")
            .get_attribute("data-messages")
            or "[]"
        )
        assert "pauseVideo" in yt_messages_json, yt_messages_json
        assert page.evaluate("() => window.__iframeLoadCount") == 0

        # Simulate YouTube iframe notifying parent via postMessage that it resumed playing -> Video B must pause
        yt_frame = next(f for f in page.frames if "youtube-nocookie.com" in f.url)
        yt_frame.evaluate(
            "() => window.parent.postMessage(JSON.stringify({ event: 'onStateChange', info: 1 }), '*')"
        )
        page.wait_for_function("() => document.querySelectorAll('#videos video')[1].paused")

        # ------------------------------------------------------------------
        # 3. PORTFOLIO ARCHIVE (/en/portfolio/)
        # ------------------------------------------------------------------
        page.goto(f"{base_url}/en/portfolio/", wait_until="networkidle")
        assert page.locator("video.project-card__img").count() >= 2

        page.evaluate("() => document.querySelectorAll('video.project-card__img')[0].play()")
        page.wait_for_function("() => !document.querySelectorAll('video.project-card__img')[0].paused")
        _assert_single_playing_in_page(page, 0)

        page.evaluate("() => document.querySelectorAll('video.project-card__img')[1].play()")
        page.wait_for_function(
            "() => document.querySelectorAll('video.project-card__img')[0].paused && !document.querySelectorAll('video.project-card__img')[1].paused"
        )
        _assert_single_playing_in_page(page, 1)

        # ------------------------------------------------------------------
        # 4. PORTFOLIO DETAIL (/en/portfolio/<slug>) — HTML5 video + Embed iframe
        # ------------------------------------------------------------------
        page.goto(f"{base_url}/en/portfolio/{detail_slug}", wait_until="networkidle")
        assert page.locator("video.detail-video-player").count() == 1
        assert page.locator("iframe.detail-video-iframe").count() == 1

        page.evaluate("() => document.querySelector('video.detail-video-player').play()")
        page.wait_for_function("() => !document.querySelector('video.detail-video-player').paused")

        # Playing / sending Vimeo 'play' postMessage from the detail iframe pauses the HTML5 video immediately
        page.frame_locator("iframe.detail-video-iframe").locator("#vimeo-mock").wait_for(state="attached")
        vimeo_frame = next(f for f in page.frames if "player.vimeo.com" in f.url)
        vimeo_frame.evaluate(
            "() => window.parent.postMessage(JSON.stringify({ event: 'play' }), '*')"
        )
        page.wait_for_function("() => document.querySelector('video.detail-video-player').paused")

        # Playing the HTML5 video sends pause postMessage to Vimeo iframe without reloading it
        page.evaluate(
            """() => {
                window.__detailIframeLoads = 0;
                document.querySelector('iframe.detail-video-iframe').addEventListener('load', () => {
                    window.__detailIframeLoads += 1;
                });
            }"""
        )
        page.evaluate("() => document.querySelector('video.detail-video-player').play()")
        page.wait_for_function("() => !document.querySelector('video.detail-video-player').paused")
        page.frame_locator("iframe.detail-video-iframe").locator(
            '#vimeo-mock[data-messages*="pause"]'
        ).wait_for(state="attached")
        vimeo_messages = [
            json.loads(entry)
            for entry in json.loads(
                page.frame_locator("iframe.detail-video-iframe")
                .locator("#vimeo-mock")
                .get_attribute("data-messages")
                or "[]"
            )
        ]
        assert any(msg.get("method") == "pause" for msg in vimeo_messages), vimeo_messages
        assert page.evaluate("() => window.__detailIframeLoads") == 0

        # ------------------------------------------------------------------
        # 5. NO DUPLICATE EVENT LISTENERS + CUSTOM CONTROLS
        # ------------------------------------------------------------------
        duplicate_check = page.evaluate(
            """async () => {
                const mod = await import('/static/js/video_manager.js');
                const mgr = mod.getVideoPlaybackManager();
                const vid = document.querySelector('video.detail-video-player');
                // Calling scan/registerVideo repeatedly must return false and never attach duplicate listeners.
                const added1 = mgr.registerVideo(vid);
                mgr.scan(document);
                mgr.scan(document);

                let handleCount = 0;
                const origHandle = mgr.handleVideoPlay.bind(mgr);
                mgr.handleVideoPlay = (target) => {
                    handleCount += 1;
                    return origHandle(target);
                };
                vid.pause();
                await vid.play();
                mgr.handleVideoPlay = origHandle;
                return { added1, handleCount };
            }"""
        )
        assert duplicate_check["added1"] is False
        assert duplicate_check["handleCount"] == 1

        # ------------------------------------------------------------------
        # 6. ADMIN VIDEO EDIT PAGE (/admin/portfolio/<id>/edit/)
        # ------------------------------------------------------------------
        page.goto(f"{base_url}/admin/login/", wait_until="networkidle")
        page.fill('input[name="identifier"]', "video_admin")
        page.fill('input[name="password"]', "AdminPass!2026")
        page.click('button[type="submit"]')
        page.wait_for_url("**/admin/**")

        page.goto(f"{base_url}/admin/portfolio/{edit_project_id}/edit/", wait_until="networkidle")
        assert page.locator(".current-post-media video").count() == 1
        page.evaluate(
            """() => {
                const current = document.querySelector('.current-post-media video');
                const previewZone = document.querySelector('[data-upload-preview]');
                const second = document.createElement('video');
                second.id = 'admin-preview-video';
                second.controls = true;
                second.src = current.getAttribute('src');
                previewZone.appendChild(second);
            }"""
        )
        page.evaluate("() => document.querySelector('.current-post-media video').play()")
        page.wait_for_function("() => !document.querySelector('.current-post-media video').paused")
        page.evaluate("() => document.getElementById('admin-preview-video').play()")
        page.wait_for_function(
            "() => document.querySelector('.current-post-media video').paused && !document.getElementById('admin-preview-video').paused"
        )

        assert console_errors == [], f"Console errors on {mode}: {console_errors}"
        assert page_errors == [], f"Uncaught page errors on {mode}: {page_errors}"

        context.close()
        browser.close()
