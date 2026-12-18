---
title: Eine Version releasen
description: Ein CalVer-Release erzeugen, das digest-gebundene Images und ein Release-Manifest veröffentlicht.
docId: DOC-P038
audience: [ops, dev]
diataxis: how-to
contentRevision: 5
reviewedRevision: 5
verifiedAgainst: 79ca0c235cd333c3ac2ab5616d42a9b958d8afdd
reviewer: Claude Code (Prüfung durch Björn Schotte offen)
---

LeonAid-Versionen folgen CalVer. Ein Release heißt `vYYYY.M.N`: Jahr und Monat
in UTC, der Monat ohne führende Null, und `N` zählt die Releases des Monats,
beginnend bei 1. Ein Fix-Release heißt `vYYYY.M.N.P` und baut auf genau einem
Release auf. Tags sind annotiert und werden nie verschoben, gelöscht oder
wiederverwendet.

## Release von main

1. Alles für das Release nach `main` mergen, lokal aktualisieren und warten,
   bis die CI auf dem letzten Commit grün ist.
2. `./leonaid release --dry-run` ausführen. Es zeigt die nächste Version und
   die Notizen, gruppiert nach den Conventional Commits seit dem letzten
   Release.
3. `./leonaid release` ausführen. Es prüft einen sauberen Arbeitsbaum,
   `HEAD` gleich `origin/main`, grüne CI mit erfolgreichem Check `CI gate`
   auf `HEAD`, kein offenes `security-remediation`-Issue und eine
   `gh`-Anmeldung und pusht dann den Tag.
4. Der Tag startet den Workflow `Release`. Er baut nichts. Der Build-Job der
   CI hat jedes der sieben LeonAid-Images als
   `ghcr.io/<owner>/leonaid/<name>:inputs-<hash>` auf `main` gepusht, und
   die CI hat diese auf `main` getestet. Der Hash umfasst nur die
   committeten Dateien, die der Build dieses Images liest (Dockerfile,
   kopierte Quellen, Lockfiles), und das Build-Verfahren (Bake-Datei,
   Build-Skripte, Build-Job der CI). Ein Image, das ein Commit nicht
   berührt, behält also Tag und Digest, und ein Upgrade lässt seinen Dienst
   weiterlaufen. Nur Builds auf `main` pushen `inputs-<hash>`; ein
   Pull-Request pusht `branch-inputs-<hash>` für seine eigenen Tests. Der
   Preis: `main` baut die Images, die ein Merge geändert hat, noch einmal
   (aus dem Layer-Cache). Ein Tag allein beweist nichts, denn auch Builds
   von Pull-Requests dürfen Images pushen. Darum signiert der CI-Job
   `attest` nach jedem Build auf `main` eine GitHub-Artefakt-Attestierung
   für die gebauten Images. Sie nennt Image, Digest und Input-Key, und nur
   ein Lauf von `ci.yml` auf `refs/heads/main` kann sie signieren. Der
   Workflow verlangt zuerst noch einmal das erfolgreiche `CI gate` des
   getaggten Commits. Dann prüft er die Attestierung jedes Digests
   (`gh attestation verify`) und verweigert das ganze Release, wenn eine
   fehlt. Nicht gemergter Code kann also nie ein Image unterbringen, das ein
   Release befördert, auch nicht unter dem richtigen Tag. Dann muss das
   volle Vulnerability-Gate auf genau diesen
   Digests bestanden sein: Der Workflow übernimmt den Scan-Nachweis des
   Pre-Release `edge`, wenn er denselben Commit-Inhalt und dieselben Digests
   nennt, bestanden hat und höchstens 24 Stunden alt ist (die
   Job-Zusammenfassung meldet "reusing the edge scan record"); sonst scannt
   er die Images selbst, was etwa drei Minuten länger dauert. Der Workflow
   taggt jedes als `<name>:<version>` mit
   demselben Digest, liest jeden Tag zurück und veröffentlicht das
   GitHub-Release mit vier Dateien:
   - `release-images.env`: Version, Commit und die sieben Image-Referenzen mit
     Tag und Digest (`./leonaid upgrade` schreibt sie nur mit Digest in die
     Umgebungsdatei);
   - `release-manifest.json`: das Release-Manifest für Produktion;
   - `release-manifest-cms.json`: das Manifest für Installationen mit
     Kampagnenseiten;
   - `SHA256SUMS` für diese drei Dateien;
   - `vulnerability-scan.json`: der Nachweis des vollen Scans, auf dem das
     Release beruht (nicht in `SHA256SUMS`; `./leonaid upgrade` liest ihn
     nicht).

Fehlt ein Image des Commits, hält der Workflow an, bevor er etwas taggt
("main's Build job has not pushed images for <commit>"): auf den CI-Lauf des
Commits warten oder ihn erneut starten. Er hält auch an, wenn einem Image die
Attestierung des Build-Jobs von `main` fehlt ("refusing images that main's
Build job did not attest"): Der nächste CI-Lauf auf `main` (ein Push, der
nächtliche Lauf oder `gh workflow run ci.yml --ref main`) baut ein solches
Image neu und attestiert es; danach das Release erneut starten. Einen
Versions-Tag setzt er nie auf einen anderen Digest um.

Um einen Commit vor dem Taggen zu prüfen, den Workflow von Hand mit
`gh workflow run release.yml --ref main -f dry-run=true` starten. Er löst die
Images des Commits auf, baut die Release-Dateien und zeigt sie in der
Job-Zusammenfassung; er taggt und veröffentlicht nichts.

## Edge-Kanal

Jeder Push auf `main` veröffentlicht zusätzlich das GitHub-Pre-Release `edge`
für Staging, etwa zwei Minuten nach dem Push: direkt nach dem Build-Job der
CI, bevor die übrigen Prüfungen fertig sind. Edge ist eine Frühwarnung, kein
geprüfter Build; ein roter Check auf `main` bleibt im CI-Lauf und im
Watchdog-Issue sichtbar, und ein Release verlangt weiterhin das grüne
`CI gate` seines Commits. Edge hat dieselben vier Dateien wie ein Release,
mit der Version `edge-<kurzer Commit>` und Images mit dem Tag `main`, per
Digest gebunden, und einige Minuten später `vulnerability-scan.json`, sobald
das Vulnerability-Gate des Pushs fertig ist. Edge wartet auf die
Attestierung der Images, die der Push gebaut hat, und veröffentlicht wie ein
Release nur Images, die der Build-Job von `main` attestiert hat. Es wandert mit jedem Push und ist
nie das neueste Release. Produktion installiert nur CalVer-Releases.

## Fix-Release

1. Den Fix zuerst per Pull Request auf `main` bringen.
2. Den Release-Branch einmalig vom Tag anlegen:
   `git switch -c release/2026.11.1 v2026.11.1`.
3. Den Fix mit `git cherry-pick -x <commit>` übernehmen und den Branch pushen.
4. Die CI für den Branch mit `gh workflow run ci.yml --ref
   release/2026.11.1` starten und warten, bis sie grün ist. Achtung: Der
   Release-Workflow befördert nur Images, die der Build-Job von `main`
   gebaut und attestiert hat. Ein Lauf auf dem Branch pusht kein
   `inputs-<hash>` und signiert nichts. Ein Image, dessen Inputs der Fix
   ändert, wird daher verweigert. Ein solcher Fix geht derzeit als
   reguläres Release von `main` hinaus.
5. `./leonaid release` auf dem Branch ausführen. Das Ergebnis ist
   `v2026.11.1.1`. Fix-Releases werden nicht als neuestes GitHub-Release
   markiert.

## Abgebrochenes Release fortsetzen

Gibt es den Tag, aber kein GitHub-Release, `./leonaid release` erneut auf dem
getaggten Commit ausführen. Es pusht den Tag erneut und startet den Workflow
dafür. Einen zweiten Tag legt es nie an. Images, die der abgebrochene Lauf
schon übernommen hat, behalten ihren Digest und werden nicht erneut getaggt.

## Release deployen

Die Zeilen aus `release-images.env` unverändert in die private
Environment-Datei übernehmen und mit `release-manifest.json` bei
[Pilotinstallation deployen](/de/ops/how-to/deploy-pilot/) weitermachen. Eine
laufende Installation bekommt das Release mit einem Befehl,
`./leonaid upgrade`: siehe
[Eine Installation aktualisieren](/de/ops/how-to/upgrade-and-rollback/#eine-installation-aktualisieren).
