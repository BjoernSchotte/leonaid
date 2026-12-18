---
title: Eine Version releasen
description: Ein CalVer-Release erzeugen, das digest-gebundene Images und ein Release-Manifest veröffentlicht.
docId: DOC-P038
audience: [ops, dev]
diataxis: how-to
contentRevision: 1
reviewedRevision: 1
verifiedAgainst: 86b4e396de4569cbc7dbd03cdb2153a8698bb0d1
reviewer: Björn Schotte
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
   `HEAD` gleich `origin/main`, grüne CI und eine `gh`-Anmeldung und pusht
   dann den Tag.
4. Der Tag startet den Workflow `Release`. Er baut nichts. Der Build-Job der
   CI hat die sieben LeonAid-Images des Inhalts des getaggten Commits als
   `ghcr.io/<owner>/leonaid/<name>:tree-<git tree>` gepusht, und die CI hat
   genau diese getestet. Der Tree-Tag ändert sich nach dem Push nie. Der Workflow taggt jedes als `<name>:<version>` mit
   demselben Digest, liest jeden Tag zurück und veröffentlicht das
   GitHub-Release mit vier Dateien:
   - `release-images.env`: Version, Commit und die sieben Image-Referenzen mit
     Tag und Digest;
   - `release-manifest.json`: das Release-Manifest für Produktion;
   - `release-manifest-cms.json`: das Manifest für Installationen mit
     Kampagnenseiten;
   - `SHA256SUMS` für diese drei Dateien.

Fehlt ein Image des Commits, hält der Workflow an, bevor er etwas taggt
("main's Build job has not pushed images for <commit>"): auf den CI-Lauf des
Commits warten oder ihn erneut starten. Einen Versions-Tag setzt er nie auf
einen anderen Digest um.

Um einen Commit vor dem Taggen zu prüfen, den Workflow von Hand mit
`gh workflow run release.yml --ref main -f dry-run=true` starten. Er löst die
Images des Commits auf, baut die Release-Dateien und zeigt sie in der
Job-Zusammenfassung; er taggt und veröffentlicht nichts.

## Edge-Kanal

Jeder Push auf `main` mit grüner CI veröffentlicht zusätzlich das GitHub-Pre-Release `edge`
für Staging. Es hat dieselben vier Dateien wie ein Release, mit der Version
`edge-<kurzer Commit>` und Images mit dem Tag `main`, per Digest gebunden. Es
wandert mit jedem Push und ist nie das neueste Release. Produktion installiert
nur CalVer-Releases.

## Fix-Release

1. Den Fix zuerst per Pull Request auf `main` bringen.
2. Den Release-Branch einmalig vom Tag anlegen:
   `git switch -c release/2026.11.1 v2026.11.1`.
3. Den Fix mit `git cherry-pick -x <commit>` übernehmen und den Branch pushen.
4. Die CI für den Branch mit `gh workflow run ci.yml --ref
   release/2026.11.1` starten und warten, bis sie grün ist. Ihr Build-Job
   pusht die Images, die das Release übernimmt.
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
