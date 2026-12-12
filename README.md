# Ministerienyt og Styrelsesnyt 8.1.1

## Version 8.1.1 – opdatering hver halve time hele døgnet

De almindelige opdateringer har to tidsrum hver time, også om aftenen og natten. Start kl. :07 og :37 i cron-job.org, med GitHub som reserve kl. :17 og :47 i dansk tid. GitHubs tjek for hvert tidsrum springer en normalt gennemført udgivelse over. Ministerienyt og Styrelsesnyt udgiver fortsat uafhængigt. Den dybe arkivkontrol og driftsbemærkningen efter mere end to timer er uændret.


## Version 8.1 – uafhængig udgivelse og løbende opdateringer

8.1 kan installeres direkte fra 8.0.8. Pakken indeholder også stabilitetsrettelserne fra 8.0.9. De to visninger har hver sin hentning og udgivelse. GitHub Pages modtager stadig en komplet side, som samler den nye visning med den anden visnings senest bevarede udgave. En langsom hentning holder derfor ikke den anden tilbage. Hvis en visning slet ikke kan nå nogen kilder, bevares den hidtidige side og dens tidsstempel.

Begge visninger viser nu **10 nyheder ad gangen**. Knappen nederst viser de næste op til 10 nyheder, og arkiv og filtre fungerer fortsat på alle poster.

| Dansk tid | Primære starter i cron-job.org | GitHubs reserver |
| --- | --- | --- |
| 06.00–17.59 | Minut 07 og 37 | Minut 17 og 47 |
| 18.00–05.59 | Minut 07 | Minut 17 |

Tiderne er starttidspunkter og gælder alle ugens dage. Udgivelsen sker, når den respektive hentning er færdig. Der er én aktiv kørsel pr. visning; en ventende reserve tjekker igen efter den igangværende udgivelse. Den springer et normalt gennemført tidsrum over. Efter et bredt kildeudfald kan et tidsrum højst få ét ekstra forsøg, og kun når de senest offentliggjorte data er mindst ti minutter gamle.

Den dybe kontrol kl. 03.23 og den månedlige fulde kontrol kl. 04.23 kører særskilt. Nye arkivfund gemmes til en kommende almindelig kørsel; arkivkontrollen forskyder ikke visningens offentlige tidsstempel. Tekstrettelser, artikel-ID’er og de eksisterende arkiver bevares.

Under “Kilder og dækning” vises advarslen for hver visning, så snart seneste udgivelse er over to timer gammel. Det kræver ikke et bestemt antal mislykkede kørsler. En samlet bemærkning om nedsat kildedækning kan vises på en nyligt opdateret visning. Når en gammel browserfane kan se en nyere udgivelse, foreslår den at genindlæse.

GitHub gemmer det løbende arkiv, kildediagnostik og senest bevarede visninger på grenen `ministerienyt-state`. Ved første udgivelse bruges `main`-arkiverne fra 8.0.8 som udgangspunkt, med bevarede tidsstempler. Til løbende kontrol kan du hente de to offentlige `status.json`-filer med tidspunkt, kildedækning og runnerfamilie. GitHub-reserven fungerer også, mens du tilpasser den eksterne tidsplan.

Alle 164 regressionstests bestod. En lokal test med de eksisterende arkiver kontrollerede, at en udgivelse bevarer den anden visning fil for fil, at totalt kildeudfald ikke erstatter den tidligere udgivelse, og at arkivfund kan gemmes uden at ændre siderne. Fire officielle kilder blev hentet i en separat liveprøve. GitHub Pages-udgivelsen skal bekræftes efter upload.

Som driftstest efter upload anbefales to hverdage og én nat. Sammenlign faktisk udgivelsestid for begge visninger med planen, tjek eventuel køtid og vurder, om de kilder, der sidst fik timeout, kan hentes fra en anden runnerfamilie. Brug en uafhængig netforbindelse, hvis de samme myndighedsværter fortsat ikke kan nås fra GitHub.


## Rettelser forberedt til 8.0.9, inkluderet i 8.1 – stabilitet ved samtidige kildeudfald

Hentningen den 12. december 2026 kl. 21.33 dansk tid havde 10 offentlige bemærkninger på Ministerienyt og 19 på Styrelsesnyt. Status viste henholdsvis 9 og 20 teknisk utilgængelige kilder. Det skyldtes hovedsageligt forbindelsestimeouts før indholdet blev læst. Mange ramte domæner pegede på den samme webadresse i DNS; deres offentlige arkiver svarede fra en anden forbindelse. Det er ikke bekræftet, hvor forbindelsen fra GitHub blev standset.

- I hyppige kørsler udløser en forbindelsestimeout højst én reel ventetid pr. vært i hvert henteforsøg. Kildegenforsøg og officielle reserver på andre værter bruges fortsat. Aften- og natplanen er uændret.
- Hvis mindst fire og mindst 20 procent af kilderne i en visning ikke kunne hentes, gælder højst ti minutters friskhed for at springe en ekstra kontrol over mod normalt tyve. Ved et tilsvarende bredt forbindelsesudfald forsøger næste kørsel med den anden af GitHubs x64- og ARM-runnerfamilier. En fungerende runner beholdes; det er ikke en uafhængig internetforbindelse, og forbindelsen til de ramte myndigheder skal bekræftes efter udgivelse.
- Forsknings-, Uddannelses- og Digitaliseringsministeriets verificerede Via Ritzau-arkiv bruges som reserve ved udfald på hjemmesiden. Det dækker pressemeddelelser, ikke nødvendigvis andre nyheder. En allerede registreret artikel beholder afsenderens egen adresse ved match.
- Ved bredt udfald viser “Kilder og dækning”, hvor mange aktive kilder der ikke kunne hentes. Bemærkninger pr. kilde, tidligere artikler og tidspunktet for den seneste vellykkede hentning pr. kilde bevares.

I en simulering med 11 af de berørte kilder faldt antallet af forbindelsesforsøg, der ramte et timeout, fra 78 til 24. Den officielle Via Ritzau-reserve blev hentet live som led i samme test og indeholdt aktuelle publikationer fra 9. og 10. december. Den aktuelle produktionsstatus blev brugt til at bekræfte valget af reserve-runner og friskhedskontrollen. Begge visninger er bygget lokalt med eksisterende arkiver. Alle 163 regressionstests bestod.


## Version 8.0.8 – danske tegn i rubrikker og beskrivelser

Ved kontrollen 11. december 2026 fandtes rubrikker og manchetter med fejlkodede danske tegn i 15 offentlige arkivposter (4 på Ministerienyt og 11 på Styrelsesnyt). De blev sammenholdt med de 15 officielle artikelsider. Rettelserne i `article_text_repairs.json` gælder kun de berørte værdier. En korrekt eller allerede opdateret værdi overskrives ikke. Programmet gemmer de rettede tekster, mens artiklernes datoer, links og ID’er bevares.

HTML-svar uden eksplicit HTTP-tegnsæt læses som UTF-8, når indholdet kan afkodes sikkert som UTF-8. Eksplicit angivne tegnsæt og reservevejen for øvrige svar bevares.

Alle 159 regressionstests bestod. De 15 rettelser er kontrolleret i de lokalt byggede årsarkiver og ved at gemme og genindlæse data. Artikel-ID’er og datoer er bevaret.

Versionen indeholder også de tidligere leverede driftsforbedringer fra 8.0.7. Den kan derfor installeres direkte fra 8.0.6.

## Version 8.0.7 – hurtigere opdateringer og tidligere melding om forsinkelser

- Mandag til fredag kl. 07.00–18.00 dansk tid vises en driftsbemærkning under “Kilder og dækning”, når data er mindst 90 minutter gamle, og mindst to planlagte opdateringer er udeblevet. Om aftenen, om natten og i weekender er grænsen fortsat mindst tre timer og to udeblevne opdateringer. Alderen måles for hver visning.
- Ministerienyt og Styrelsesnyt hentes sideløbende i samme GitHub-job. Udgivelsen venter på begge resultater. En hyppig kørsel må bruge højst 40 minutter på selve genereringen, så en fastlåst kørsel hurtigere giver plads til den næste. Der er fortsat mere tid til dybe kontroller.
- De hyppige kørsler undgår flere skjulte HTTP-forsøg pr. anmodning. Genforsøg på kildeniveau og reserveindgange er stadig i brug, men en aktiv begrænsning fra en kilde (HTTP 429) får næste planlagte kontrol til at prøve igen. Den dybe kørsel bruger fortsat sine normale HTTP-genforsøg. Allerede hentede artikler bevares, og vedvarende kildefejl vises stadig.

Alle 157 regressionstests bestod. Begge visninger blev bygget lokalt med bevarede artikel-ID’er og datoer. Workflowets byggesteg er testet med to samtidige processer i alle tre tilstande samt med fejl i en af processerne.

Tidsplan og ekstern udløser er uændret. 90 minutter er grænsen for synlig advarsel i arbejdstiden; GitHub og kildernes oppetid påvirker den faktiske udgivelsestid.

## Version 8.0.6 – korte artikeladresser

Crawleren krævede tidligere mindst fem tegn i sidste del af de fleste artikeladresser. Det udelukkede gyldige nyheder fra Fødevarestyrelsen med adresser, der ender på fx `/bvd` og `/fvst`. Længdekravet er fjernet i det fælles filter. Kildens domæne og nyhedssektion afgrænser fortsat kandidaterne, og filtre for bl.a. arkiver, listesider, filer og usikre udgivelsesdatoer gælder stadig.

Testet den 11. december 2026 mod Fødevarestyrelsens officielle arkiver: Den lette kørsel fandt de to kendte manglende artikler fra 8. juli og 17. november. En kørsel med sitemap fandt også en manglende artikel fra 30. marts. Med samme kildedata hentede 8.0.5 ingen af de tre. Artiklerne kunne føjes til det eksisterende arkiv med originale udgivelsesdatoer og uden at ændre eksisterende artikelidentiteter.

Alle 155 regressionstests bestod. Begge visninger blev bygget lokalt, og de tre artikler blev bekræftet i Styrelsesnyts genererede årsarkiv.

Pakken indeholder kun crawler, regressionstests og to vejledninger. Den normale kørsel efter upload kan hente de to første artikler; den tredje kan komme ind ved næste dybe kørsel, der gennemgår sitemapet.


## Version 8.0.5 – automatisk genkontrol af delvise forbindelsesfejl

Kontrolleret den 6. december 2026 mod version 8.0.4. Den konkrete bemærkning kom fra Miljøministeriet: Begge listeindgange havde forbindelsesfejl, mens den officielle Via Ritzau-kanal stadig leverede 52 kandidater. De 57 arkivposter blev bevaret. Hjemmesiden virkede igen ved den nye livekontrol; der er derfor ikke ændret kildeadresser eller antaget et nyt domæne.

### Hvad der nu sker automatisk

Tidligere fik totalt fejlede kilder normale genforsøg og ved DNS-fejl også en senere kontrol. Et delvist udfald kunne derimod blive stående uden senere genkontrol, fordi en alternativ metode havde leveret data.

- Delvise, offentligt synlige forbindelsesfejl med fungerende hentning bliver nu lagt til senere genkontrol. Det gælder timeout, afbrudt forbindelse, midlertidige DNS-fejl og de genkendte HTTP 408/429/500/502/503/504-fejl.
- Genkontrollen sker efter de øvrige kilder og tidligst 15 sekunder efter det foregående forsøg, med en ny HTTP-session. Den bruger samme kilde, samme lette/dybe tilstand og de eksisterende officielle reservemetoder. Nye artikler fra første forsøg indgår i cachen til genkontrollen.
- Der er samlet **højst tre ekstra kildeforsøg pr. visning og kørsel**, inklusive den tidligere DNS-genkontrol. Totale DNS-udfald prioriteres først. Eventuelle øvrige kilder prøves igen ved næste almindelige opdatering.
- For en delvist fungerende kilde bruges genkontrollen kun som erstatning, når den består kvalitetskontrollen, ikke har aktuelle fejl og mindst bevarer det tidligere kandidatantal. Et lavere kandidatantal eller en fortsat advarsel kan derfor ikke skjule et problem. Gyldige nye artikler fra begge forsøg bevares, også hvis genkontrollen ikke kan erstatte den første status.
- Overståede fejl bevares i `recovery_errors`. `recovery_outcome` viser `recovered`, `partial` eller `unresolved` ved en udført genkontrol. Den vedvarende kildestatus gemmer seneste genkontroltidspunkt og udfald samt antal vellykkede genopretninger.
- Hvis forbindelsesproblemet fortsætter, forklarer den offentlige bemærkning, at nyheder stadig hentes, at arkivet bevares, og at automatisk genkontrol er udført. De tekniske fejl ligger fortsat i status og diagnostik. Vedvarende problemer, usikre datoer, manglende dækning og utilgængelige artikellinks er fortsat synlige.
- HTTP 403/404, certifikatfejl og layoutændringer får ikke den nye ekstra netværksgenkontrol. Der ændres ikke TLS-kontrol, gættes nye adresser eller omdøbes myndigheder automatisk. Kildens allerede eksisterende normale genforsøg og reservemetoder bevares.

Denne ændring gør midlertidige netværksudfald mere selvkørende. Den kan ikke reparere en anden myndigheds hjemmeside eller automatisk skrive korrekt kode til alle fremtidige redesigns. Den opretter ingen ny ChatGPT-automatisering og sender ingen e-mails eller andre beskeder.

### Validering før pakning

- **153 regressionstests består.** De nye tests omfatter genopretning efter delvise udfald, vedvarende fejl, dårligere genforsøg, bevarelse af artikler fra begge forsøg, genbrug af cache, fælles forsøgsmaksimum, DNS-prioritet, fortsat linkadvarsel og bevaret teknisk diagnostik bag en forståelig offentlig bemærkning.
- Miljøministeriets samlede hentning er testet med en simuleret første forbindelsesfejl og derefter en rigtig livehentning gennem den nye genkontrol. Resultatet var to forsøg, vellykket genopretning og ingen offentlig bemærkning. Samtlige eksisterende artikel-ID'er, datoer og første registreringer blev bevaret.
- Alle **101 hentekilder** er kontrolleret live: 22 ministerielle kilder og 79 myndighedskilder. Alle havde teknisk vellykket hentning uden offentlige bemærkninger ved kontrollen. Naturstyrelsen havde en delvis intern hentefejl med bevaret normal dækning; fejlen er bevaret i diagnostikken og blev håndteret af den eksisterende regel for fungerende alternative metoder.
- Begge visninger er bygget fra de aktuelle arkiver (1.137 ministerielle og 3.575 myndighedsposter). Artikel-ID'er, datoer og første registreringer er bevaret. HTML, RSS, årsarkiver, PWA, perioderækkefølge og JavaScript-syntaks er kontrolleret. Ingen arkivfiler følger med pakken.

Pakken indeholder kun crawler, tests og de to vejledninger. Ingen kildelister, arkivfiler, myndighedsindstillinger, workflow eller cron-job.org-opsætning skal erstattes.

## Version 8.0.4 – tre kildeproblemer rettet og ny samlet kontrol

Kontrolleret den 3. december 2026 mod den aktuelle version 8.0.3. Pakken indeholder seks filer og ændrer ikke workflow, cron-job.org, artikelarkiver eller myndighedernes opfølgningsliste.

- **Skatte- og Vækstministeriet:** De nye dynamiske kataloger for nyheder og pressemeddelelser hentes gennem hjemmesidens eget offentlige `/api/indexSearch` med indekset `skm-da`. Begge indgange gennemgås med hver sit officielle side-id. En fejl på det ene katalog bevares som en konkret bemærkning, selv om det andet virker. Lette kørsler henter højst 100 resultater pr. katalog; dybe kontroller beholder 1.000. Alle 78 gemte artikler bevares.
- **Ministeriet for Natur og Dyrevelfærd:** `mgtp.dk` viderestiller nu til `www.mndv.dk`. Kildens forside og aktive og historiske nyhedsruter bruger det nye officielle domæne. Gamle `www.mgtp.dk`-artikellinks flyttes til samme verificerede sti på det nye domæne. Alle 40 gemte poster, artikel-ID'er, datoer, første registreringer og tidligere læsemarkeringer bevares. Ældre poster fra `mgtp.dk` uden www beholder deres fungerende viderestillingslinks, så gamle poster med særskilte ID'er og datoer ikke automatisk sammenlægges ved domæneskiftet.
- **Spillemyndigheden:** Hjemmesiden svarede tidligere på dagen 404, men virker igen ved den afsluttende kontrol. Den normale officielle kilde bruges først. Hvis nyhedssiden ikke kan hentes efter genforsøg, kan crawleren hente fra det samme offentlige myndighedsindeks via Skatte- og Vækstministeriets fungerende API-adgang. Reserveadressen og den afgrænsede nyhedsrods UUID er verificeret og konfigureret udtrykkeligt; der gættes ikke adresser eller identifikatorer. Indekset og artikelstierne afgrænser resultatet til Spillemyndighedens egne nyheder. Alle 39 gemte 2026-artikler bevares.
- **Reelle linkfejl forbliver synlige:** Hvis reservehentningen virker, men udgiverens nyhedsside stadig er utilgængelig, forklarer en konkret offentlig bemærkning, at nyhedsdata hentes, men artikellinks kan være utilgængelige. Når den normale kilde virker igen, bruges den automatisk, og bemærkningen forsvinder. En vellykket API-hentning skjuler således ikke et reelt problem med at åbne kilden.

Officielle adresser kontrolleret:

- [Skatte- og Vækstministeriets pressemeddelelser](https://svmn.dk/aktuelt/presse-nyheder/pressemeddelelser) og [nyheder](https://svmn.dk/aktuelt/presse-nyheder/nyheder).
- [Natur- og Dyrevelfærdsministeriets nye nyhedsside](https://www.mndv.dk/nyheder). Alle 40 eksisterende artikelstier findes i det nye officielle sitemap; tre artikler fra forskellige dele af arkivet er også åbnet med korrekt viderestilling og overskrift.
- [Spillemyndighedens nyheder](https://www.spillemyndigheden.dk/nyheder). Den officielle offentlige søgefunktion leverer 331 historiske nyhedsposter, heraf 39 fra 2026. UUID'et skal sendes med bindestreger; det bekræftede format er angivet i kildekonfigurationen.

### Ny samlet test før pakning

- **142 regressionstests består**, herunder nye kontroller af begge kataloger, delvise fejl, let/dyb hentning, reservehentning, afgrænsning mod andre myndigheder, fortsat offentlig linkadvarsel, vedvarende fejl og automatisk tilbagevenden til den normale kilde. Domæneskiftet testes også mod historiske ID'er, datoer og læsemarkeringer.
- **Alle 101 hentekilder** er kontrolleret live: 22 ministerielle kilder og 79 myndighedskilder. Det nye Natur- og Dyrevelfærdsdomæne blev rettet og derefter kontrolleret igen. Det afsluttende resultat er teknisk vellykket hentning uden aktuelle offentlige bemærkninger for alle kilder. DMI og Klimadatastyrelsen vises fortsat samlet, så Styrelsesnyts synlige liste har én række færre end antallet af hentekilder.
- De tre berørte kilder er desuden kontrolleret i både let og dyb kørsel. Natur og Dyrevelfærd gav 15/60 kandidater, Skatte- og Vækstministeriet 200/960 og Spillemyndigheden 50/331. API'erne indeholder også ældre år; kandidattal er derfor ikke antallet af viste 2026-artikler.
- Spillemyndighedens reserve er testet med en simuleret fejl på den normale indgang og et **rigtigt kald til det fælles officielle API**. Nyhedsdata blev hentet, og advarslen om utilgængelige artikellinks blev bevaret som forventet.
- Begge visninger er bygget fra de nyeste hentede arkiver: 1.121 ministerielle og 3.549 myndighedsposter. Samtlige eksisterende artikel-ID'er, publiceringsdatoer og første registreringer er bevaret. HTML, RSS, årsarkiver og PWA-filer er genereret; JavaScript-syntaks, kontakttekst og rækkefølgen **Alle, I dag, 3 dage, 7 dage, 30 dage** er kontrolleret.
- De ti offentlige filer for begge visninger (HTML, status, RSS, årsarkiv og manifest) svarede 200. JSON og XML kunne læses. De seneste ti GitHub-kørsler var gennemført med succes; den eksterne opdateringsrytme fungerer.

Upload pakkens seks filer samlet i repositoryets rod. De løbende artikelarkiver skal bevares og følger derfor ikke med pakken. Eksisterende kommende myndighedsændringer fra 8.0.3 bevares.

## Version 8.0.3 – DMI, Kort og Grunddata og kommende myndighedsændringer

Kontrolleret den 1. december 2026 mod den aktuelle version 8.0.2:

- **DMI, Kort og Grunddata:** Fusionen træder i kraft 1. december 2026. Klimadatastyrelsens gamle nyhedsarkiv svarer nu 404. Kilden bruger derfor den nye officielle hjemmeside på `dmikg.dk`, dens dynamiske GoBasic-nyhedsliste og officielle sitemap. DMI.dk hentes fortsat som supplerende nyhedskanal. Den eksisterende fælles kildevisning og oversættelse af gamle favoritvalg bevares, og kildelinket fører til den nye hjemmeside.
- **Historiske links:** 14 af de 16 gemte Klimadatastyrelsen-adresser er verificeret på det nye domæne med samme overskrift. De flyttes til den nye artikelsti. Artikel-ID, første registrering, historisk afsender og publiceringsdato bevares. Gamle og nye URL-hashværdier genkendes, så flytningen også bevarer tidligere læsemarkeringer. De sidste to gemte adresser til nyheden om API-nøgler findes ikke på den nye hjemmeside og svarer 404 ved den tilsvarende nye sti. De gamle arkivposter bevares uden at opfinde et nyt link eller slå forskellige historiske datoer sammen. De to utilgængelige links er en kendt begrænsning; rettelsen genopretter den løbende nyhedshentning.
- **SGAV → Styrelsen for Arealer og Vand (STAVA):** Navneskiftet er registreret til opfølgning i `authority_watchlist`. Den officielle meddelelse den 26. november 2026 angiver 2027, men ingen præcis dato. SGAV beholder derfor sit nuværende navn og sin kilde, indtil dato og officiel nyhedskanal er kontrolleret. Ingen automatisk omdøbning er aktiveret.
- **Dyrevelfærdskontrollen:** Den tidligere upræcise forventning om begyndelsen af 2027 er opdateret til 1. januar 2027 på baggrund af myndighedens officielle rekrutteringsopslag. Datoen er registreret i opfølgningslisten. En aktiv kilde tilføjes først efter kontrol af etablering og en fungerende officiel nyhedsside. Digital Sundhed Danmark og Sundhedsdatastyrelsens eksisterende overgang ved årsskiftet bevares.

Opfølgningslisten er dokumentation. Den foretager ikke selv internetsøgninger, sender ikke beskeder og aktiverer ikke kilder automatisk.

Officielle kilder:

- [DMI, 30. november 2026: Ny styrelse slår dørene op](https://www.dmi.dk/nyheder/2026/ny-styrelse-slaar-doerene-op-velkommen-til-dmi-kort-og-grunddata).
- [DMI, Kort og Grunddatas officielle nyhedsside](https://dmikg.dk/om-dmi-kort-og-grunddata/nyheder).
- [SGAV, 26. november 2026: Styrelsen skifter navn](https://sgav.dk/alle-nyheder/nyheder/2026/nov/styrelsen-skifter-navn).
- [Officielt rekrutteringsopslag: Vi søger stærke lederprofiler til Dyrevelfærdskontrollen](https://candidate.hr-manager.net/ApplicationInit.aspx?DepartmentId=19122&MediaId=5321&ProjectId=172818&cid=3010) (opslaget er nu lukket; den indekserede opslagstekst angav oprettelse 1. januar 2027).
- [Bygningsstyrelsens institutionsoversigt, opdateret 11. november 2026](https://bygst.dk/facility-management/statens-facility-management/boelge-2/institutioner-i-boelge-2/), hvor Dyrevelfærdskontrollen er anført fra 1. januar 2027.

Validering: 132 regressionstests består. Den nye DMIKG-kilde består selvtesten i både let kørsel (7 aktuelle kandidater) og fuld arkivkontrol (15 aktuelle kandidater og artikler) uden hentefejl. Alle 16 eksisterende Klimadatastyrelsen-poster bevares ved sammenfletningen. Begge visninger er genereret fra de eksisterende arkiver, og den genererede JavaScript er syntakskontrolleret.

Upload pakkens seks filer samlet. Workflow, token, cron-job.org og eksisterende artikelarkiver skal bevares. `agency_site_config.json` er med i denne pakke og skal uploades sammen med kilde- og crawlerrettelsen.

## Version 8.0.2 – tre kildebemærkninger rettet

Kontrolleret den 17. november 2026 mod den aktuelle version 8.0.1:

- **DREAM:** Nyhedsarkivets GoBasic-søgning svarede 200, men uden resultater. Det officielle sitemap virker og aktiveres nu som reserve. Crawleren besøger det også ved et tomt arkiv, selv om et tidligere sitemap-tjek er cachet. Sitemappets ændringsdato bruges ikke som publiceringsdato; nye artikler skal stadig have en sikker dato på artikelsiden. Sitemappet gav 14 aktuelle 2026-kandidater, og alle 16 arkivposter blev bevaret. To ældre gemte adresser optræder ikke længere i det nuværende sitemap; de slettes ikke af den grund. Et sitemap er myndighedens egen oversigt og kan også være ufuldstændigt.
- **Ministeriet for Natur og Dyrevelfærd:** En timeout på anden GoBasic-resultatside gav en bemærkning. De hyppige fast-kørsler bruger nu én HTML-side og den nyeste API-resultatside med 15 kandidater. Den daglige dybe kontrol og den fulde audit beholder deres bredere arkivgennemgang. Alle 38 gemte artikler bevares.
- **Færdselsstyrelsen:** Et mislykket første forsøg blev føjet til fejlene fra et vellykket genforsøg. Overståede fejl gemmes nu særskilt i `recovery_errors`, og det aktuelle resultat vurderes selvstændigt. Aktuelle fejl fra sidste forsøg og dækningstjek vises fortsat. Alle 50 arkivposter bevares.
- Læsende GoBasic-POST-søgninger genforsøges én gang efter et sekund ved timeout, forbindelsesfejl og HTTP 502/503/504. Det samme søgekald gentages; 403 og andre vedvarende fejl genforsøges ikke af denne mekanisme. Fejl efter sidste forsøg beholdes.

De tre kilder er prøvet direkte i både let og dyb kørsel: alle bestod selvtesten uden offentlig bemærkning, og alle eksisterende artikel-ID'er blev bevaret. 128 regressionstests består, inklusive vedvarende fejl, vellykket genopretning, sitemap-årsfiltrering og tidligere myndighedsrettelser. Begge visninger er genereret lokalt, og JavaScript-syntaksen er kontrolleret.

Pakken ændrer kun crawler, tests, de to kildelister og vejledninger. Eksisterende arkiver, myndighedsovergangen ved årsskiftet, workflow og cron-job.org bevares.

## Version 8.0.1 – DNS-genkontrol og kommende myndighedsændringer

Dansk Dekommissionerings bemærkning den 1. november 2026 skyldes DNS-fejl på dekom.dk. Både Google Public DNS og Cloudflare svarede SERVFAIL; Cloudflare angav ingen tilgængelig autoritativ navneserver. Både dekom.dk og www.dekom.dk var berørt. Det kan ikke repareres i denne crawler, og en anden URL eller deaktiveret certifikatkontrol er ikke en løsning.

- Efter de normale kildeforsøg genkontrolleres totalt fejlede DNS-hentninger én gang med en ny HTTP-session, efter at de øvrige kilder er behandlet og tidligst 15 sekunder efter sidste forsøg. Højst tre kilder får denne ekstra kontrol pr. visning og kørsel.
- En genoprettet kilde får sin aktuelle selvtest og dækning kontrolleret igen. De tidligere fejl bevares i statusfilens `recovery_errors`. Et vedvarende udfald beholder sin fejlstatus og følger den eksisterende regel for offentlige bemærkninger. Der anvendes fortsat normal DNS og TLS-kontrol.
- De 11 eksisterende artikler fra Dansk Dekommissionering bevares. Pakken kan ikke love, at bemærkningen forsvinder, før myndighedens DNS virker igen.
- Sundhedsdatastyrelsen hentes fortsat frem til 31. december 2026. Fra 1. januar 2027 dansk tid stopper hentningen automatisk. Kilden vises som **Arkiv**, og historiske artikler, artikel-ID'er, datoer og favoritvalg bevares. Ophøret tælles ikke som en ny fejl eller en frisk hentning.
- `agency_site_config.json` dokumenterer Dyrevelfærdskontrollen og Digital Sundhed Danmark som kommende kilder, der skal verificeres. Listen udfører ikke automatisk internetsøgning eller gætter nye URL'er. Dyrevelfærdskontrollen tilføjes først ved bekræftet etablering og fungerende officiel nyhedskilde; præcis startdato er endnu ikke bekræftet. En officiel nyhedskilde for Digital Sundhed Danmark skal ligeledes verificeres før aktivering.
- Den allerede forberedte DMI/Klimadatastyrelsen-fusion fra 1. december 2026 bevares.

Officielle kilder:

- [Sundhedsdatastyrelsen om overgangen til Digital Sundhed Danmark](https://sundhedsdatastyrelsen.dk/om-os/organisation/digital-sundhed-danmark): Sundhedsdatastyrelsen ophører 31. december 2026; den nye organisation etableres 1. januar 2027.
- [Justitsministeriets meddelelse på Regeringen.dk, 29. september 2026](https://regeringen.dk/aktuelt/nyheder/2026/flere-kontroller-og-haardere-konsekvenser-regeringen-styrker-kontrollen-af-dyrevelfaerd-markant/): Dyrevelfærdskontrollen planlægges som selvstændig styrelse i begyndelsen af 2027.

Validering: 122 regressionstests består, inklusive DNS-genopretning, vedvarende udfald, certifikatfejl, dansk datoskift og arkivstatus. Begge visninger er genereret lokalt fra de eksisterende arkiver. Ingen arkivfiler eller GitHub-workflow er ændret i denne pakke. Den eksisterende cron-job.org-opsætning skal ikke ændres.

## Version 8.0 – drift og klarere forventninger

### 1. Opdateringsrytmen

De seneste kørsler gennemføres normalt på 8–11 minutter. De observerede pauser på op til seks timer ligger mellem GitHubs planlagte udløsninger. En ændret cron-frekvens alene giver derfor ikke stabil opdatering.

- Workflowet understøtter en uafhængig ekstern udløser gennem `workflow_dispatch` med `only_if_stale: true`.
- Det nye `update_gate.py` kontrollerer begge offentlige statusfiler. Er begge visninger under 20 minutter gamle og på samme version, springes ekstra hentning over.
- Manglende, ugyldig, fremtidsdateret eller utilgængelig status udløser en opdatering. Upload, almindelig manuel kørsel, natlig dyb kontrol og fuld audit springes aldrig over på grund af friskhedstjekket.
- Workflowet har tre job: `check`, `build` og `deploy`. GitHub Pages-miljøet beskytter kun udgivelsen; en ventende udgivelse spærrer derfor ikke nye arkivhentninger.
- Builds kører fortsat ét ad gangen og henter den aktuelle `main`, så kølagte kørsler bruger seneste arkiv. Tidsplaner og den eksterne udløser afbryder ikke en igangværende crawl. En upload eller eksplicit manuel genstart kan erstatte et gammelt build.
- En nyere udgivelse kan erstatte en ældre ventende udgivelse. Den eksisterende tre-timersgrænse og kildealarmer bevares.

**Aktivering kræver én manuel opsætning:** Følg [EKSTERN-OPDATERING.md](EKSTERN-OPDATERING.md). Ingen konto, nøgle eller ekstern tidsplan er oprettet eller aktiveret af denne versionspakke. GitHubs indbyggede tidsplan fortsætter som reserve. Den uafhængige udløser mindsker afhængigheden af GitHubs cron, men GitHub Actions skal stadig være tilgængelig for at bygge og udgive.

### 2. Kontrol af de fem kilder med usædvanlig stilhed

De fem kilder er kontrolleret den 29. oktober 2026 gennem deres officielle arkiver og den fulde crawlerkontrol. Der blev ikke fundet nyere historier, som manglede i det gemte arkiv. Alle eksisterende artikel-ID’er er bevaret ved sammenlægningen. SIRIs ene genhentede post blev genkendt som eksisterende, så arkivet blev ikke udvidet af den.

| Kilde | Seneste verificerede artikel | Arkivposter | Resultat |
| --- | --- | ---: | --- |
| Finansministeriet | 9. oktober 2026 | 28 | Ingen nyere manglende historier fundet |
| Justitsministeriet | 14. oktober 2026 | 44 | Ingen nyere manglende historier fundet |
| Sundheds- og Kirkeministeriet | 9. oktober 2026 | 70 | Ingen nyere manglende historier fundet |
| Styrelsen for International Rekruttering og Integration | 13. oktober 2026 | 42 | Ingen nyere manglende historier fundet |
| Styrelsen for Arbejdsmarked og Rekruttering | 19. oktober 2026 | 22 | Ingen nyere manglende historier fundet |

Stilhedssignalerne er interne kontrolsignaler og ikke i sig selv bevis på en fejl. De er ikke deaktiveret eller givet kunstigt nyere datoer. Kontrollen er et dateret øjebliksbillede; den garanterer ikke fremtidig fuldstændighed. Artikler, der er fjernet fra kildernes aktuelle oversigter, bevares fortsat i arkivet.

### Fødevarestyrelsen: rettet før udgivelse af 8.0

En ny bemærkning den 29. oktober skyldtes et udløbet certifikat på adressen uden www. Den officielle www-adresse kunne hentes med normal certifikatkontrol.

- Startadresserne og de offentlige artikellinks bruger nu `https://www.foedevarestyrelsen.dk`.
- Kilden bruger denne udtrykkeligt konfigurerede origin til liste- og artikelhentning. Andre kilders særlige hente-origins ændres ikke, og TLS-kontrollen er ikke slået fra.
- Gamle artikellinks flyttes ved indlæsning. Canonical-identitet, artikel-ID og læsemarkeringer bevares på tværs af www og ikke-www.
- Det lette tjek afsætter én API-side til hver af de to nyhedsstrømme, så både pressemeddelelser og webnyheder bliver kontrolleret ved hver kørsel. Dybe kontroller følger fortsat hele arkivet inden for kildebudgettet.
- Live-kontrollen af det lette tjek gav 18 kandidater fordelt på begge strømme, ingen hentefejl og ingen offentlig bemærkning. Alle 41 eksisterende historier er bevaret. Tre genhentede poster genkendes som eksisterende og giver ingen ekstra arkivposter. Den fulde kontrol gav 78 kandidater, ingen hentefejl og ingen offentlig bemærkning; alle 41 historier og deres artikel-ID’er er fortsat bevaret.

Pakken indeholder derfor også den ændrede `agency_sources.json` og i alt otte filer.

### 3. Tydelige forventninger

Under **Om siden og kontakt** på begge visninger står nu: “Oversigten kan være forsinket eller ufuldstændig. Kontrollér altid oplysningerne hos den officielle kilde.” Teksten føjes til den eksisterende beskrivelse af hobbyprojektet. Forsiden får ingen ekstra bannertekst.

### Validering

- 116 lokale regressionstests bestået, inklusive friskhedsgrænse, begge visninger, netværksfejl, ugyldige tidsstempler, natlig audit, manuelle kørsler og den nye Om-tekst.
- Workflowet er valideret med actionlint 1.7.12 uden fejl. Eksempler på frisk og gammel status er testet; statusfejl udløser opdatering.
- Friskhedskontrollen er kørt mod de aktuelle offentlige statusfiler. Den starter ikke selv en GitHub-kørsel; udløserens POST skal afprøves efter opsætning.
- Begge sider er genereret fra de eksisterende arkiver og JavaScript-syntakskontrolleret. Den progressive indlæsning og tre-timersgrænsen er bevaret.
- De fem kilder er fuldt gennemgået uden fund af nyere manglende artikler eller hentefejl.

Versionen er klargjort og lokalt testet; workflowets faktiske build og deploy kan først bekræftes efter upload. Den eksterne tidsplan kan først bekræftes efter din opsætning og test. Kildelistens medlemskab, artikelarkiver, perioder, kontaktoplysninger og den fælles besøgstæller ændres ikke. Fødevarestyrelsens henteadresser er opdateret som beskrevet ovenfor.


## Rettet i version 7.5.6

Folketingets Ombudsmands nyhedsarkiv leverer nu en dynamisk GoBasic-liste. Crawleren kunne hente selve siden, men fik ingen artikellinks og viste derfor en reel bemærkning om nul kandidater. Den officielle årsoversigt indeholder også nyheder fra oktober, mens det gemte arkiv stoppede i august.

- Kilden bruger nu sidens egen GoBasic-listefunktion, herunder alle resultatsider i den fulde kontrol.
- Der er desuden automatisk genkendelse af GoBasic-arkiver: Når HTML-siden er tom for artikellinks, men indeholder den officielle `.archive-search-result[data-config]`-konfiguration, prøves listefunktionen inden for det eksisterende sidebudget.
- Den automatiske reserve kræver en konkret listekonfiguration på kildens egen hjemmeside. Den foretager ingen ekstra API-kald, når siden allerede leverer genkendte artikellinks. Et eksplicit `gobasic_dynamic_list: false` respekteres fortsat.
- Eksisterende artikel-ID’er og det gemte arkiv bevares ved sammenlægning. Publiceringsdatoer kontrolleres fortsat på artikelsiderne; datoer fra brødtekst bruges ikke.
- Der ændres ikke på grænserne for offentlige bemærkninger, opdateringsplan eller besøgstæller.

Validering: 108 regressionstests bestået, inklusive automatisk genkendelse, fravalg, statiske lister uden ekstra kald og en dynamisk årsoversigt med flere resultatsider. Fuld live-kontrol 29. oktober 2026: 19 kandidater genkendt, ingen hentefejl og ingen offentlig bemærkning. Arkivet går fra 16 til 19 historier; de tre manglende historier er fra 6., 9. og 26. oktober. Alle eksisterende artikel-ID’er er bevaret. De øvrige to genhentede poster genkendes som eksisterende historier. Den automatiske reserve er desuden live-kontrolleret hos Erhvervsministeriet og Patent- og Varemærkestyrelsen uden offentlige bemærkninger eller hentefejl.

Officielt arkiv: [Folketingets Ombudsmand – nyheder 2026](https://www.ombudsmanden.dk/find-viden/nyheder/2026).


## Rettet og robustgjort i version 7.5.5

De tre offentlige bemærkninger på Ministerienyt og fire på Styrelsesnyt er gennemgået mod de berørte officielle hjemmesider den 28. oktober 2026.

| Kilde | Årsag og rettelse |
| --- | --- |
| Erhvervsministeriet | GoBasic har en separat “Publiceret”-label med et tilstødende `data-date`-felt. Dette afgrænsede officielle felt læses nu også ved lange artikeltekster. Månedsoversigten `sep-1` genkendes ikke længere som en artikel. |
| Sundheds- og Kirkeministeriet | Domæneskift fra ism.dk til skim.dk. Nyhedsindgange og RSS opdateres, og den officielle dynamiske GoBasic-liste og årsarkivet bruges som supplement. Gamle artikellinks flyttes automatisk, mens ID, læsemarkeringer og artikeldata bevares. |
| Socialministeriet | sm.dk afviser automatiske kald med HTTP 403. Ministeriets egen Via Ritzau-pressekanal (13560921) tilføjes som supplement; hjemmesiden forsøges fortsat, og fejlen bevares i diagnostikken. |
| Patent- og Varemærkestyrelsen | Samme GoBasic-datofelt som Erhvervsministeriet. Publiceringsdatoen læses nu korrekt. |
| Anklagemyndigheden | Nyt WordPress-arkiv med nye artikeladresser og kort. Kilden bruger nu den filtrerede liste over almindelige nyheder, de nye kort og `pg`-paginering. Den særskilte regionale “Anklager Updates”-strøm tilføjes ikke. Eksisterende historier bevares ved genkendelse. |
| Naturstyrelsen | Platformen har flyttet den offentlige API-konfiguration fra Next-data til et særskilt `__PUBLIC_RUNTIME_CONFIG__`-felt. Begge former understøttes. Artikelhovedets eksplicitte publiceringstid kan desuden læses som reserve. |
| Miljøstyrelsen | Samme API- og datoændring som Naturstyrelsen. Både den officielle nyheds-API og reservevejen gennem sitemap og artikelhovedets dato virker igen. |

### Fælles forbedringer

- GoBasic stopper efter det samlede officielle antal resultater, også når sidste side er kortere. Dermed undgås ekstra kald efter sidste side.

- Ved et uventet helt tomt resultat fra en kilde med tidligere artikler foretages ét ekstra forsøg inden for det eksisterende retry-budget. Ingen ekstra forsøg, når alle fund blot allerede kendes.
- En fejlet eller advarselsramt fuld kontrol sænker ikke længere det normale kandidatniveau i driftsdata. Vedvarende fejl skal fortsat kunne ses og må ikke gradvist blive opfattet som normal drift.
- Datoer tages fra officielle publiceringsfelter, ikke fra brødtekst, ændringsdato eller et gættet URL-år. Fremtidsfilteret og den eksisterende dubletkontrol bevares.
- De eksisterende artikelarkiver og artikel-ID’er bevares. Den normale opdateringsplan, tre-timersgrænsen, GoatCounter og kontaktfeltet ændres ikke.

Validering: 106 regressionstests bestået. Alle syv kilder er live-kontrolleret mod de eksisterende arkiver og driftsdata, herunder at ingen eksisterende artikel-ID’er går tabt ved sammenlægning. Resultaterne fra kontrollen fremgår nedenfor. Socialministeriets 403 findes fortsat i den interne diagnostik; pressekanalen giver en fungerende alternativ hentemetode. Der gives ingen garanti for fremtidige udfald hos kilderne.


### Resultater fra live-kontrollen 28. oktober 2026

Antallene er arkivposter for den enkelte kilde før den fælles visnings dubletkontrol. Gennemgangen bruger det eksisterende arkiv som grundlag; ingen af dets artikel-ID’er er fjernet.

| Kilde | Før | Efter sammenlægning | Offentlig bemærkning i kontrollen |
| --- | ---: | ---: | --- |
| Erhvervsministeriet | 27 | 28 | Ingen |
| Sundheds- og Kirkeministeriet | 59 | 70 | Ingen |
| Socialministeriet | 34 | 36 | Ingen |
| Patent- og Varemærkestyrelsen | 24 | 24 | Ingen |
| Anklagemyndigheden | 19 | 19 | Ingen |
| Naturstyrelsen | 44 | 49 | Ingen |
| Miljøstyrelsen | 140 | 146 | Ingen |

Sundheds- og Kirkeministeriets årsarkiv oplyste 68 resultater. Den dybere kontrol genkendte samlet 80 kandidater fra API, HTML og RSS, uden hentefejl; tidligere gemte poster, der ikke længere findes i oversigten, bevares også. De lette kontroller af de øvrige kilder var uden offentlige bemærkninger. En intern adgangsfejl fra sm.dk er fortsat dokumenteret og erstattes ikke af en påstand om, at hjemmesiden virker.


## Nyt i version 7.5.4

- Banedanmarks egen pressekanal hos Via Ritzau (publisher 13562702) supplerer nu den eksisterende nyhedsoversigt på bane.dk. Den hentes ved hver kørsel gennem den allerede understøttede officielle presse-API.
- Et svar indeholder op til 100 poster, så det nuværende pressearkiv kan kontrolleres med ét API-kald. Kun allerede publicerede artikler fra 2026 eller senere indgår, med API'ets officielle dato, titel og beskrivelse.
- Banedanmarks hjemmeside og nyheder uden for Via Ritzau kontrolleres fortsat. Den nye indgang erstatter ikke bane.dk.
- Eksisterende artikler bevares. Ved genkendte genpubliceringer bevares deres artikel-ID, oprindelige dato og første registrering; kildelinket kan blive det fungerende Via Ritzau-link. Adskilte udgivelser bevares som hidtil.
- Der skjules ingen reel kildefejl: Hvis bane.dk er utilgængelig, og Via Ritzau kun leverer en del af den forventede dækning, bliver bemærkningen stående. Fejlen hos Banedanmark kan ikke repareres med en ændring i Ministerienyt.

Kontrol 21. oktober 2026: Banedanmarks hjemmeside og nyhedsoversigt kunne ikke hentes (forbindelsestimeout/HTTP 503). Den officielle Via Ritzau-kanal svarede og indeholdt 47 pressemeddelelser fra 2026. Siden havde i forvejen 58 Banedanmark-artikler. Efter sammenlægning med den supplerende kanal er der 80 arkivposter: 22 tilføjes, og alle 58 eksisterende artikel-ID’er, oprindelige datoer og tidspunkter for første registrering er bevaret.

Validering: 98 regressionstests bestået. En simuleret fejl på bane.dk kontrollerer, at API-stof hentes, at hjemmesiden fortsat forsøges, at den reelle dækningstab-bemærkning bevares, og at genpubliceringer ikke mister tidligere artikelidentitet.

Officiel pressekanal: [Banedanmark hos Via Ritzau](https://via.ritzau.dk/nyhedsrum/13562702/banedanmark).


## Rettet i version 7.5.3

- Forsknings-, Uddannelses- og Digitaliseringsministeriets officielle nyheds-, presse- og årsarkiver hentes fra **fudm.dk**. De tidligere indgange på ufm.dk viderestiller nu til forsiden og gav kun fire kandidater mod tidligere 485.
- Det tidligere Digitaliseringsministeriets supplerende arkiv bevares.
- Alle 28 eksisterende UFM-artikelstier er genfundet i det officielle sitemap på fudm.dk. Deres links opdateres automatisk ved indlæsning af arkivet. Alle 32 artikler fra kilden, herunder fire fra digmin.dk, bevares med titel, dato, beskrivelse, artikel-ID og tidspunkt for første registrering.
- De to domæner deler intern URL-identitet. Tidligere browsermarkeringer genkendes, så domæneskiftet ikke giver dubletter eller får gamle artikler til at fremstå som nyopdagede.
- Tre datobemærkninger i den fulde kontrol stammede fra gamle artikler i årsarkiverne 2020–2022. Som ved sitemap-discovery frasorteres nu også HTML-kandidater med et eksplicit arkivår før 2026 inden artikelhentning. Et URL-år bruges ikke til at opfinde en publiceringsdato, og kontrollen af aktuelle artiklers datoer fortsætter.
- Opdateringsplanen fra 7.5.2 fortsætter uændret.

Validering: 97 regressionstests bestået, herunder domæneskift, bevarede artikeldata, tidligere læsemarkeringer og dubletkontrol.

Live-kontrol 8. oktober 2026: fuld audit genkendte 486 kandidater og alle 32 eksisterende artikler, uden hentefejl, uventede viderestillinger eller offentlige bemærkninger. Samlet arkiv for kilden: 32 artikler.

Officielle indgange: [nyheder](https://fudm.dk/aktuelt/nyheder/), [pressemeddelelser](https://fudm.dk/aktuelt/pressemeddelelser/) og [sitemap](https://fudm.dk/sitemap.xml).


## Nyt i version 7.5.2

- Lette friskhedstjek planlægges hvert 30. minut kl. 06–22, på minut 17 og 47, i dansk tid. Sidste daglige tjek er kl. 22.47.
- Et ekstra let tjek køres kl. 00.17, den daglige dybere kontrol kl. 03.17 og den månedlige fulde audit fortsat kl. 04.23 den første dag i måneden.
- Begge visninger opdateres ved hver gennemført kørsel. Statusberegningen følger den nye plan; en driftsbemærkning vises fortsat tidligst efter tre timer og mindst to udeblevne planlagte tjek.
- Kildernes cache, crawlbegrænsninger og bevaring af arkivet fortsætter. En igangværende kørsel afbrydes ikke af næste planlagte forsøg.
- GitHub Actions kan forsinke eller udelade planlagte kørsler. Flere forsøg giver flere muligheder for opdatering, men er ikke en garanti for en udgivelse hver halve time.

Kontrol 7. oktober 2026: den eksisterende plan var hver time i dagtimerne, men de seneste døgn havde langt færre gennemførte kørsler. En planlagt kørsel stod også i `waiting`, før nogen trin var startet. Den offentlige status viser ikke en entydig årsag til denne ventetid. Den nye plan skal derfor vurderes ud fra de faktiske kørsler efter upload.

Validering: 95 regressionstests bestået. Genereret JavaScript er syntakskontrolleret for begge visninger, og syv tidsplansscenarier er kontrolleret mod danske klokkeslæt, herunder skift til vinter- og sommertid.

## Version 7.5.1

Version 7.5.1 retter en misvisende kildebemærkning og forbereder den officielt annoncerede sammenlægning af DMI og Klimadatastyrelsen.

## Rettet og forberedt i version 7.5.1

- **Medarbejder- og Kompetencestyrelsen:** Det officielle `<time class="area-content__date-time" datetime="…">` understøttes som publiceringsdato. Tre tidligere afviste artikler er fra 2025 og frasorteres nu korrekt som ældre end arkivets begyndelse. Der anvendes ingen datoer fra rubrik eller brødtekst.
- Live-kontrol 2. oktober 2026: 80 kandidater, alle 63 eksisterende 2026-artikler genkendt, 17 artikler fra 2025 frasorteret, ingen hentefejl eller datobemærkninger.
- **DMI og Klimadatastyrelsen:** Den fælles kilde **DMI, Kort og Grunddata** aktiveres ved første sideopbygning den 1. december 2026 eller senere, efter dansk dato. Indtil da er kilderne separate.
- Begge officielle arkiver crawles fortsat med hver sin cache og fejlkontrol. Sammenlægningen ændrer kun den offentlige kildeliste og filtreringen; den sletter eller omskriver ikke det gemte artikelarkiv.
- Kilde- og favoritfiltre samles under den nye myndighed. Gamle lokale favoritvalg og delte links med DMI eller Klimadatastyrelsen oversættes automatisk.
- Historiske kort og RSS-poster bevarer deres oprindelige afsender. Nye artikler fra 1. december mærkes med den fælles myndighed. Artikel-ID'er, links, datoer og markering af allerede sete artikler bevares.
- Kildelisten viser fra sammenlægningen 78 myndigheder i stedet for 79; interne driftsdata har fortsat 79 crawlindgange. En reel bemærkning fra et af arkiverne vises fortsat med den berørte indgangs navn.
- Den fælles GoatCounter-tæller, teksten “Unikke besøg seneste 30 dage” og om- og kontaktfeltet er bevaret.

Validering: 95 regressionstests bestået; fuld live-kontrol af Medarbejder- og Kompetencestyrelsen samt JavaScript/DOM-kontrol af kildefilter, gamle lokale favoritter, delte links og indlæsning af historiske årsarkiver. DMI og Klimadatastyrelsen har tilsammen 52 viste historier efter dubletkontrol; alle er bevaret i den samlede filtrering.

Officiel beslutning: [Klima-, Energi- og Forsyningsministeriet, 1. september 2026](https://www.kefm.dk/aktuelt/nyheder/2026/sep/dmi-og-klimadatastyrelsen-sammenlaegges-til-ny-styrelse). Den permanente nyhedsstruktur for den nye myndighed bør kontrolleres efter ikrafttrædelsen; indtil da er begge nuværende indgange sikkerhedsnettet.

## Version 7.5

Version 7.5 tilføjer en diskret præsentation af projektet og en direkte kontaktmulighed uden at gøre forsiden tungere.

## Nyt i version 7.5

- Footeren har fået linket **Om siden og kontakt**. På mobil vises den korte tekst **Om**, så footeren fortsat holder sig kompakt.
- Linket åbner et tilgængeligt dialogfelt, der kan lukkes med knappen **Luk**, Escape-tasten eller et klik uden for feltet.
- Teksten forklarer, at Ministerienyt og Styrelsesnyt er et uafhængigt og uofficielt hobbyprojekt, som er udviklet og drives af Jakob Flintegaard Rud.
- Brugere kan kontakte Jakob på det klikbare mail-link `jakob@rud.net`, hvis de finder en fejl, savner en myndighed eller har forslag.
- Løsningen bruger ingen kontaktformular, database eller ekstra sporing og gemmer derfor ingen kontaktoplysninger på siden.

Versionen indeholder samtidig alle rettelser fra 7.4.4.

## Rettet i version 7.4.4

- VIVEs API prøves straks igen, hvis første svar indeholder en tom dataliste. Live-kontrollen efter fejlen gav igen alle 72 kandidater.
- Hvis også genforsøget giver nul kandidater, gemmes afvigelsen i den interne diagnostik. En offentlig bemærkning vises først, hvis næste planlagte kørsel gentager nulresultatet.
- Arkivet bevares uændret under fejlen, så et tomt API-svar hverken sletter eller skjuler de 72 eksisterende VIVE-poster.

Versionen indeholder samtidig alle rettelser fra 7.4.3.

## Rettet i version 7.4.3

- En enkelt total timeout vises ikke straks som en offentlig kildebemærkning. Fejlen gemmes fortsat i den interne diagnostik, arkivet bevares, og bemærkningen bliver synlig, hvis næste kørsel også fejler.
- En delvis timeout vises ikke offentligt, når en alternativ metode, eksempelvis sitemap, leverer mindst 75 % af kildens normale kandidatniveau.
- PETs forside-timeout bliver derfor intern, fordi det fungerende sitemap fortsat fandt alle 8 kandidater. Rigspolitiets enkelte nattetimeout bliver intern, mens de 13 eksisterende arkivposter bevares.
- Den eksisterende alarm efter tre sammenhængende tekniske fejl er uændret.

Versionen indeholder samtidig alle rettelser og ydelsesforbedringer fra 7.4.2, 7.4.1 og 7.4.

## Rettet i version 7.4.2

- It-tilsynets dynamiske API prøver nu automatisk igen, hvis sidens `page.id` midlertidigt mangler. Første svar kan dermed være ufuldstændigt uden at udløse en misvisende offentlig bemærkning.
- `page.id` kan desuden findes, selv hvis Next.js flytter sideobjektet til en anden placering i sit JSON-træ.
- Hvis en myndighed reelt flytter sin side væk fra Next.js, behandles et manglende `page.id` som et kontrolleret skift til HTML, RSS eller sitemap i stedet for som en API-fejl.
- Hvis alle hentemetoder fejler, slår den eksisterende selvtest fortsat ud; robustheden skjuler derfor ikke en reel total kildefejl.

## Rettet i version 7.4.1

- Driftsbemærkningen om manglende opdateringer kan først vises, når siden ikke er opdateret i mindst **tre timer**. Kravet om mindst to udeblevne planlagte kørsler er bevaret.
- Styrelsen for Samfundssikkerhed får 60 sekunders svartid på sine listesider. Hvis en senere arkivside fortsat får en enkelt timeout, efter at nyhedsforsiden er hentet korrekt, bevares det eksisterende arkiv uden en offentlig kildebemærkning.
- En fejl på selve SAMSIKs nyhedsforside vil fortsat blive vist. Rettelsen skjuler derfor ikke en reel kildenedlukning.

## Nyt i version 7.4

- Kun de **200 nyeste kort** ligger i den første HTML. Når JavaScript er startet, ligger kun den aktuelle side på 15 kort i DOM'en.
- Resten af arkivet udgives som kompakte årsarkiver, fx `archive/2026.json`, og hentes først, når brugeren søger, filtrerer eller bladrer forbi de 200 nyeste.
- Søgning, **Mine emner**, kildefilter, favoritter, perioder og delbare visninger arbejder fortsat på hele arkivet. Den nye leveringsform ændrer ikke søgeresultaterne.
- Et nyt årsfilter viser kun år, der faktisk indeholder artikler. **2027 vises derfor ikke endnu**, men oprettes og bliver synligt automatisk efter den første artikel fra 2027.
- Kilder med årstal i arkivadressen ruller automatisk videre, når et nyt kalenderår begynder. Crawleren kontakter ikke fremtidige årsarkiver på forhånd.
- Med det medfølgende arkiv faldt Styrelsesnyts genererede HTML fra ca. **3,00 MB til 0,47 MB** (84 %), mens Ministerienyt faldt fra ca. **1,23 MB til 0,46 MB** (63 %). De ældre data ligger i separate filer og belaster ikke den første sidevisning.

## Nyt i version 7.3

- Forbrugerombudsmanden, Dansk Sprognævn, VIVE, Folketingets Ombudsmand og Rigsrevisionen er tilføjet. Styrelsesnyt har nu **79 aktive kilder**.
- Forbrugerombudsmanden og VIVE bruger deres officielle data-API'er, så nye poster kan opdages i de almindelige timekørsler. De kontrollerede 2026-arkiver gav henholdsvis 55 og 68 poster pr. 18. september 2026.
- Dansk Sprognævns sekventielle nyhedsarkiv gav 12 poster fra 2026 uden bemærkninger. Folketingets Ombudsmands årsarkiv gav 16, og Rigsrevisionens officielle GoBasic-arkiv gav 72.
- Kildelistens kolonne **Ministerområde** hedder nu **Tilhørsforhold**, så Folketingets Ombudsmand og Rigsrevisionen kan vises korrekt under Folketinget.
- Råd er fortsat ikke medtaget.

## Rettet i version 7.2.2

- DMI bruger kun det officielle nyhedsarkiv som indgang, venter tre sekunder mellem listesiderne og har længere svartid. Hvis en senere arkivside alligevel afvises, bevares den hentede forside og det eksisterende arkiv, mens hændelsen registreres i den interne diagnostik frem for som en offentlig kildebemærkning. En fejl på selve indgangssiden vises fortsat.
- Færdselsstyrelsens sikre `data-date`-felt læses nu også på selve artikelsiden. Tre hidtil afviste 2026-artikler kan dermed optages, mens datoer fra brødteksten fortsat ikke bruges.
- Forsvarets Efterretningstjeneste, Forsvarsministeriets Materiel- og Indkøbsstyrelse og Beredskabsstyrelsen bruger afgrænsede svar fra deres officielle ListPage-API. Disse svar markeres nu korrekt som begrænsede og sammenlignes derfor ikke med ældre, fulde kandidatantal.
- Ministerienyts 22 kilder havde ingen synlige bemærkninger ved kontrollen af den offentliggjorte 7.2.1. Rettelserne er derfor afgrænset til Styrelsesnyt.

## Rettet i version 7.2.1

- Forsvarsministeriets Materiel- og Indkøbsstyrelse bruger nu de 30 poster, som myndighedens egen side angiver. Live-kontrollen gav 30 kandidater uden fejl.
- Beredskabsstyrelsen henter de seneste 50 poster i stedet for det tunge kald med 500. Live-kontrollen gav 48 aktuelle kandidater uden fejl.
- ListPage-kilder bruger fremover sidens eget officielle `itemCount`, medmindre kilden har en særlig grænse. Hvis et stort kald fejler, prøver crawleren automatisk igen med 50 poster.
- Et vellykket reduceret genforsøg registreres som en normal, teknisk vellykket hentning og giver derfor ikke en misvisende bemærkning i kildelisten.

## Nyt i version 7.2

- **Mine emner** gemmer op til 20 kommaadskilte emner i browseren. Emnerne deles lokalt mellem Ministerienyt og Styrelsesnyt og kan aktiveres som et selvstændigt filter.
- En aktiveret emnevisning kan deles via **Del visning**; emnerne følger med i URL'en uden at ændre modtagerens øvrige lokale valg.
- **Kilder og dækning** viser nu kildens observerede indholdstyper, fx nyheder, pressemeddelelser, taler, rapporter og debatindlæg.
- Den interne `diagnostics.html` har fået en kvalitetsscore og fremhæver kilder, der bør kontrolleres. Vurderingen omfatter tekniske fejl, pludselige fald i kandidatantal, høj frasortering, usædvanlig stilhed og mulige brud mellem rubrik, manchet og link.
- Hver kilde lærer gradvist sit normale kandidatniveau. Den forventede publicering pr. 30 dage beregnes ud fra kildens seneste 90 dage, så naturligt lavfrekvente kilder ikke sammenlignes med meget aktive kilder.
- Sammenhængstjekket er diagnostisk og fjerner ikke automatisk artikler. Banedanmark er sat til særskilt følsom kontrol, fordi kilden tidligere har blandet rubrik og manchet.

## Rettet i version 7.1.4

- Forsvaret/Forsvarskommandoen bruger nu det officielle ListPage-endpoints normale grænse på 50 poster i stedet for at bede om 500. Det fjerner timeout-bemærkningen, mens det eksisterende arkiv bevares.
- Dansk Dekommissionerings datobaserede artikelstier genkendes nu korrekt. Den kontrollerede 2026-oversigt giver 8 nyheder, og sitenavnet fjernes fra slutningen af rubrikkerne.
- Skatteankestyrelsen, Havarikommissionen og Styrelsen for Undervisning og Kvalitet er fjernet, fordi de ikke har egentlige nyhedsarkiver. Styrelsesnyt har nu **74 aktive kilder**.

## Rettet i version 7.1.3

- Erhvervsstyrelsen har nu et verificeret grundarkiv med alle 32 nyheder, som myndighedens officielle nyhedsoversigt viser for 2026 pr. 14. september 2026.
- Den officielle levende nyhedsliste forsøges fortsat som løbende supplement. Hvis ERSTs Cloudflare-beskyttelse afviser GitHub Actions med den kendte 403-fejl, bevares grundarkivet, og den forventede afvisning vises ikke længere som en kildefejl.
- Erhvervsstyrelsens officielle Via Ritzau-presserum bruges fortsat som supplement. Den kontrollerede kørsel giver derfor 33 ERST-poster i alt: 32 nyheder fra ERST og én supplerende pressemeddelelse fra Via Ritzau.
- ERST får en målrettet engangsgenopbygning ved første kørsel med version 7.1.3. KST og Banedanmark er uændrede.

## Rettet i version 7.1.2

- Konkurrence- og Forbrugerstyrelsen henter 2026-pressemeddelelser fra myndighedens officielle sitemap. Det indeholder 30 poster pr. 10. september 2026 og undgår den tidligere fejlagtige sidesøgning.
- Banedanmarks daglige arkivkontrol bruger den officielle `?take=100`-visning. Den indeholder 41 nyheder og pressemeddelelser fra 2026 pr. 10. september 2026; den lette timekørsel bruger fortsat kun den korte oversigt.
- Erhvervsstyrelsens officielle, paginerede nyhedsliste er igen hovedkilden. Via Ritzau stopper ikke længere crawl efter den ene pressemeddelelse, men bruges kun som supplement.
- De tre kilder får en målrettet engangsgenopbygning ved første kørsel med version 7.1.2.

## Nyt i version 7.1.1

- Periodevalgene står nu i rækkefølgen **Alle**, **I dag**, **3 dage**, **7 dage** og **30 dage** på begge hovedsider.
- Styrelsesnyts fire aktuelle bemærkninger og samtlige kilder med under 10 artikler i 2026 er kontrolleret særskilt.
- Finanstilsynet, Naturstyrelsen og Miljøstyrelsen bruger nu sikrere arkivdata og finder henholdsvis 45, 38 og 118 kontrollerede 2026-poster uden de tidligere bemærkninger.
- Banedanmark medtager både pressemeddelelser og **Nyt fra Banedanmark** og læser datoen fra det officielle listekort. Styrelsen for Patientklagers listekort leverer tilsvarende den sikre dato.
- Den første kørsel foretager en engangsdybdekontrol af de berørte kilder, så blandt andre Konkurrence- og Forbrugerstyrelsen, Anklagemyndigheden, CPR, Energistyrelsen og PET ikke starter med et ufuldstændigt 2026-arkiv.
- Administrations- og Servicestyrelsen er fjernet efter manuel kontrol, fordi myndigheden ikke har et egentligt nyhedsarkiv. Styrelsesnyt har derfor **77 aktive kilder**.

## Nyt i version 7.1

- Periodefilteret på både Ministerienyt og Styrelsesnyt har nu valgene **I dag**, **3 dage**, **7 dage**, **30 dage** og **Alle**.
- **I dag** følger kalenderdatoen i dansk tid. De øvrige periodevalg bruger samme løbende dagsfilter som hidtil.
- De nye periodevalg kan deles via **Del visning** og gendannes fra URL'en.
- DST og DMI følger nu pagineringen sekventielt, så direkte spring til sidste arkivside ikke bruger sidebudgettet. DMI's afsluttende punktum i datolinjen accepteres sikkert.
- Spillemyndigheden bruger det aktuelle officielle Next.js-indeks og kildens kanoniske værtsnavn.

## Rettet i version 7.0.3

- Styrelsesnyt understøtter officielle GoBasic-lister, Forsvarsministeriets ListPage-endpoint, Skatteforvaltningens Next.js-søge-API og Drupal JSON:API. Det reparerer en lang række kilder, der tidligere stod med `0`, selv om de havde offentliggjort nyheder i 2026.
- Officielle sitemaps er aktiveret selektivt på årssikre kilder, og synlige datolinjer efter artikeloverskriften læses kun på de konkret kontrollerede websites.
- Ruterne hos blandt andre Danmarks Statistik, Rigspolitiet, PET, STAR, Vejdirektoratet, Motorstyrelsen, Toldstyrelsen, Hjemmeværnet og Styrelsen for Patientsikkerhed er opdateret.
- Navigationssider hos blandt andre Politiklagemyndigheden, TET, Finanstilsynet, Lægemiddelstyrelsen og Slots- og Kulturstyrelsen frasorteres, så de ikke giver misvisende bemærkninger om manglende dato.
- Regeringen.dk genopbygges, så generelle organisationsmetadata ikke vises som artikelbeskrivelse, og den manglende sikre publiceringsdato kan læses fra artikelheaderen.
- Fuld audit stopper på kilder med lange arkiver, når en kontrolleret listeside er kommet forbi 1. januar 2026. Det fjerner misvisende bemærkninger om sidegrænsen uden at forkorte 2026-dækningen.
- Rettelserne fra 7.0.2 er med: Banedanmark genopbygges fra artikelsiderne, og en fungerende kilde med nul artikler viser kun `0` uden en særskilt bemærkning.

## Rettet i version 7.0.2

- Banedanmarks gemte fejlkombination af rubrik, link og manchet ryddes med en målrettet engangsgenopbygning. Fremover kontrolleres alle tre felter på selve artikelsiden.
- En teknisk fungerende kilde med nul arkiverede artikler viser blot `0` i kolonnen **Artikler**. Nul artikler udløser ikke længere teksten “Ingen artikler fundet fra kilden”. Reelle tekniske fejl og datakvalitetsproblemer vises fortsat som bemærkninger.

## Rettet i version 7.0.1

- Konkurrence- og Forbrugerstyrelsens nedlagte `/pressemeddelelser/`-indgang er erstattet af de aktuelle officielle presse- og arkivsider.
- Ankestyrelsens nye `/nyhedsarkiv` indlæses via hjemmesidens officielle GoBasic-læse-API, fordi artikellisten ikke findes i den første HTML-respons.
- Danmarks Domstoles aktuelle arkiv hentes fra det officielle Umbraco-origin, når det offentlige CDN afviser GitHub Actions. Artikellinks vises fortsat på `www.domstol.dk`.
- Erhvervsstyrelsen og Sundhedsstyrelsen bruger deres egne sider som hovedkilde og deres officielle Via Ritzau-presserum som reserve, hvis GitHub Actions mødes af henholdsvis 403 eller 429.
- Rigsarkivets komplette linkkort afgrænses nu enkeltvis, og det fejlbehæftede autoopdagede feed er koblet fra. Artikelrubrik og dato kontrolleres på hver artikelside, og den første kørsel genopbygger kun Rigsarkivets del af arkivet.
- Rigspolitiet og de øvrige ruter, der blev opdateret i den oprindelige 7.0.1-pakke, er fortsat bevaret og regressionstestet.

## Nyt i version 7.0

- **Ministerienyt** og **Styrelsesnyt** kan vælges ved siden af hinanden i topbjælken.
- Styrelsesnyt udgives på `/styrelsesnyt/` med eget arkiv, RSS-feed, status, diagnostik og PWA-filer.
- Styrelsesnyt har søgning, kildefilter, **Mine myndigheder**, **Kun nye**, perioder på 7 og 30 dage, delbar visning, kopiering af links og trinvis indlæsning.
- Brugerens læste artikler og valgte myndigheder gemmes separat fra Ministerienyt.
- Samme historie fra flere myndigheder samles i ét kort på Styrelsesnyt. En historie kan stadig fremgå én gang på både Ministerienyt og Styrelsesnyt, fordi siderne er selvstændige.
- De aktive kilder vises med tilhørsforhold under **Kilder og dækning**.
- Rigspolitiets kilde er begrænset til centrale nyheder; lokale døgnrapporter medtages ikke.
- Delte officielle arkiver filtreres på udgiver, så SIRI og Udlændingestyrelsen ikke overtager hinandens artikler.
- Timekørslerne besøger højst to aktive listesider pr. myndighed. Den daglige dybe kontrol går højst 12 sider tilbage. Det holder belastningen af de officielle hjemmesider nede.

Version 7.0 indeholder også rettelsen fra 6.3.1, hvor Kulturministeriets synlige artikelmanchet prioriteres over en generel organisationstekst.

## De to hovedsider

| Side | URL | Kilder | Lokale valg | Datafiler |
| --- | --- | ---: | --- | --- |
| Ministerienyt | repositoryets Pages-forside | 22 | Mine ministerier | `archive.json`, `health.json` m.fl. |
| Styrelsesnyt | `/styrelsesnyt/` | 79 | Mine myndigheder | `agency_archive.json`, `agency_health.json` m.fl. |

De to crawlerkørsler bruger samme gennemprøvede program, men forskellige konfigurationer og arkiver.

## Drift

Workflowet kører i dansk tid hver halve time kl. 06.17–22.47 samt kl. 00.17 og 03.17. De almindelige kørsler og kørslen efter en upload er lette friskhedstjek; kl. 03.17 foretages en dybere kontrol. Den første dag i hver måned køres en fuld audit kl. 04.23.

Siden viser kun en diskret driftsbemærkning under **Kilder og dækning**, når der er gået mindst tre timer siden seneste opdatering, og mindst to planlagte kørsler ser ud til at være udeblevet. Der gives desuden 20 minutters afslutningstid til hver planlagt kørsel.

Workflowet sender ikke selv e-mails eller opretter issues. GitHubs egne Actions-mails styres under **Settings → Notifications → System → Actions** på GitHub.

## Vedvarende filer

GitHub Actions opretter og vedligeholder de genererede `agency_*`-filer efter første vellykkede kørsel. De skal ligge i repositoryet, når de først er oprettet, men de skal ikke uploades manuelt ved denne opgradering.

`archive.json` og `agency_archive.json` bevarer fundne artikler, selv hvis de senere forsvinder fra en officiel forside eller et feed. Diagnostikfilerne ligger kun i repositoryet; de vises ikke som topadvarsler på siderne.

Ved hver Pages-generering oprettes desuden årsopdelte, offentlige læsefiler under `site/archive/` og `site/styrelsesnyt/archive/`. De er en del af Pages-artefaktet og skal ikke uploades eller vedligeholdes manuelt.

## Manuel fuld audit

1. Gå til **Actions → Opdater Ministerienyt og Styrelsesnyt**.
2. Vælg **Run workflow**.
3. Markér **Gennemtving fuld kontrol af alle 2026-arkiver og sitemaps**.
4. Start kørslen.

Se [TRIN-FOR-TRIN.md](TRIN-FOR-TRIN.md) for den præcise opdatering.
