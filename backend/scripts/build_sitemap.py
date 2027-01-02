"""sitemap.xml + robots.txt 생성기.

실행: uv run --project backend backend/scripts/build_sitemap.py
결과: frontend/sitemap.xml, frontend/robots.txt

vercel.json rewrites 로 /r/:region, /r/:region/search, /r/:region/s/:name 경로가
index.html 을 서빙하므로 크롤러가 실제 경로를 색인 가능.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FRONT = ROOT / "frontend"
INDEX = FRONT / "data" / "index.json"
SITE = "https://kitchen-door.vercel.app"

doc = json.loads(INDEX.read_text(encoding="utf-8"))
now = datetime.now(timezone.utc).strftime("%Y-%m-%d")

urls: list[tuple[str, str, str]] = [
    (SITE + "/", "1.0", "daily"),  # 홈
]

for r in doc.get("regions", []):
    slug = r.get("slug")
    if not slug:
        continue
    if r.get("report_file"):
        urls.append((f"{SITE}/r/{slug}", "0.8", "weekly"))
    if r.get("search_file"):
        urls.append((f"{SITE}/r/{slug}/search", "0.6", "weekly"))

sitemap_xml = ['<?xml version="1.0" encoding="UTF-8"?>',
               '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
for loc, prio, freq in urls:
    sitemap_xml += [
        "  <url>",
        f"    <loc>{loc}</loc>",
        f"    <lastmod>{now}</lastmod>",
        f"    <changefreq>{freq}</changefreq>",
        f"    <priority>{prio}</priority>",
        "  </url>",
    ]
sitemap_xml.append("</urlset>")
(FRONT / "sitemap.xml").write_text("\n".join(sitemap_xml), encoding="utf-8")

robots = f"""User-agent: *
Allow: /

Sitemap: {SITE}/sitemap.xml
"""
(FRONT / "robots.txt").write_text(robots, encoding="utf-8")

print(f"sitemap.xml: {len(urls)} URLs ({FRONT / 'sitemap.xml'})")
print(f"robots.txt: {FRONT / 'robots.txt'}")
