# Opdatér fra 8.0.3 til 8.0.4

Pakken indeholder seks filer, som alle skal ligge i repositoryets rod:

- `ministerier_nyheder.py`
- `regression_tests.py`
- `sources.json`
- `agency_sources.json`
- `README.md`
- `TRIN-FOR-TRIN.md`

1. Pak `Ministerienyt-8.0.4.zip` ud.
2. Åbn [repositoryets rod](https://github.com/JakobRud/Ministerienyt), og vælg **Add file → Upload files**.
3. Upload alle seks filer direkte i roden, og commit dem samlet til `main`. Bevar alle andre filer, især artikelarkiverne.
4. Kontrollér under **Actions**, at `check`, `build` og `deploy` gennemføres. Begge visninger skal derefter vise **v8.0.4**.
5. Kontrollér under **Kilder og dækning**, at Natur- og Dyrevelfærdsministeriet linker til `www.mndv.dk`, og at de berørte kilder henter normalt.

Skatte- og Vækstministeriets nyheder og pressemeddelelser hentes nu via deres officielle dynamiske kataloger. Spillemyndigheden bruger sin normale kilde, når den virker, og en verificeret reserve via myndighedernes fælles officielle søgeindeks ved udfald.

Hvis Spillemyndighedens hjemmeside igen er utilgængelig, kan der fortsat stå en konkret bemærkning om artikellinks, selv om reservehentningen virker. Den forsvinder automatisk, når den normale kilde virker igen. Ved den afsluttende kontrol virkede den normale kilde.

**Ny samlet kontrol før pakning:** Alle 101 hentekilder er kontrolleret, alle 142 regressionstests består, begge visninger er bygget, og RSS, årsarkiver, PWA og JavaScript er kontrolleret. Testresultaterne er beskrevet i README.

Workflow, token, cron-job.org og `agency_site_config.json` skal ikke ændres. Arkiver, historiske artikel-ID'er, datoer, første registreringer, læsemarkeringer og favoritvalg bevares.
