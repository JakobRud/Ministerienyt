# Opdatér til 8.0.8 fra 8.0.6 eller 8.0.7

Pak ZIP-filen ud. Versionen indeholder seks ændrede eller nye filer:

- Læg `ministerier_nyheder.py`, `regression_tests.py`, `article_text_repairs.json`, `README.md` og `TRIN-FOR-TRIN.md` i roden af GitHub-repositoriet.
- Erstat `.github/workflows/pages.yml` på dens eksisterende sti. Hvis din filhåndtering skjuler mappen `.github`, kan du åbne [den eksisterende workflowfil](https://github.com/JakobRud/Ministerienyt/blob/main/.github/workflows/pages.yml), vælge **Edit** og indsætte hele indholdet fra pakkens `pages.yml`. Workflowfilen må ikke ligge i roden.
- Saml om muligt ændringerne i samme commit til `main`. Kontrollér derefter [Actions](https://github.com/JakobRud/Ministerienyt/actions): `check`, `build` og `deploy` skal blive grønne, og begge visninger skal vise **v8.0.8**.

Programmet retter de berørte arkivtekster ved første vellykkede opdatering. Upload ikke arkivfiler. Kildelister, tokens og cron-job.org-opsætningen skal heller ikke ændres.
