import pytest

from wavedev.core import WavedevError, docs


def test_index_and_lookup():
    pages = docs.list_pages()
    slugs = [p["page"] for p in pages]
    assert slugs[:7] == ["overview", "cli", "config", "profiles", "tools", "triggers", "git"]
    assert slugs[7:] == sorted(slugs[7:])
    index = docs.format_index()
    for page in pages:
        slug, title, summary = page["page"], page["title"], page["summary"]
        assert title and summary and all(value in index for value in (slug, title, summary))
        result = docs.read_page(slug)
        assert result["page"] == slug and result["title"] == title
        assert result["content"].startswith(f"# {title}\n\n{summary}\n")
        assert docs.read_page(slug.upper()) == docs.read_page(title.swapcase()) == result
    assert docs.format_index(pages[:1]) == index.splitlines()[0]
    with pytest.raises(WavedevError, match="available: overview, cli, config"):
        docs.read_page("../defaults.toml")


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_sections_ignore_fenced_headings(fence):
    body = [f"{fence}sh", "## Example", fence, "after"]
    text = "\n".join(["# Page", "## First", *body, "### Second", "end"])
    assert list(docs._sections(text)) == [("Page", 1, []), ("First", 2, body), ("Second", 7, ["end"])]


def test_search_matches_all_terms_in_one_section(monkeypatch):
    text = "# Sample page\n## First\nalpha\n```\n# beta\n```\n## Second\ngamma\n"
    monkeypatch.setattr(docs, "_pages", lambda: [("sample", "Sample page", text)])
    results = docs.search(["  SAMPLE\tpage ", "first", "ALPHA", "beta"])
    hit, = results
    assert (hit["page"], hit["heading"], hit["line"]) == ("sample", "First", 2)
    assert hit["excerpt"] == "alpha\n```\n# beta"
    assert docs.search(["alpha", "gamma"]) == []
    rendered = docs.format_search(results)
    assert "sample:2" in rendered and hit["heading"] in rendered and hit["excerpt"] in rendered
    assert docs.format_search([]) == "No matches."


def test_search_limits_and_empty_query(monkeypatch):
    text = "# Manual\n" + "".join(f"## Guide {i}\n{'x' * 300}\n" for i in range(25))
    monkeypatch.setattr(docs, "_pages", lambda: [("manual", "Manual", text)])
    results = docs.search(["guide"])
    assert len(results) == 20
    assert docs.search(["GUIDE"], limit=2) == results[:2]
    assert docs.search(["guide"], limit=0) == []
    for hit in results:
        assert 0 < len(hit["excerpt"]) <= 240
        assert 1 <= len(hit["excerpt"].splitlines()) <= 3
    with pytest.raises(WavedevError, match="search requires at least one word"):
        docs.search([" ", "\t\n"])
