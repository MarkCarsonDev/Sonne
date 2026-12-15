"""B57: a UTF-8 byte order mark at the start of a file is not content.

Windows editors (Notepad) and Excel's "CSV UTF-8" export write one. It used
to hide a file's front matter: a ``draft: true`` post was published, and a
page lost its title and showed its front matter as text.
"""

BOM = "﻿"


def _write_with_bom(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((BOM + text).encode("utf-8"))


def test_front_matter_after_a_bom_is_read(site_factory):
    from sonne.core.config import Config
    from sonne.core.site_generator import SiteGenerator

    site = site_factory("minimal")
    processor = SiteGenerator(Config(base_dir=str(site)), base_dir=str(site)).template_processor
    front_matter, body = processor.extract_front_matter(BOM + "---\ntitle: T\n---\nBody\n")
    assert front_matter == {"title": "T"}
    assert body.strip() == "Body"


def test_draft_post_with_a_bom_stays_unpublished(site_factory, builder):
    site = site_factory("blog")
    _write_with_bom(
        site / "content" / "blog" / "secret.md",
        "---\ntitle: Secret Draft\ndate: 2025-01-01\ndraft: true\n---\nNot yet.\n",
    )
    _, out = builder(site)
    published = [p for p in out.rglob("*.html") if "Secret Draft" in p.read_text("utf-8")]
    assert published == []


def test_page_with_a_bom_keeps_its_title(site_factory, builder):
    site = site_factory("minimal")
    _write_with_bom(site / "content" / "about-bom.md", "---\ntitle: Bom Page\n---\nHello\n")
    _, out = builder(site)
    html = next(out.rglob("about-bom*/index.html"), None) or next(out.rglob("about-bom*.html"))
    text = html.read_text("utf-8")
    assert "<title>Bom Page" in text
    assert "title: Bom Page" not in text


def test_csv_data_file_with_a_bom_has_clean_column_names(site_factory, builder):
    site = site_factory("minimal")
    _write_with_bom(site / "data" / "people.csv", "name,role\nAda,engineer\n")
    generator, _ = builder(site)
    people = generator.variable_manager.variables["global"]["data"]["people"]
    assert people == [{"name": "Ada", "role": "engineer"}]
