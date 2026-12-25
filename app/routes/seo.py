"""Public SEO technical routes: dynamic XML sitemap and robots.txt."""

from __future__ import annotations

from flask import Blueprint, Response

from app.services.seo_service import generate_robots_txt, generate_sitemap_xml

seo_bp = Blueprint("seo", __name__)


@seo_bp.get("/sitemap.xml")
def sitemap_xml() -> Response:
    """Serve dynamic bilingual XML sitemap of indexable published pages cleanly."""
    xml_data = generate_sitemap_xml()
    resp = Response(xml_data, status=200, mimetype="application/xml")
    resp.headers["Content-Type"] = "application/xml; charset=utf-8"
    resp.headers["Cache-Control"] = "public, max-age=600"
    return resp


@seo_bp.get("/robots.txt")
def robots_txt() -> Response:
    """Serve standards-compliant crawler directives pointing at sitemap.xml."""
    txt_data = generate_robots_txt()
    resp = Response(txt_data, status=200, mimetype="text/plain")
    resp.headers["Content-Type"] = "text/plain; charset=utf-8"
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp


@seo_bp.get("/google49d795adbb62f537.html")
def google_site_verification() -> Response:
    """Serve Google Search Console HTML file verification."""
    body = "google-site-verification: google49d795adbb62f537.html"
    resp = Response(body, status=200, mimetype="text/html")
    resp.headers["Content-Type"] = "text/html; charset=utf-8"
    return resp
