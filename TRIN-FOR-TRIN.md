# Opdatér fra 8.0.2 til 8.0.3

Pakken indeholder seks filer, som alle skal ligge i repositoryets rod:

- `ministerier_nyheder.py`
- `regression_tests.py`
- `agency_sources.json`
- `agency_site_config.json`
- `README.md`
- `TRIN-FOR-TRIN.md`

1. Pak `Ministerienyt-8.0.3.zip` ud.
2. Åbn [repositoryets rod](https://github.com/JakobRud/Ministerienyt), og vælg **Add file → Upload files**.
3. Upload de seks filer direkte i roden, og commit dem samlet til `main`. Bevar alle andre filer, herunder artikelarkiverne.
4. Kontrollér under **Actions**, at `check`, `build` og `deploy` gennemføres. Efter udgivelse skal begge visninger vise **v8.0.3**.
5. Kontrollér under **Kilder og dækning** på Styrelsesnyt, at **DMI, Kort og Grunddata** linker til `dmikg.dk`, og at den nye hentning ikke giver en bemærkning for den tidligere Klimadatastyrelsen-kilde. Den dybe lokale kontrol fandt 15 aktuelle artikler; arkivet indeholder desuden bevarede historiske poster.

Workflow, token og cron-job.org skal ikke ændres. Upload også `agency_site_config.json`, som indeholder den opdaterede myndighedsovergang og opfølgningslisten.

SGAV beholder sit nuværende navn, indtil datoen for skiftet til STAVA er fastlagt. Dyrevelfærdskontrollen er registreret med start 1. januar 2027, men bliver først en aktiv nyhedskilde efter kontrol af en officiel nyhedsside. Opfølgningslisten aktiverer ikke kilder automatisk.

To ældre gemte artikellinks om API-nøgler findes endnu ikke på den nye DMIKG-side. Arkivposterne bevares; der opfindes ikke nye adresser. Se README for kontrolresultater og denne begrænsning.
