"""Offline regression tests for the four failed sources in 04020bd."""
import contextlib
import importlib.util
import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, 'scripts')
spec = importlib.util.spec_from_file_location('news', 'scripts/fetch-news.py')
news = importlib.util.module_from_spec(spec)
spec.loader.exec_module(news)
SOURCES = {s['id']: s for s in news.FEEDS}
NOW = '2026-12-28T12:00:00Z'


def rss(title, link='https://news.google.com/rss/articles/123', origin='https://ondo.finance',
        date='2026-12-26T14:00:00Z'):
    return (f'<rss><channel><item><title>{title}</title><link>{link}</link>'
            f'<source url="{origin}">Publisher</source><pubDate>{date}</pubDate>'
            '<description>Untrusted excerpt</description></item></channel></rss>').encode()


def card(title, path='/blog/update'):
    return f'<a href="{path}"><div><h3>{title}</h3></div></a>'.encode()


class Response(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self.url = url

    def geturl(self):
        return self.url


class PublisherTests(unittest.TestCase):
    def fetch(self, sid, xml, page=None):
        source = SOURCES[sid]
        urls = {source['url']: xml}
        if page is not None:
            urls[source['blogUrl']] = page

        def open_url(req, timeout):
            self.assertEqual(timeout, 12)
            return Response(urls[req.full_url], req.full_url)

        with patch('urllib.request.urlopen', side_effect=open_url):
            return news.fetch_rows(source, source, NOW)

    def test_blog_uses_original_url_and_ignores_google_excerpt_and_redirect(self):
        for sid, host, coin in [('ondo', 'ondo.finance', 'ONDO'), ('chainlink', 'chain.link', 'LINK')]:
            with self.subTest(sid=sid):
                title = sid.title() + ' &amp; partners'
                xml = rss(title + ' - Publisher', origin='https://' + host)
                page = card('<b>' + sid + '</b>   &amp; partners')
                row, = self.fetch(sid, xml, page + page)
                self.assertEqual(row['originalUrl'], f'https://{host}/blog/update')
                self.assertEqual(row['originalTitle'], sid.title() + ' & partners')
                self.assertEqual(row['sourceText'], '')
                self.assertEqual(row['coins'], [coin])
                self.assertEqual(row['sourceId'], sid)
                self.assertEqual(row['status'], 'unconfirmed')
                self.assertFalse(row['evidence'][0]['verified'])

    def test_mismatched_or_ambiguous_publisher_fails_closed(self):
        title = 'Ondo news'
        for page in [b'<html/>', card('Ondo other'), card(title, '//external.test/blog/x'),
                     card(title, '/blog/../out'), card(title) + card(title, '/blog/other')]:
            with self.subTest(page=page), self.assertRaises(news.FeedError):
                self.fetch('ondo', rss(title), page)
        with self.assertRaises(news.FeedError):
            self.fetch('ondo', rss(title, origin='https://ondo.finance.invalid'), card(title))

    def test_date_and_crypto_filters_still_apply(self):
        for date in ['invalid', '2026-12-20T12:00:00Z', '2026-12-29T12:00:00Z']:
            self.assertEqual(self.fetch('ondo', rss('Ondo', date=date), card('Ondo')), [])
        self.assertEqual(self.fetch('ondo', rss('Weather'), card('Weather')), [])

    def test_solana_requires_own_news_links(self):
        link = 'https://solana.com/news/weekly-7'
        row, = self.fetch('solana', rss('Solana news', link))
        self.assertEqual(row['originalUrl'], link)
        self.assertEqual(row['coins'], ['SOL'])
        for bad in ['https://solana.com.bad.test/news/a', 'https://solana.com/news/../b',
                    'https://solana.com/other/b', 'http://solana.com/news/a']:
            with self.subTest(link=bad), self.assertRaises(news.FeedError):
                self.fetch('solana', rss('Solana news', bad))

    def test_watcher_is_covered_once_and_as_indirect_evidence(self):
        self.assertTrue(SOURCES['watcher']['disabledReason'])
        watch = SOURCES['watcher-watch']
        self.assertEqual(sum(s['url'] == watch['url'] for s in news.FEEDS), 1)
        row, = self.fetch('watcher-watch', rss('Bitcoin update'))
        self.assertFalse(row['evidence'][0]['direct'])
        self.assertEqual(row['sourceText'], '')

    def test_unexpected_html_oversize_or_external_redirect(self):
        for data in [b'<!doctype html><html></html>', b'x' * 3_000_001]:
            with self.assertRaises(news.FeedError):
                self.fetch('solana', data)
        with patch('urllib.request.urlopen', return_value=Response(b'<rss/>', 'https://other.test/')):
            with self.assertRaises(news.FeedError):
                news.download(SOURCES['solana']['url'], strict=True)

    def test_http_failure_preserves_history_and_never_logs_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            target = root / 'public/data/news.json'
            archive = root / 'public/data/archive.json'
            first = json.loads(news.ARCHIVE.read_text())['items'][0]
            news.atomic_json(target, {'items': [first], 'sources': [
                {'id': sid, 'lastSuccessAt': NOW} for sid in ('solana', 'watcher')]})
            output = io.StringIO()
            error = HTTPError('https://private.test/token', 429, 'token', {}, None)
            with patch.multiple(news, ROOT=root, TARGET=target, ARCHIVE=archive,
                                FEEDS=[SOURCES['solana'], SOURCES['watcher']], x_sources=lambda _: []), \
                 patch('urllib.request.urlopen', side_effect=error) as get, \
                 contextlib.redirect_stdout(output):
                news.main()
            get.assert_called_once()
            result = json.loads(target.read_text())
            failed, disabled = result['sources']
            self.assertEqual(failed['connection'], 'error')
            self.assertIn('HTTP 429', failed['error'])
            self.assertNotIn('private.test', output.getvalue() + target.read_text())
            self.assertEqual(failed['lastSuccessAt'], NOW)
            self.assertEqual(disabled['lastSuccessAt'], NOW)
            self.assertFalse(disabled['enabled'])
            self.assertEqual(result['health']['sourcesTotal'], 1)
            self.assertEqual(result['health']['sourcesConnected'], 0)
            self.assertEqual(result['items'][0]['originalUrl'], first['originalUrl'])

    def test_blog_fallback_on_rate_limit_uses_original_published_date(self):
        for sid, attrs, metadata, expected in [
            ('ondo', '', '<script type="application/ld+json">{"datePublished":"2026-12-23T18:47:00Z"}</script>',
             '2026-12-23T18:47:00Z'),
            ('chainlink', 'class="chainlink-system--media-card chainlink-system--cc-horizontal"',
             "<script>var publishDate = 'Dec 22, 2026';</script>", '2026-12-22T00:00:00Z'),
        ]:
            with self.subTest(sid=sid):
                spec = SOURCES[sid]
                blog = spec['blogUrl']
                article = blog + '/update'
                page = f'<a {attrs} href="/blog/update"><h3>{sid} launches</h3></a>'.encode()
                if sid == 'chainlink':
                    pinned = b'<a class="chainlink-system--editorial_card chainlink-system--cc-horizontal" href="/blog/pinned"><h3>Chainlink pinned</h3></a>'
                    page = pinned + page
                body = f'<link rel="canonical" href="{article}">{metadata}'.encode()
                source = spec.copy()
                with patch('urllib.request.urlopen', side_effect=[
                    Response(page, blog), HTTPError(spec['url'], 429, 'rate limit', {}, None),
                    Response(body, article),
                ]) as get:
                    row, = news.fetch_rows(spec, source, NOW)
                self.assertEqual([c.args[0].full_url for c in get.call_args_list], [blog, spec['url'], article])
                self.assertEqual(row['publishedAt'], expected)
                self.assertEqual(row['originalUrl'], article)
                self.assertIn('HTTP 429', source['coverage'])

    def test_fallback_rejects_missing_dates_and_wrong_canonical(self):
        spec = SOURCES['ondo']
        blog = spec['blogUrl']
        for body in [f'<link rel="canonical" href="{blog}/update">',
                     '<link rel="canonical" href="https://other.test/blog/update">'
                     '<script type="application/ld+json">{"datePublished":"2026-12-26T14:00:00Z"}</script>']:
            with patch('urllib.request.urlopen', side_effect=[
                Response(card('Ondo news'), blog), TimeoutError(),
                Response(body.encode(), blog + '/update'),
            ]), self.assertRaises(news.FeedError):
                news.fetch_rows(spec, spec.copy(), NOW)

    def test_multiple_google_results_refer_to_one_original(self):
        xml = rss('Ondo update')
        second = rss('Ondo update', 'https://news.google.com/rss/articles/other')
        xml = xml.split(b'</channel>')[0] + second.split(b'<channel>')[1]
        rows = self.fetch('ondo', xml, card('Ondo update'))
        self.assertEqual(len(news.deduplicate(rows)), 1)
