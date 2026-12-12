# Tilpas cron-job.org til version 8.1

Hvis cron-job.org allerede er sat op, skal du kun ændre tidsplanen. Tidszone, token, GitHub-adresse og request body er de samme.

Brug to job med samme URL, POST, headers og request body:

| Job | Timer, dansk tid | Minut |
| --- | --- | --- |
| Grundplan (det eksisterende job) | Alle timer | 07 |
| Ekstra opdatering i dagtimerne (nyt job) | 06 til og med 17 | 37 |

Begge kører alle ugens dage i tidszonen `Europe/Copenhagen`. Den sidste halve times start er kl. 17.37; fra kl. 18.07 fortsætter den almindelige timeplan. Slå meddelelser fra på begge job.

GitHub prøver som reserve kl. :17 hele døgnet og desuden kl. :47 i dagtimerne. En reserve venter på en igangværende hentning for samme visning og springer derefter en normalt gennemført opdatering for tidsrummet over.

## 1. Opret en begrænset GitHub-nøgle

Åbn [GitHubs fine-grained tokens](https://github.com/settings/personal-access-tokens/new).

- Navn: `Ministerienyt ekstern opdatering`.
- Resource owner: `JakobRud`.
- Repository access: **Only select repositories → Ministerienyt**.
- Repository permissions: **Actions → Read and write**. Metadata-læseadgang tilføjes automatisk.
- Vælg en udløbsdato, og notér den. Nøglen skal fornyes, når den udløber.

Kopiér nøglen direkte til næste trin. Den skal ikke sættes i repositoryet, workflowfilen, en URL eller denne vejledning og skal ikke sendes i chatten.

## 2. Kopiér den samme GitHub-opsætning til begge job

Brug [cron-job.org](https://cron-job.org/) med indstillingerne i skemaet ovenfor og følgende fælles værdier:

| Felt | Værdi |
| --- | --- |
| Titel | Ministerienyt – ekstern opdatering |
| URL | `https://api.github.com/repos/JakobRud/Ministerienyt/actions/workflows/pages.yml/dispatches` |
| Tidszone | `Europe/Copenhagen` |
| Minutter og timer | Se tabellen ovenfor |
| Dage, måneder og ugedage | Alle |
| Request method | `POST` |
| Notifications | Slå mail og andre beskeder fra |

Tilføj disse headers i jobbets avancerede indstillinger:

| Header | Værdi |
| --- | --- |
| `Authorization` | `Bearer DIN_GITHUB_TOKEN` — erstat med nøglen fra trin 1 |
| `Accept` | `application/vnd.github+json` |
| `Content-Type` | `application/json` |
| `X-GitHub-Api-Version` | `2026-03-10` |

Request body skal være præcis:

```json
{"ref":"main","inputs":{"full_audit":false,"only_if_stale":true}}
```

Ingen HTTP basic authentication er nødvendig. Authorization-headeren bruges i stedet.

## 3. Test én gang

Upload først alle version 8.1-filer, herunder `.github/workflows/pages.yml`. Gem derefter jobbet, og brug tjenestens testfunktion.

GitHub skal svare med en successtatus (200 eller 204). Se derefter [Actions](https://github.com/JakobRud/Ministerienyt/actions): en kørsel med typen **workflow_dispatch** skal dukke op.

- En visning, der allerede er udgivet for tidsrummet med normal kildedækning, springes over.
- Den anden visning kan fortsat hente og udgive. En almindelig manuel **Run workflow** uden “only_if_stale” gennemtvinger begge hentninger.
- Den dybere natlige kontrol og den månedlige fulde kontrol kører særskilt. Fund kommer med næste almindelige udgivelse.

Starttid er ikke udgivelsestid: GitHubs kø og svartiderne hos kilderne kan forsinke den enkelte kørsel.

## Ved fejl

- **401/403:** kontrollér nøglens udløb og at den har Actions-skriveadgang til netop Ministerienyt.
- **404/422:** kontrollér URL, at workflowfilen ligger på den rigtige sti på `main`, og at version 8.1 er uploadet samlet.
- **Succes hos cron-job.org, men gammel side:** åbn GitHub-kørslen og kontrollér `crawl` og `publish`. En vellykket POST betyder kun, at GitHub accepterede udløseren.
- Ved nøglefornyelse ændres kun den private Authorization-header hos cron-job.org. GitHubs reserveplan virker fortsat, hvis den eksterne udløser stopper.

Officiel dokumentation: [GitHub workflow dispatch og nødvendige rettigheder](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event), [cron-job.org: POST og egne headers](https://cron-job.org/en/faq/) og [jobindstillinger](https://docs.cron-job.org/rest-api.html#detailedjob).
