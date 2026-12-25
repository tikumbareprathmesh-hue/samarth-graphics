"""Automatic representative frame extraction and cover thumbnail creation for videos."""

from __future__ import annotations

import base64
import io
import mimetypes
import os
import shutil
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Sequence

from flask import current_app
from werkzeug.datastructures import FileStorage

from app.services.media_service import SavedCatalogImage, save_validated_catalog_image

try:
    from PIL import Image  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]

_MIN_BRIGHTNESS_LUMA = 28.0
_MAX_FRAME_EDGE_PX = 1280
_JPEG_QUALITY = 86


def _extract_with_ffmpeg(video_path: Path) -> bytes | None:
    """Extract a bright representative JPEG frame using ffmpeg when installed."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return None

    with tempfile.TemporaryDirectory(prefix="sg_vthumb_") as tmp_dir:
        best_bytes: bytes | None = None
        best_luma = -1.0
        for idx, seek_sec in enumerate(("1.5", "3.0", "0.2", "0.0")):
            out_path = Path(tmp_dir) / f"frame_{idx}.jpg"
            cmd = [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                seek_sec,
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-vf",
                f"scale='min({_MAX_FRAME_EDGE_PX},iw)':-2",
                "-q:v",
                "3",
                str(out_path),
            ]
            try:
                completed = subprocess.run(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=20,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                return None

            if completed.returncode != 0 or not out_path.is_file():
                continue

            raw = out_path.read_bytes()
            if not raw:
                continue

            luma = _measure_jpeg_luma(raw)
            if luma > best_luma:
                best_luma = luma
                best_bytes = raw
            if luma >= _MIN_BRIGHTNESS_LUMA:
                break

        return best_bytes


def _measure_jpeg_luma(jpeg_bytes: bytes) -> float:
    """Compute average perceived luminance (0..255) for a JPEG frame."""
    if Image is None:
        return _MIN_BRIGHTNESS_LUMA
    try:
        with Image.open(io.BytesIO(jpeg_bytes)) as img:
            gray = img.convert("L").resize((32, 32))
            pixels = list(gray.getdata())
            return sum(pixels) / len(pixels) if pixels else 0.0
    except Exception:
        return 0.0


def _start_local_video_server(video_files: dict[str, Path]) -> tuple[ThreadingHTTPServer, int]:
    """Start an ephemeral loopback HTTP server with Range support for video decoding."""

    class _RangeVideoHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            pass

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/__extractor__":
                body = b"<!doctype html><html><body><video muted playsinline></video></body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            key = self.path.lstrip("/").split("?", 1)[0]
            target = video_files.get(key)
            if target is None or not target.is_file():
                self.send_error(404)
                return

            file_size = target.stat().st_size
            mime = mimetypes.guess_type(target.name)[0] or "video/mp4"
            range_header = self.headers.get("Range")
            start = 0
            end = max(0, file_size - 1)
            status = 200

            if range_header and range_header.startswith("bytes="):
                spec = range_header[len("bytes=") :].split(",", 1)[0].strip()
                if "-" in spec:
                    s_part, e_part = spec.split("-", 1)
                    try:
                        if s_part:
                            start = int(s_part)
                        if e_part:
                            end = min(int(e_part), max(0, file_size - 1))
                        if 0 <= start <= end < file_size:
                            status = 206
                    except ValueError:
                        start = 0
                        end = max(0, file_size - 1)

            length = (end - start + 1) if file_size > 0 else 0
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
            self.end_headers()

            if length <= 0:
                return

            try:
                with target.open("rb") as fh:
                    fh.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = fh.read(min(65536, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), _RangeVideoHandler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def _extract_batch_with_playwright(video_paths: Sequence[Path]) -> dict[Path, bytes]:
    """Extract representative JPEG frames for one or more videos using headless Chromium."""
    try:
        from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]
    except ImportError:
        return {}

    valid_files = [p for p in video_paths if p.is_file()]
    if not valid_files:
        return {}

    file_map = {f"v_{idx}{p.suffix.lower()}": p for idx, p in enumerate(valid_files)}
    results: dict[Path, bytes] = {}
    server, port = _start_local_video_server(file_map)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.goto(f"http://127.0.0.1:{port}/__extractor__", wait_until="domcontentloaded")
                for key, vpath in file_map.items():
                    video_url = f"http://127.0.0.1:{port}/{key}"
                    try:
                        data_url = page.evaluate(
                            """async ({ url, maxEdge, minLuma, quality }) => {
                                const v = document.querySelector('video');
                                v.src = url;
                                v.load();
                                await new Promise((resolve, reject) => {
                                    const timer = setTimeout(() => reject(new Error('timeout')), 15000);
                                    v.onloadeddata = () => { clearTimeout(timer); resolve(); };
                                    v.onerror = () => { clearTimeout(timer); reject(new Error('decode_error')); };
                                });
                                const vw = v.videoWidth || 0;
                                const vh = v.videoHeight || 0;
                                if (!vw || !vh) return null;
                                const scale = Math.min(1, maxEdge / Math.max(vw, vh));
                                const canvas = document.createElement('canvas');
                                canvas.width = Math.max(1, Math.round(vw * scale));
                                canvas.height = Math.max(1, Math.round(vh * scale));
                                const ctx = canvas.getContext('2d', { willReadFrequently: true });
                                const duration = Number.isFinite(v.duration) && v.duration > 0 ? v.duration : 0;
                                const candidates = duration > 0
                                    ? [Math.min(1.5, duration * 0.2), Math.min(3.0, duration * 0.45), 0.1, 0.0]
                                    : [0.0];
                                let bestUrl = null;
                                let bestLuma = -1;
                                for (const ts of candidates) {
                                    if (ts > 0 && duration > 0) {
                                        await new Promise((resolve) => {
                                            let done = false;
                                            const finish = () => { if (!done) { done = true; resolve(); } };
                                            v.onseeked = finish;
                                            setTimeout(finish, 2000);
                                            v.currentTime = Math.min(ts, Math.max(0, duration - 0.1));
                                        });
                                    }
                                    ctx.drawImage(v, 0, 0, canvas.width, canvas.height);
                                    const data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
                                    let sum = 0;
                                    let count = 0;
                                    const step = Math.max(4, Math.floor(data.length / (4 * 256)) * 4);
                                    for (let i = 0; i < data.length; i += step) {
                                        sum += 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2];
                                        count += 1;
                                    }
                                    const luma = count > 0 ? sum / count : 0;
                                    if (luma > bestLuma) {
                                        bestLuma = luma;
                                        bestUrl = canvas.toDataURL('image/jpeg', quality);
                                    }
                                    if (luma >= minLuma) break;
                                }
                                v.removeAttribute('src');
                                v.load();
                                return bestUrl;
                            }""",
                            {
                                "url": video_url,
                                "maxEdge": _MAX_FRAME_EDGE_PX,
                                "minLuma": _MIN_BRIGHTNESS_LUMA,
                                "quality": _JPEG_QUALITY / 100.0,
                            },
                        )
                        if data_url and "," in data_url:
                            raw = base64.b64decode(data_url.split(",", 1)[1])
                            if raw.startswith(b"\xff\xd8\xff"):
                                results[vpath] = raw
                    except Exception as exc:
                        current_app.logger.warning(
                            "Playwright frame extraction failed for %s: %s",
                            vpath.name,
                            exc,
                        )
            finally:
                browser.close()
    except Exception as exc:
        current_app.logger.warning("Playwright thumbnail extractor unavailable: %s", exc)
    finally:
        server.shutdown()
        server.server_close()

    return results


def extract_video_frame_bytes(video_path: Path) -> bytes | None:
    """Extract a single representative JPEG frame bytes using ffmpeg or Playwright fallback."""
    if not video_path.is_file():
        return None
    raw = _extract_with_ffmpeg(video_path)
    if raw:
        return raw
    batch = _extract_batch_with_playwright([video_path])
    return batch.get(video_path)


def extract_video_frames_batch(video_paths: Sequence[Path]) -> dict[Path, bytes]:
    """Extract representative JPEG frames for multiple videos efficiently."""
    results: dict[Path, bytes] = {}
    remaining: list[Path] = []
    for path in video_paths:
        if not path.is_file():
            continue
        raw = _extract_with_ffmpeg(path)
        if raw:
            results[path] = raw
        else:
            remaining.append(path)

    if remaining:
        results.update(_extract_batch_with_playwright(remaining))
    return results


def save_video_thumbnail_from_bytes(
    jpeg_bytes: bytes, *, source_name: str = "video-preview.jpg"
) -> SavedCatalogImage | None:
    """Persist extracted JPEG frame bytes into standard `catalog/portfolio/` storage."""
    if not jpeg_bytes:
        return None
    safe_stem = os.path.splitext(os.path.basename(source_name))[0] or "video-preview"
    file_obj = FileStorage(
        stream=io.BytesIO(jpeg_bytes),
        filename=f"{safe_stem}.jpg",
        content_type="image/jpeg",
    )
    try:
        return save_validated_catalog_image(file_obj, bucket="portfolio")
    except Exception as exc:
        current_app.logger.warning("Failed to save extracted video thumbnail: %s", exc)
        return None


def extract_and_save_video_thumbnail(video_path: Path) -> SavedCatalogImage | None:
    """Extract a representative frame from `video_path` and store it as a portfolio image."""
    raw = extract_video_frame_bytes(video_path)
    if not raw:
        return None
    return save_video_thumbnail_from_bytes(raw, source_name=f"{video_path.stem}_preview.jpg")
