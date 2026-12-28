"""Resolve indexed headlines against the publisher, never a Google redirect."""
import datetime as dt
import json
import re
import urllib.request
from html.parser import HTMLParser
from urllib.parse import urlsplit


class FeedError(ValueError):
    # Only fixed messages may be exposed in source diagnostics.
    pass


def download(url, *, blog=False, strict=False):
    accept = 'text/html' if blog else 'application/rss+xml, application/atom+xml, application/xml'
    req = urllib.request.Request(url, headers={
        'User-Agent': 'Kryptopuls/2.0 (+https://kryptopuls.se)', 'Accept': accept,
    })
    with urllib.request.urlopen(req, timeout=12) as response:
        if strict and urlsplit(response.geturl())[:2] != urlsplit(url)[:2]:
            raise FeedError('Oväntad omdirigering')
        payload = response.read(3_000_001)
    if len(payload) > 3_000_000:
        raise FeedError('För stort svar')
    if not blog and payload.lstrip()[:15].lower().startswith((b'<!doctype html', b'<html')):
        raise FeedError('HTML i stället för RSS/Atom')
    return payload


def headline(text):
    return ' '.join(text.split()).casefold()


class BlogLinks(HTMLParser):
    """Both blogs use <a href="/blog/slug"><...><h3>Title</h3>...</a>."""
    def __init__(self):
        super().__init__()
        self.links = {}
        self.recent = {}
        self.path = None
        self.parts = None

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            path = dict(attrs).get('href') or ''
            classes = (dict(attrs).get('class') or '').split()
            self.latest_card = {'chainlink-system--media-card', 'chainlink-system--cc-horizontal'}.issubset(classes)
            self.path = path if re.fullmatch(r'/blog/[a-zA-Z0-9_-]+/?', path) else None
            self.parts = None
        elif self.path and tag in ('h2', 'h3', 'h4'):
            self.parts = []

    def handle_data(self, data):
        if self.parts is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == 'a':
            self.path = self.parts = None
        elif tag in ('h2', 'h3', 'h4') and self.parts is not None:
            title = headline(''.join(self.parts))
            if title:
                self.links.setdefault(title, set()).add(self.path)
                # Pinned links can reappear in the chronological list.
                if self.latest_card or self.path not in self.recent:
                    self.recent.pop(self.path, None)
                    self.recent[self.path] = (self.latest_card, ' '.join(''.join(self.parts).split()))
            self.parts = None


def blog_index(blog_url):
    payload = download(blog_url, blog=True, strict=True)
    page = BlogLinks()
    page.feed(payload.decode('utf-8'))
    page.close()
    if not page.links:
        raise FeedError('Inga bloggrubriker hittades')
    return page


def blog_entries(entries, blog_url, page):
    """Google provides discovery and dates only. Require a unique first-party link."""
    origin = blog_url.removesuffix('/blog')
    matched = []
    for item in entries:
        source = item.find('source')
        if source is None or source.get('url', '').rstrip('/') != origin:
            continue
        title = (item.findtext('title') or '').strip().removesuffix(' - ' + (source.text or ''))
        paths = page.links.get(headline(title), set())
        if len(paths) == 1:
            fields = {'title': title, 'link': origin + next(iter(paths)),
                      'pubDate': item.findtext('pubDate')}
            matched.append((item, fields))
    if entries and not matched:
        raise FeedError('Inga rubriker matchade bloggen')
    return matched


class ArticleMetadata(HTMLParser):
    """Read only the canonical URL and publication date. Never execute page scripts."""
    def __init__(self):
        super().__init__()
        self.canonical = self.published = self.script = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'link' and attrs.get('rel') == 'canonical':
            self.canonical = attrs.get('href')
        if tag == 'script':
            self.script = attrs.get('type', '')

    def handle_endtag(self, tag):
        if tag == 'script':
            self.script = None

    def handle_data(self, data):
        if self.script is None or self.published:
            return
        if self.script == 'application/ld+json':
            try:
                obj = json.loads(data)
            except ValueError:
                return
            if isinstance(obj, dict) and isinstance(obj.get('datePublished'), str):
                self.published = obj['datePublished']
        else:
            # Chainlink exposes calendar dates only. Use midnight UTC for filtering.
            match = re.search(r"""\bvar\s+publishDate\s*=\s*['"]([A-Z][a-z]{2} \d{1,2}, \d{4})['"]""", data)
            if match:
                self.published = dt.datetime.strptime(match[1], '%b %d, %Y').date().isoformat() + 'T00:00:00Z'


def recent_entries(blog_url, page, now):
    """When the RSS index fails, inspect at most three recent first-party cards."""
    origin = blog_url.removesuffix('/blog')
    cutoff = dt.datetime.fromisoformat(now) - dt.timedelta(days=7)
    records = []
    for path, (latest_card, title) in page.recent.items():
        # Chainlink's other cards are pinned or featured, not chronological.
        if origin == 'https://chain.link' and not latest_card:
            continue
        if len(page.links[headline(title)]) != 1:
            continue
        url = origin + path
        article = ArticleMetadata()
        article.feed(download(url, blog=True, strict=True).decode('utf-8'))
        article.close()
        if article.canonical != url or not article.published:
            raise FeedError('Artikeln saknar verifierbar länk eller publiceringsdatum')
        stamp = dt.datetime.fromisoformat(article.published)
        if stamp.tzinfo is None:
            raise FeedError('Publiceringsdatum saknar tidszon')
        records.append((None, {'title': title, 'link': url, 'pubDate': article.published}))
        if len(records) == 3 or stamp < cutoff:
            break
    if not records:
        raise FeedError('Inga aktuella blogglänkar hittades')
    return records
