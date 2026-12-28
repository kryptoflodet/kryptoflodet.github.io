# Källkontroll den 28 december 2026

[Arkivkörningen 04020bd](https://github.com/kryptoflodet/kryptoflodet.github.io/commit/04020bd63df51ae6ec388830962aa003ef59e42f) rapporterade 25 av 29 aktiva källor anslutna. Tabellen skiljer undantagen i arkivet från svaren vid senare GET-anrop med Kryptopuls egna HTTP-rubriker. De gamla adresserna finns i [den ursprungliga källistan](https://github.com/kryptoflodet/kryptoflodet.github.io/blob/04020bd63df51ae6ec388830962aa003ef59e42f/scripts/sources.json).

| Källa | Arkiv | Nytt prov av den gamla adressen | Ändring |
| --- | --- | --- | --- |
| Watcher.Guru | ValueError | 200, HTML på watcherguru.com | Direktflödet ligger kvar som inaktivt med senaste lyckade hämtning. Befintliga watcher-watch bevakar omnämnanden via Google Nyheter. |
| Solana | HTTPError | 429, begäran om webbläsarkontroll | [Solana News RSS](https://solana-com-media.vercel.app/news/rss.xml) gav 20 poster. Bara länkar under https://solana.com/news/ tillåts. |
| Ondo Finance | HTTPError | 404 efter omdirigering till ondo.finance/blog/rss | Google Nyheters RSS gav fem träffar på 30 dagar. Rubriker matchas mot [Ondos blogg](https://ondo.finance/blog). |
| Chainlink | ValueError | 200, HTML på chain.link/blog | Google Nyheters RSS gav tre träffar på 30 dagar. Rubriker matchas mot [Chainlinks blogg](https://chain.link/blog). |

Urvalet behåller sjudagarsgränsen. Ett liveprov gav en kandidat per projekt och fyra indirekta Watcher-träffar. Samtliga sju hade för kort underlag för automatisk redigering. De 28 granskade artiklarna låg kvar. Siffrorna gäller ett stickprov. Inga betalda API:er eller nya nycklar behövs.

## Begränsningar och kontroll

- Google kan svara med HTTP 429. Det hände under provet. Vid HTTP- eller nätfel i indexet kontrollerar hämtaren upp till tre aktuella artiklar direkt på respektive blogg. Den kräver en matchande kanonisk länk och ett publiceringsdatum. Chainlink anger endast datum i reservläget, som använder 00.00 UTC för åldersfiltret.
- Rubrikmatchning och reservhämtning beror på bloggens HTML. En ombyggd blogg kan kräva ändringar i `scripts/publisher_feeds.py`. Indexet kan sakna artiklar. Google-länkar och Googles utdrag används inte som projektens original.
- För Watcher.Guru saknas ett verifierat kostnadsfritt direktflöde. Mediebevakningen är indirekt och kan också begränsas av Google. Ingen extra kopia av samma sökning skapas.
- En ansluten källa kan ha noll aktuella träffar. Granskningsreglerna för publicering gäller även när hämtningen lyckas.

Kör följande från projektroten med Python 3.12 för reproducerbara tester utan nätverk.

```sh
python3 -m unittest discover -s tests -p 'publisher_feeds_test.py' -v
```

Följande liveprov läser bara de berörda källorna. Det skriver inga datafiler och kör inget publiceringsflöde.

```sh
PYTHONPATH=scripts python3 - <<'PY'
import datetime, runpy
news = runpy.run_path('scripts/fetch-news.py')
now = datetime.datetime.now(datetime.timezone.utc).isoformat()
for s in news['FEEDS']:
    if s['id'] not in {'watcher', 'watcher-watch', 'solana', 'ondo', 'chainlink'}:
        continue
    if s.get('disabledReason'):
        print(s['id'], s['disabledReason'])
        continue
    status = s.copy()
    try:
        rows = news['fetch_rows'](s, status, now)
        print(s['id'], len(rows), status.get('coverage'))
        for row in rows:
            print(row['publishedAt'], row['originalUrl'])
    except Exception as exc:
        print(s['id'], type(exc).__name__, getattr(exc, 'code', ''))
PY
```
