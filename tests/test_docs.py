"""Verify that a checkout contains both front pages and their linked material."""

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def test_links_and_showcase():
    for page in [
        ROOT / "README.md",
        ROOT / "README.en.md",
        *(ROOT / "docs").glob("*.md"),
    ]:
        body = page.read_text("utf-8")
        links = re.findall(r'\]\(([^()\s]+)\)|(?:href|src)="([^"]+)"', body)
        for link, html in links:
            href = link or html
            if "://" not in href and not href.startswith("#"):
                assert (page.parent / href.split("#")[0]).is_file(), (page, href)
        if page.parent == ROOT:
            assert "BV15bmUzeEms" in body and "Kawaikunai_iori.pdf" in body
            assert all(f"showcase/score-{n}.png" in body for n in [1, 2])
    root = ROOT / "iori/static/showcase"
    assert (root / "performance.webp").read_bytes()[8:12] == b"WEBP"
    for n in [1, 2]:
        assert (root / f"score-{n}.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
