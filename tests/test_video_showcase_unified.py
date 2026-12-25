"""Tests for standardized video player component, More Creative Work previews, and video fallbacks."""

from __future__ import annotations

import base64
import io
import re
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
    PortfolioCategory,
    PortfolioMedia,
    PortfolioProject,
    PortfolioTranslation,
)
from app.services.media_service import (
    save_validated_catalog_image,
    save_validated_showcase_video,
)
from app.services.public_cache import invalidate_public_cache
from app.services.seed_service import seed_portfolio_catalog, seed_rbac


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _make_png_bytes(width: int = 320, height: int = 240) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=(229, 167, 67)).save(buf, format="PNG")
    return buf.getvalue()


def _minimal_mp4_header(size_pad: int = 64) -> bytes:
    return b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2avc1mp41" + (b"\x00" * size_pad)


def _generate_playable_webm_bytes() -> bytes:
    """Create a real playable WebM video using headless Chromium MediaRecorder."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            data_b64 = page.evaluate(
                """async () => {
                    const canvas = document.createElement('canvas');
                    canvas.width = 128;
                    canvas.height = 96;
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
                    for (let i = 0; i < 12; i += 1) {
                        ctx.fillStyle = i % 2 === 0 ? '#E5A743' : '#171717';
                        ctx.fillRect(0, 0, 128, 96);
                        ctx.fillStyle = '#FFFFFF';
                        ctx.fillText(String(i), 50, 52);
                        await new Promise((r) => setTimeout(r, 120));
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


def test_more_creative_work_and_portfolio_render_videos_without_thumbnails(tmp_path: Path):
    """Valid MP4/WebM/embed videos without cover thumbnails render video players, never Preview Unavailable."""
    db_file = tmp_path / "unified_video.db"
    upload_dir = tmp_path / "uploads"
    app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "UPLOAD_FOLDER": str(upload_dir),
        },
    )

    with app.app_context():
        invalidate_public_cache()
        alembic_upgrade()
        seed_rbac()
        seed_portfolio_catalog()

        cat_video = db.session.query(PortfolioCategory).filter_by(slug="bailgada-videos").one()
        cat_banner = db.session.query(PortfolioCategory).filter_by(slug="banner-designs").one()

        with app.test_request_context():
            mp4_saved = save_validated_showcase_video(
                FileStorage(
                    io.BytesIO(_minimal_mp4_header()),
                    filename="race-mp4.mp4",
                    content_type="video/mp4",
                )
            )
            webm_saved = save_validated_showcase_video(
                FileStorage(
                    io.BytesIO(b"\x1a\x45\xdf\xa3" + b"\x00" * 64),
                    filename="race-webm.webm",
                    content_type="video/webm",
                )
            )
            img_saved = save_validated_catalog_image(
                FileStorage(
                    io.BytesIO(_make_png_bytes()),
                    filename="banner.png",
                    content_type="image/png",
                ),
                bucket="portfolio",
            )

        # 1. Lead MP4 video without thumbnail
        p_mp4 = PortfolioProject(
            category_id=cat_video.id,
            slug="lead-mp4-no-thumb",
            portfolio_domain="bailgada_video",
            is_published=True,
            display_order=1,
            video_media_path=mp4_saved.video_media_path,
        )
        p_mp4.translations.extend(
            [
                PortfolioTranslation(language_code="en", title="Lead MP4 Video", description="MP4 clip."),
                PortfolioTranslation(language_code="mr", title="मुख्य MP4 व्हिडिओ", description="MP4 क्लिप."),
            ]
        )

        # 2. Related WebM video without thumbnail
        p_webm = PortfolioProject(
            category_id=cat_video.id,
            slug="related-webm-no-thumb",
            portfolio_domain="bailgada_video",
            is_published=True,
            display_order=2,
            video_media_path=webm_saved.video_media_path,
        )
        p_webm.translations.append(
            PortfolioTranslation(language_code="en", title="Related WebM Video", description="WebM clip.")
        )

        # 3. Related external YouTube embed without thumbnail
        p_embed = PortfolioProject(
            category_id=cat_video.id,
            slug="related-embed-no-thumb",
            portfolio_domain="bailgada_video",
            is_published=True,
            display_order=3,
            external_embed_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )
        p_embed.translations.append(
            PortfolioTranslation(language_code="en", title="Related Embed Video", description="YouTube clip.")
        )

        # 4. Related broken video whose file genuinely does not exist on disk
        p_missing_file = PortfolioProject(
            category_id=cat_video.id,
            slug="missing-video-file",
            portfolio_domain="bailgada_video",
            is_published=True,
            display_order=4,
            video_media_path=f"catalog/portfolio_videos/{'f' * 32}.mp4",
        )
        p_missing_file.translations.extend(
            [
                PortfolioTranslation(language_code="en", title="Missing File Video", description="Deleted file."),
                PortfolioTranslation(language_code="mr", title="गहाळ व्हिडिओ", description="फाइल नाही."),
            ]
        )

        # 5. Banner image project (with image) and banner image project (without image)
        p_banner = PortfolioProject(
            category_id=cat_banner.id,
            slug="valid-banner",
            portfolio_domain="banner",
            is_published=True,
            display_order=5,
        )
        p_banner.translations.append(
            PortfolioTranslation(language_code="en", title="Valid Banner", description="Banner.")
        )
        p_banner.media_items.append(
            PortfolioMedia(image_path=img_saved.image_path, alt_text_en="Banner", is_cover=True)
        )

        p_no_img = PortfolioProject(
            category_id=cat_banner.id,
            slug="banner-no-image",
            portfolio_domain="banner",
            is_published=True,
            display_order=6,
        )
        p_no_img.translations.append(
            PortfolioTranslation(language_code="en", title="Banner Without Image", description="No image.")
        )

        db.session.add_all([p_mp4, p_webm, p_embed, p_missing_file, p_banner, p_no_img])
        db.session.commit()

    client = app.test_client()

    # Check detail page "More Creative Work" section for lead-mp4-no-thumb
    detail_en = client.get("/en/portfolio/lead-mp4-no-thumb").get_data(as_text=True)
    more_section = detail_en.split("More Creative Work", 1)[1]
    assert "Preview Unavailable" not in more_section
    assert 'type="video/webm"' in more_section
    assert 'data-video-embed-url="https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ"' in more_section
    # Missing video file shows clean Video Unavailable fallback (NOT Preview Unavailable)
    assert "Video Unavailable" in more_section
    assert "This video could not be loaded." in more_section
    for related_slug in ("related-webm-no-thumb", "related-embed-no-thumb", "missing-video-file"):
        assert re.search(
            rf'<div class="service-item__footer">\s*<a href="/en/portfolio/{related_slug}"[^>]*class="btn btn--outline btn--sm">\s*View Details\s*</a>\s*</div>',
            more_section,
        )

    # Marathi localization for fallback and More Creative Work View Details buttons
    detail_mr = client.get("/mr/portfolio/lead-mp4-no-thumb").get_data(as_text=True)
    assert "व्हिडिओ उपलब्ध नाही" in detail_mr
    assert "हा व्हिडिओ लोड होऊ शकला नाही." in detail_mr
    more_section_mr = detail_mr.split("इतर कामे पहा", 1)[1]
    for related_slug in ("related-webm-no-thumb", "related-embed-no-thumb", "missing-video-file"):
        assert re.search(
            rf'<div class="service-item__footer">\s*<a href="/mr/portfolio/{related_slug}"[^>]*class="btn btn--outline btn--sm">\s*तपशील पहा\s*</a>\s*</div>',
            more_section_mr,
        )

    # Check /en/portfolio/ renders MP4, WebM, embed box, and missing-video fallback,
    # while keeping Preview Unavailable ONLY for image-only banner without image
    portfolio_html = client.get("/en/portfolio/").get_data(as_text=True)
    assert portfolio_html.count("Preview Unavailable") == 1
    assert 'type="video/mp4"' in portfolio_html
    assert 'type="video/webm"' in portfolio_html
    assert 'data-video-embed-url="https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ"' in portfolio_html
    assert "Video Unavailable" in portfolio_html

    # Check /en/videos/ serves MP4, WebM, embed, and missing-video fallback with unified frame
    videos_html = client.get("/en/videos/").get_data(as_text=True)
    assert "Preview Unavailable" not in videos_html
    assert 'type="video/mp4"' in videos_html
    assert 'type="video/webm"' in videos_html
    assert "Video Unavailable" in videos_html

    # Check HTTP serving & MIME types for MP4 and WebM
    mp4_url = re.search(r'src="(/media/catalog/portfolio_videos/[a-f0-9]+\.mp4)"', videos_html).group(1)
    webm_url = re.search(r'src="(/media/catalog/portfolio_videos/[a-f0-9]+\.webm)"', videos_html).group(1)
    mp4_resp = client.get(mp4_url, headers={"Range": "bytes=0-15"})
    assert mp4_resp.status_code == 206
    assert mp4_resp.mimetype == "video/mp4"
    mp4_resp.close()
    webm_resp = client.get(webm_url, headers={"Range": "bytes=0-15"})
    assert webm_resp.status_code == 206
    assert webm_resp.mimetype == "video/webm"
    webm_resp.close()

    with app.app_context():
        invalidate_public_cache()
        db.session.remove()
        db.engine.dispose()


@pytest.mark.parametrize(
    ("mode", "viewport", "extra_ctx"),
    [
        ("desktop", {"width": 1280, "height": 800}, {}),
        ("tablet", {"width": 768, "height": 1024}, {}),
        ("mobile", {"width": 390, "height": 844}, {"has_touch": True, "is_mobile": True}),
    ],
)
def test_unified_video_players_more_creative_work_and_runtime_error_fallback(
    tmp_path: Path,
    playable_webm_bytes: bytes,
    mode: str,
    viewport: dict[str, int],
    extra_ctx: dict,
):
    """Verify uniform player sizing, missing-thumbnail playback, single-video switching, and 404 runtime fallback."""
    db_file = tmp_path / f"unified_pw_{mode}.db"
    upload_dir = tmp_path / f"uploads_{mode}"
    app = create_app(
        "testing",
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
            "UPLOAD_FOLDER": str(upload_dir),
        },
    )

    with app.app_context():
        invalidate_public_cache()
        alembic_upgrade()
        seed_rbac()
        seed_portfolio_catalog()
        cat_video = db.session.query(PortfolioCategory).filter_by(slug="bailgada-videos").one()

        with app.test_request_context():
            video_paths = [
                save_validated_showcase_video(
                    FileStorage(
                        io.BytesIO(playable_webm_bytes),
                        filename=f"clip-{idx}.webm",
                        content_type="video/webm",
                    )
                ).video_media_path
                for idx in range(1, 5)
            ]

        for idx in range(1, 5):
            proj = PortfolioProject(
                category_id=cat_video.id,
                slug=f"unified-clip-{idx:02d}",
                portfolio_domain="bailgada_video",
                is_published=True,
                display_order=idx,
                video_media_path=video_paths[idx - 1],
            )
            title = (
                "Maharashtra Kesari Bailgada Special Highlight Video Clip 02"
                if idx == 2
                else f"Unified Clip {idx:02d}"
            )
            proj.translations.append(
                PortfolioTranslation(
                    language_code="en",
                    title=title,
                    description=f"Playable clip {idx:02d} without thumbnail.",
                )
            )
            db.session.add(proj)

        # Delete clip-4's file AFTER saving to simulate a runtime 404 / broken file
        # while clip-1..3 stay completely valid!
        missing_video_path = video_paths[3]
        missing_file = upload_dir / "catalog_display" / "portfolio_videos" / Path(missing_video_path).name

        db.session.commit()

    port = _find_free_port()
    server = make_server("127.0.0.1", port, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport=viewport, **extra_ctx)
            page = context.new_page()
            console_errors: list[str] = []
            page_errors: list[str] = []
            page.on(
                "console",
                lambda m: console_errors.append(m.text) if m.type == "error" else None,
            )
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.route("https://fonts.googleapis.com/**", lambda r: r.fulfill(status=200, content_type="text/css", body=""))
            page.route("https://fonts.gstatic.com/**", lambda r: r.fulfill(status=200, content_type="font/woff2", body=b""))

            # 1. Detail page + More Creative Work with 3 valid videos without thumbnails
            page.goto(f"{base_url}/en/portfolio/unified-clip-01", wait_until="networkidle")
            page.wait_for_function(
                "() => Array.from(document.querySelectorAll('video')).every((v) => v.readyState >= 2)"
            )
            metrics = page.evaluate(
                """() => {
                    const cards = Array.from(document.querySelectorAll('.portfolio-grid .video-card__frame'));
                    const cardDims = cards.map((el) => {
                        const r = el.getBoundingClientRect();
                        const cs = getComputedStyle(el);
                        return {
                            w: Math.round(r.width),
                            h: Math.round(r.height),
                            bg: cs.backgroundColor,
                        };
                    });
                    const videos = Array.from(document.querySelectorAll('video')).map((v) => ({
                        hidden: v.hidden,
                        ready: v.readyState,
                        vw: v.videoWidth,
                        vh: v.videoHeight,
                        err: v.error ? v.error.code : null,
                    }));
                    const detailLinks = Array.from(
                        document.querySelectorAll('.portfolio-grid .project-card .service-item__footer a.btn.btn--outline.btn--sm')
                    ).map((a) => {
                        const r = a.getBoundingClientRect();
                        const footerRect = a.closest('.service-item__footer').getBoundingClientRect();
                        const cardRect = a.closest('.project-card').getBoundingClientRect();
                        return {
                            text: a.textContent.trim(),
                            href: a.getAttribute('href'),
                            btnWidth: Math.round(r.width),
                            btnHeight: Math.round(r.height),
                            footerTop: Math.round(footerRect.top),
                            cardBottom: Math.round(cardRect.bottom),
                            footerBottomOffset: Math.round(cardRect.bottom - footerRect.bottom),
                        };
                    });
                    return {
                        placeholders: document.querySelectorAll('.project-card__placeholder').length,
                        visibleFallbacks: document.querySelectorAll('[data-video-fallback]:not([hidden])').length,
                        overflow: document.documentElement.scrollWidth > window.innerWidth,
                        cardDims,
                        videos,
                        detailLinks,
                    };
                }"""
            )
            assert metrics["placeholders"] == 0
            assert metrics["visibleFallbacks"] == 0
            assert metrics["overflow"] is False
            assert len(metrics["cardDims"]) == 3
            assert len(metrics["videos"]) == 4
            assert len(metrics["detailLinks"]) == 3
            assert [item["href"] for item in metrics["detailLinks"]] == [
                "/en/portfolio/unified-clip-02",
                "/en/portfolio/unified-clip-03",
                "/en/portfolio/unified-clip-04",
            ]
            for link in metrics["detailLinks"]:
                assert link["text"] == "View Details"
                assert link["btnWidth"] > 0 and link["btnHeight"] >= 38
            if mode in ("desktop", "tablet"):
                # On desktop (3-col row) and tablet (first 2 cards in row 1), View Details footers align cleanly at card bottom
                row_items = metrics["detailLinks"] if mode == "desktop" else metrics["detailLinks"][:2]
                assert max(x["footerTop"] for x in row_items) - min(x["footerTop"] for x in row_items) <= 1
                assert max(x["cardBottom"] for x in row_items) - min(x["cardBottom"] for x in row_items) <= 1
            for dim in metrics["cardDims"]:
                assert dim["w"] > 0 and dim["h"] > 0
                assert abs((dim["w"] / dim["h"]) - (4 / 3)) < 0.05
                assert dim["bg"] == "rgb(23, 23, 23)"
            # All 3 cards in More Creative Work share uniform width & height (within 1px CSS grid subpixel rounding)
            widths = [d["w"] for d in metrics["cardDims"]]
            heights = [d["h"] for d in metrics["cardDims"]]
            assert max(widths) - min(widths) <= 1
            assert max(heights) - min(heights) <= 1
            for vid in metrics["videos"]:
                assert vid["hidden"] is False
                assert vid["err"] is None
                assert vid["vw"] > 0 and vid["vh"] > 0

            # 2. Single-video playback across main detail video + More Creative Work cards
            page.evaluate("() => document.querySelectorAll('video')[0].play()")
            page.wait_for_function("() => !document.querySelectorAll('video')[0].paused")
            page.evaluate("() => document.querySelectorAll('video')[1].play()")
            page.wait_for_function(
                "() => document.querySelectorAll('video')[0].paused && !document.querySelectorAll('video')[1].paused"
            )
            page.evaluate("() => document.querySelectorAll('video')[2].play()")
            page.wait_for_function(
                "() => document.querySelectorAll('video')[1].paused && !document.querySelectorAll('video')[2].paused"
            )
            assert console_errors == []
            assert page_errors == []

            # 3. Runtime 404/corrupt video error fallback (intercept clip-04's video request as 404)
            missing_url_part = Path(missing_video_path).name
            page.route(
                f"**/{missing_url_part}",
                lambda route: route.fulfill(status=404, body="Not Found"),
            )
            page.goto(f"{base_url}/en/videos/", wait_until="networkidle")
            page.wait_for_function(
                f"""() => {{
                    const broken = Array.from(document.querySelectorAll('video')).find((v) =>
                        v.querySelector('source')?.getAttribute('src')?.includes('{missing_url_part}')
                    );
                    if (!broken) return false;
                    const fb = broken.closest('[data-video-player-box]')?.querySelector('[data-video-fallback]');
                    return broken.hidden === true && fb && fb.hidden === false;
                }}"""
            )
            fallback_check = page.evaluate(
                f"""() => {{
                    const boxes = Array.from(document.querySelectorAll('[data-video-player-box]'));
                    return boxes.map((box) => ({{
                        src: box.querySelector('source')?.getAttribute('src') || '',
                        videoHidden: box.querySelector('video')?.hidden,
                        fallbackHidden: box.querySelector('[data-video-fallback]')?.hidden,
                        fallbackTitle: box.querySelector('.video-player-fallback__title')?.textContent?.trim(),
                    }}));
                }}"""
            )
            assert len(fallback_check) == 4
            for entry in fallback_check:
                if missing_url_part in entry["src"]:
                    assert entry["videoHidden"] is True
                    assert entry["fallbackHidden"] is False
                    assert entry["fallbackTitle"] == "Video Unavailable"
                else:
                    # Valid videos are NEVER falsely marked unavailable!
                    assert entry["videoHidden"] is False
                    assert entry["fallbackHidden"] is True

            # Verify /en/portfolio/ matches /en/videos/ frame dimensions on this viewport
            page.goto(f"{base_url}/en/videos/", wait_until="networkidle")
            videos_box = page.locator(".video-card__frame").first.bounding_box()
            page.goto(f"{base_url}/en/portfolio/", wait_until="networkidle")
            portfolio_box = page.locator(".video-card__frame").first.bounding_box()
            assert videos_box is not None and portfolio_box is not None
            assert round(videos_box["width"]) == round(portfolio_box["width"])
            assert round(videos_box["height"]) == round(portfolio_box["height"])

            assert page_errors == []

            # 4. Verify clicking View Details on a More Creative Work card navigates to its detail page
            page.goto(f"{base_url}/en/portfolio/unified-clip-01", wait_until="networkidle")
            first_detail_btn = page.locator(
                ".portfolio-grid .project-card .service-item__footer a.btn"
            ).first
            first_detail_btn.scroll_into_view_if_needed()
            if mode == "mobile":
                first_detail_btn.tap()
            else:
                first_detail_btn.click()
            page.wait_for_url("**/portfolio/unified-clip-02")
            assert page.locator("h1").inner_text().strip() == "Maharashtra Kesari Bailgada Special Highlight Video Clip 02"

            context.close()
            browser.close()
    finally:
        # Clean up if missing_file still exists
        if missing_file.exists():
            pass
        server.shutdown()
        thread.join(timeout=5)
        with app.app_context():
            invalidate_public_cache()
            db.session.remove()
            db.engine.dispose()
