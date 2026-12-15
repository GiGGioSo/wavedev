import re
from importlib.resources import files

from . import WavedevError

_ORDER = ("overview", "cli", "config", "profiles", "tools", "triggers", "git")


def _pages():
    root = files("wavedev") / "data" / "docs"
    pages = {p.name[:-3]: p for p in root.iterdir() if p.name.endswith(".md") and p.is_file()}
    for slug in (*_ORDER, *sorted(pages.keys() - _ORDER)):
        content = pages[slug].read_text(encoding="utf-8")
        yield slug, content.partition("\n")[0].removeprefix("# "), content


def list_pages() -> list[dict]:
    return [dict(page=slug, title=title, summary=text.split("\n", 3)[2]) for slug, title, text in _pages()]


def read_page(name: str) -> dict:
    key = name.strip().casefold()
    available = []
    for slug, title, content in _pages():
        if key.removesuffix(".md") == slug.casefold() or key == title.casefold():
            return dict(page=slug, title=title, content=content)
        available.append(slug)
    raise WavedevError(f"unknown docs page: {name} (available: {', '.join(available)})")


def _sections(text):
    fence = heading = ""
    body = []
    start = 1
    for number, line in enumerate(text.splitlines(), 1):
        if fence:
            if line.strip().startswith(fence) and not line.strip().strip(fence[0]):
                fence = ""
        elif match := re.match(r"^ {0,3}(`{3,}|~{3,})", line):
            fence = match[1]
        elif match := re.match(r"^ {0,3}#{1,3}\s+(.+)", line):
            if heading:
                yield heading, start, body
            heading, start, body = match[1].strip(), number, []
            continue
        body.append(line)
    if heading:
        yield heading, start, body


def search(words: list[str], limit: int = 20) -> list[dict]:
    terms = " ".join(words).casefold().split()
    if not terms:
        raise WavedevError("search requires at least one word")
    if limit <= 0:
        return []
    results = []
    for slug, title, text in _pages():
        for heading, line, body in _sections(text):
            section = "\n".join((title, heading, *body)).casefold()
            if not all(term in section for term in terms):
                continue
            first = next((i for i, s in enumerate(body) if any(t in s.casefold() for t in terms)), 0)
            excerpt = "\n".join(body[first:first + 3]).strip() or heading
            results.append(dict(page=slug, title=title, heading=heading, line=line, excerpt=excerpt[:240]))
            if len(results) == limit:
                return results
    return results


def format_index(pages=None) -> str:
    if pages is None:
        pages = list_pages()
    return "\n".join(f"{p['page']} — {p['title']}: {p['summary']}" for p in pages)


def format_search(results) -> str:
    return "\n\n".join(f"{r['page']}:{r['line']} — {r['heading']}\n{r['excerpt']}" for r in results) or "No matches."
