---
title: Sichern und in eine frische Umgebung wiederherstellen
description: LeonAid-Daten verschlüsselt sichern und einen kontrollierten Fresh-Volume-Restore durchführen.
docId: DOC-P023
audience: [ops]
diataxis: how-to
contentRevision: 6
reviewedRevision: 6
verifiedAgainst: 8f8a9d97013f152061fb5d5281561624dfd6d6ec
reviewer: Claude Code (Prüfung durch Björn Schotte offen)
---

Benötigt werden ein externes Restic-Ziel, eine Passwortdatei und optional eine
Backend-Zugangsdaten-Datei; beide Dateien haben Modus `0600` und liegen
außerhalb von Git und Backup-Repository.

1. Starte für einen Pilotbetrieb `./leonaid pilot-backup --env-file ENV
--backup-manifest MANIFEST --password-file PASSWORD --credentials-file
CREDENTIALS`.
2. Prüfe das erzeugte Manifest und den erfolgreichen `restic check --read-data`.
   Gesichert werden beide PostgreSQL-Datenbanken, Twenty-Dateien, das ganze
   RustFS-Volume und im Pilot das Caddy-Datenvolume mit den Zertifikaten und
   dem ACME-Konto jedes Hosts. Ein restaurierter Proxy startet daher ohne neue
   Zertifikatsanfragen, aber nur mit `pilot-restore --with-tls-state`: nutze
   es, wenn du die Installation selbst auf einen neuen Server mit denselben
   Hostnamen zurückspielst. Staging- und Übungsziele bekommen keine
   Produktionsschlüssel und holen eigene Zertifikate. Das Archiv enthält
   private Schlüssel; schütze das Repository-Passwort entsprechend. Der Valkey-Queue-Speicher (`twenty-redis`), Mailpit, Images
   und Klartext-Secrets sind ausgeschlossen. Ein restauriertes Projekt startet
   mit leerem Queue-Speicher; `twenty-server` registriert seine Cron-Jobs neu.
   Mit `LEONAID_CMS_ENABLED=true` und abgeschlossener CMS-Einrichtung hat das
   Manifest die Schemaversion 2 und enthält zusätzlich die CMS-Datenbank
   (`emdash.dump`) und den CMS-Einrichtungsstand (`cms-bootstrap-state.tar`);
   die CMS-Medien liegen im RustFS-Volume. Der Doctor lehnt dann ein Backup
   ohne sie ab. Solange die Einrichtung nicht abgeschlossen ist, lässt das
   Backup das unfertige CMS weg.
3. Erstelle für einen Drill ein leeres Projekt namens `leonaid-restore-<name>`
   und ein separates Ziel-Environment mit demselben externen Repository.
4. Starte `./leonaid pilot-restore` mit Quell- und Ziel-Environment,
   Backupmanifest, Secret-Dateien und der exakten Bestätigung
   `--confirm RESTORE:leonaid-restore-<name>`.
5. Prüfe nach dem Restore Healthchecks, Golden-Contract, Dokument-Hashes,
   Sitzungen und Browser-Journey. Gib das Ziel erst danach frei.

Das Backup bestimmt die Restore-Topologie. Bei einem Backup mit Schema 2
braucht das Ziel `LEONAID_CMS_ENABLED=true`; `pilot-restore` stellt die
CMS-Datenbank mit dem geprüften `campaign-site`-Image des Ziels wieder her, prüft sie und lässt das ganze Ziel
gestoppt („application remains stopped pending release verification“). Starte
es mit `./leonaid pilot-deploy` und `release-manifest-cms.json`; der Deploy
prüft den CMS-Stand, bevor etwas startet.

Jeder Snapshot trägt den SHA-256 seines Manifests als Restic-Tag
`manifest-<sha256>`. `pilot-restore` stellt genau den Snapshot des
übergebenen Manifests wieder her, auch wenn neuere Backups existieren; ältere
Snapshots ohne dieses Tag fallen auf den neuesten zurück, der zum Manifest
passen muss. Der Recovery Point von `./leonaid upgrade` entsteht zuerst im
Restic-Repository `recovery-repository/` neben dem Backup-Manifest auf dem
Server und wird nach dem Upgrade extern kopiert. `pilot-restore` sucht dort
zuerst und stellt so auch einen Recovery Point wieder her, dessen externe
Kopie noch fehlt. Jedes nächtliche `pilot-backup` kopiert solche Recovery
Points nach extern.

Der Restore überschreibt keine bestehende Umgebung. Umfragedaten erfordern
zusätzlich das unabhängig aufbewahrte Löschverzeichnis samt gefordertem
Aktualitätszeitpunkt. Zielwerte des aktuellen PoC-Vertrags sind RPO höchstens
24 Stunden, RTO höchstens zwei Stunden und ein vollständiger Drill mindestens
quartalsweise sowie vor schemaändernden Upgrades.
