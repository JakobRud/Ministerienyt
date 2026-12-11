# Opdatér fra 8.0.5 til 8.0.6

1. Pak `Ministerienyt-8.0.6.zip` ud.
2. Åbn [repositoryets rod](https://github.com/JakobRud/Ministerienyt), og vælg **Add file → Upload files**.
3. Upload pakkens fire filer (`ministerier_nyheder.py`, `regression_tests.py`, `README.md` og `TRIN-FOR-TRIN.md`) direkte i roden, og commit dem samlet til `main`.
4. Kontrollér under **Actions**, at `check`, `build` og `deploy` gennemføres. Begge visninger skal derefter vise **v8.0.6**.

Arkiverne opdateres af crawleren som normalt. Der skal ikke uploades arkiver, kildelister, workflowfiler eller indstillinger.

Under **Alle** på Styrelsesnyt kan du søge efter de manglende artikler fra Fødevarestyrelsen:

- 17. november: [Suspendering af sygdomsfri status for BVD i Esbjerg Kommune ophører](https://www.foedevarestyrelsen.dk/nyheder/pressemeddelelser/2026/nov/bvd).
- 8. juli: [Ressortomlægning er trådt i kraft: Fødevarestyrelsen videreføres i Erhvervsministeriet](https://www.foedevarestyrelsen.dk/nyheder/webnyheder/2026/jul/fvst).
- 30. marts: [Kvægsygdom har ramt tre besætninger i Esbjerg](https://www.foedevarestyrelsen.dk/nyheder/webnyheder/2026/mar/bvd).

I testen fandt den lette opdatering de to første. Den sidste kom med, da crawleren gennemgik kildens sitemap. Vent på den dybe natkørsel, eller vælg **Run workflow** med **Gennemtving fuld kontrol af alle 2026-arkiver og sitemaps**, hvis du vil hente den med det samme efter udgivelsen.
