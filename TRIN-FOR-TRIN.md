# Opdatér fra 8.0.4 til 8.0.5

Denne pakke indeholder **kun fire filer**. Alle skal ligge i repositoryets rod:

- `ministerier_nyheder.py`
- `regression_tests.py`
- `README.md`
- `TRIN-FOR-TRIN.md`

1. Pak `Ministerienyt-8.0.5.zip` ud.
2. Åbn [repositoryets rod](https://github.com/JakobRud/Ministerienyt), og vælg **Add file → Upload files**.
3. Upload alle fire filer direkte i roden, og commit dem samlet til `main`. Bevar alle andre filer, især kildelister og artikelarkiver.
4. Kontrollér under **Actions**, at `check`, `build` og `deploy` gennemføres. Begge visninger skal derefter vise **v8.0.5**.

Versionen udvider den automatiske genkontrol til delvise forbindelsesfejl, hvor en reserve stadig leverer nyheder. Der bruges højst tre ekstra kildeforsøg pr. visning og kørsel, og et dårligere genforsøg kan ikke skjule en eksisterende advarsel. Læs README for grænser og testresultater.

Miljøministeriets aktuelle problem var et midlertidigt udfald på hjemmesiden. Den officielle Ritzau-kanal virkede, og hjemmesiden kom op igen under kontrollen. En lignende bemærkning kan fremover forsvinde gennem genkontrollen, når forbindelsen bliver rask. Ved et vedvarende udfald forklarer bemærkningen, at nyheder stadig hentes, og at automatisk kontrol fortsætter. Du behøver normalt ikke indberette et enkeltstående forbindelsesudfald som en kodefejl.

Workflow, token, cron-job.org, myndighedsovervågning og kildelister skal ikke ændres. Der oprettes ingen ny beskedordning, og der sendes ingen e-mails.
