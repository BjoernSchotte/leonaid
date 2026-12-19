---
title: Upgrade und Rollback durchführen
description: Gepinnte Core-, Twenty-, RustFS- und EmDash-Versionen mit Wartungsgrenze und geprüftem Rückweg aktualisieren.
docId: DOC-P024
audience: [ops]
diataxis: how-to
contentRevision: 17
reviewedRevision: 17
verifiedAgainst: ec05fb9aa2353169a93f87764acd128981044971
reviewer: Claude Code (Prüfung durch Björn Schotte offen)
---

## Pins und Schwachstellenbefunde prüfen

Renovate (`renovate.json`) öffnet jeden Montag gebündelte Update-PRs für
Container-Images, `uv.lock`, `bun.lock` und die Digests der GitHub Actions.
Sicherheitskorrekturen kommen sofort als eigene PRs. Twenty, PostgreSQL, Valkey
und RustFS erhalten eigene PRs mit dem Label `needs-upgrade-runbook`; für sie
gelten die Schritte unten. Nichts wird automatisch gemergt.

Upstream-Projekte bauen außerdem einen bestehenden Tag für Sicherheitskorrekturen
neu, zum Beispiel `postgres:16.15-alpine3.24`. Die Version bleibt, der Digest
ändert sich. Die CI von Pull-Requests scheitert daran nicht: Sie verlangt nur,
dass jeder gepinnte Digest noch in der Registry liegt. Der tägliche Workflow
`Image pin drift` findet verschobene Tags und öffnet einen PR vom Branch
`pins/repin-images`. Dieser PR schreibt jede Datei um, die einen alten Digest
enthält. Prüfe ihn wie jedes Image-Update: Auf ihm läuft die vollständige CI
einschließlich des Security-Jobs. Lokal behebst du die Abweichung mit
`./leonaid repin-images` (oder `--image postgres` für ein einzelnes System);
committe danach und führe `./leonaid check` aus.

`infra/locks/external-systems.lock` hält `reviewedAt` und `nextReviewOn` fest.
`./leonaid check` schlägt fehl, sobald `nextReviewOn` überschritten ist. Für
die erneute Prüfung vergleichst du jeden gepinnten Tag mit dem neuesten
Upstream-Release und den Advisories, aktualisierst ihn oder behältst ihn
bewusst bei und führst `./leonaid check` und `tools/ci/security.sh` aus. Setze
danach `reviewedAt` auf das Prüfdatum und `nextReviewOn` auf höchstens drei
Monate später. Mehr als sechs Monate weist der Checker ab.

Das Vulnerability-Gate der CI (`tools/security/vulnerability-scan.sh`) findet
jeden behebbaren Befund der Stufe HIGH oder CRITICAL. Ein Pull Request
scheitert nur an Befunden in dem, was er ändert (ein Image-Pin, ein
Dockerfile, ein Lockfile, eine Ausnahme); andere Befunde sind Warnungen und
stehen in einem GitHub-Issue mit dem Label `security-remediation`. Der
nächtliche Lauf und jedes Release scheitern an allen, also liefert kein
Release eine bekannte Schwachstelle ohne Ausnahme aus:

- Trivy prüft den Checkout, alle LeonAid-Images und jedes Laufzeit-Image von
  Drittanbietern aus `infra/security/image-scan-scope.json`. Jedes System des
  Locks muss dort gescannt oder mit Begründung ausgenommen sein.
- OSV-Scanner prüft `uv.lock` und `bun.lock`.

Gibt es noch keine Korrektur, trage eine Ausnahme in
`infra/security/vulnerability-allowlist.json` ein: Advisory-ID, betroffene
Ziele, Begründung, Prüfer, `reviewedOn` und `expires` (höchstens 90 Tage
später). Eine abgelaufene Ausnahme lässt `./leonaid check` und den
Security-Job scheitern. Aktualisiere dann und lösche die Ausnahme oder prüfe
sie erneut.

## Upgrade

Aktualisiere zuerst `infra/locks/external-systems.lock`,
`infra/locks/images.env` und `infra/upgrade/compatibility-matrix.json`. Lies
Release Notes und Migrationen, führe `./leonaid check` und
`./leonaid test-upgrade` aus und protokolliere Wartungsfenster,
Verantwortlichen und einen frischen Recovery Point.

1. Aktiviere `infra/upgrade/maintenance.sh enable` und prüfe, dass Schreibzugriffe
   mit `503 maintenance_mode` und `Retry-After` abgewiesen werden.
2. Erzeuge und prüfe ein verschlüsseltes Backup.
   Führe danach `infra/upgrade/twenty-queue-store.sh migrate` aus (Teil von
   `upgrade`). Es arbeitet die Queues eines Redis-7.4-Speichers mit dem
   alten Twenty-Worker ab und leert das Volume, weil Valkey es nicht laden kann.
3. Aktualisiere RustFS und starte Twenty einmal für seine Voraussetzungen.
   Beim Start der Zieldienste erzeugt Compose `core-postgres` und
   `twenty-postgres` mit dem neuen PostgreSQL-Image auf denselben Volumes neu. Ein Minor-Release innerhalb der
   Hauptversion 16 behält das Datenformat; Dump oder `pg_upgrade` entfallen.
   `./leonaid test-upgrade` weist das ab dem vorherigen gepinnten Release nach.
4. Stoppe Twenty Server und führe dessen offizielle Befehle
   `command:prod run-instance-commands` und `command:prod upgrade` über den
   gepinnten Compose-Service aus. Beide müssen Exitcode 0 liefern.
5. Wende das deklarierte Twenty-Schema mit `tools/twenty/provision.py apply`
   (lokal `./leonaid provision-twenty`) an, bevor Core startet. Core schreibt
   und liest das provisionierte CRM-Feld für den Match-Schlüssel; ohne dieses
   Feld scheitern CRM-Schreibzugriffe.
6. Befülle die CRM-Match-Schlüssel bestehender Firmen und Personen mit
   `python -m leonaid.entrypoints.crm_match_keys` im Core-Image (lokal
   `./leonaid repair-crm-match-keys`). Der Lauf ist idempotent und ändert nur
   Datensätze, deren gespeicherter Schlüssel nicht zum Namen passt.
7. Migriere Core explizit, starte die Dienste und prüfe Images, Schemata,
   Healthchecks, Golden-Contract und Browser-Journey.
8. Deaktiviere die Wartung erst nach diesen Nachweisen.

## Eine Installation aktualisieren

Ein Upgrade ist ein Befehl. Führe ihn als Betriebskonto im Checkout aus:

```sh
cd /opt/leonaid
./leonaid upgrade v2026.12.5
```

Lege einmal pro Server vor dem ersten Upgrade `/etc/leonaid/upgrade.env` aus
`infra/pilot/systemd/upgrade.env.example` an (Eigentümer `leonaid`, Modus
`0600`). Die Datei enthält nur Pfade: Die ersten fünf Zeilen entsprechen
`/etc/leonaid/backup.env`; ergänze die Twenty-Bootstrap-Datei, wenn das
Upgrade Twenty-Schemaänderungen anwenden soll. Optionen wie `--env-file`
überschreiben einen Pfad aus der Datei; `--config DATEI` nennt eine andere
Datei.

Der Befehl:

1. Lädt `release-images.env`, beide Release-Manifeste und `SHA256SUMS` des
   GitHub-Release mit `curl` nach `/var/lib/leonaid/releases/<version>/` und
   prüft jeden Hash, die neun Pin-Zeilen und beide Manifeste. Bei einer
   Abweichung bricht er ab; nichts ist verändert.
2. Holt die Tags, prüft, dass der Tag der Commit aus `release-images.env` ist,
   und checkt ihn aus. Der Checkout darf keine lokalen Änderungen haben.
   Danach arbeitet das `leonaid` der neuen Version weiter, also die
   Upgrade-Logik der Zielversion.
3. Schreibt die neun Pin-Zeilen in die Umgebungsdatei und lässt jede andere
   Zeile unverändert. Images stehen dort nur mit Digest
   (`ghcr.io/<owner>/leonaid/web@sha256:…`), ohne den Tag aus
   `release-images.env`: Ein Image, das die Version nicht ändert, behält
   genau seine Zeile, und seine Container laufen weiter. Die vorherige Datei
   bleibt als `/var/lib/leonaid/releases/<version>/operator.env.before`
   erhalten. Niemand kopiert mehr Image-Zeilen von Hand.
4. Vorprüfung ohne Änderung: Doctor, jedes Image der Version wird vor der
   Ausfallzeit geladen, und das neue Core-Image liest das installierte Schema.
   Kennt es das Schema nicht, bricht das Upgrade ab: Die Version ist älter als
   die Installation, oder eine Version dazwischen muss zuerst installiert
   werden.
5. Änderungsplan: Er vergleicht das Image jedes laufenden Dienstes mit dem
   neuen. Twenty mit unveränderten Images läuft weiter und wird nicht
   migriert; ein unverändertes RustFS wird nicht neu erzeugt; eine
   unveränderte Kampagnenseite überspringt die CMS-Migration. Eine zweite
   Zeile nennt die LeonAid-Images, zum Beispiel `upgrade: plan: images
   changed: web; unchanged: core, pwa, public, proxy, survey-validator`. Was
   er nicht vergleichen kann, gilt als geändert. `--full` nimmt trotzdem
   jeden Schritt.
6. Wartungsmodus (der Core-Worker stoppt, Twenty nur, wenn es sich ändert)
   und gesperrter CMS-Verkehr. Ab hier schreibt niemand mehr.
7. Recovery Point im Wartungsmodus: ein verschlüsseltes Backup in das
   Restic-Repository auf der eigenen Platte des Servers,
   `/var/lib/leonaid/evidence/recovery-repository` (neben dem
   Backup-Manifest, gleiches Restic-Passwort), mit strukturellem
   `restic check`. Es läuft ohne Netzwerk und dauert deshalb Sekunden statt
   Minuten. Die schreibenden Dienste stoppen nur für Dumps und Archive und
   starten wieder, während Restic läuft; ein unverändertes Twenty wird
   eingefroren (`docker pause`) statt neu gestartet. Eine Kopie des
   Backup-Manifests (`….pre-upgrade-<Zeit>.json`) bleibt liegen; spätere
   nächtliche Backups überschreiben sie nicht. Scheitert das Backup, beendet
   der Befehl den Wartungsmodus auf den unveränderten Containern wieder und
   bricht ab: Nichts wurde migriert.
8. Migrationen, CMS-Verkehr wieder offen, Start (Compose erzeugt nur
   geänderte Dienste neu), Wartungsmodus aus, abschließender Doctor. Der
   Start gibt je neu erzeugtem Dienst eine Zeile `pilot-deploy: timing:` aus
   (erzeugt und bereit, in Sekunden seit dem Start) und nennt die Dienste,
   die weiterlaufen. `api` wird mit jeder Version neu erzeugt, weil es
   Version und Commit meldet; die anderen Dienste nur, wenn sich ihr Image
   oder ihre Konfiguration ändert. Das erste Upgrade auf eine Version mit
   Pins nur per Digest erzeugt jeden LeonAid-Dienst einmal neu, weil die
   Image-Zeilen von `name:tag@digest` zu `name@digest` wechseln.
9. Nach der Ausfallzeit schickt `restic copy` den Recovery Point in das
   externe Repository (`RESTIC_REPOSITORY`); danach behält der Server die
   neuesten drei Recovery Points. Der Snapshot behält die Restic-Tags
   `pre-upgrade` und `manifest-<sha256>`: Die nächtliche Aufbewahrung behält
   die neuesten drei Pre-Upgrade-Snapshots und alle der letzten 30 Tage.
   Scheitert die Kopie, ist das Upgrade trotzdem gelungen; es gibt aber eine
   umrahmte `WARNING` aus und endet mit `(on this host only: the offsite copy
   failed)`. Das nächste nächtliche Backup kopiert, was fehlt. Es liest
   außerdem alle externen Daten zurück (`restic check --read-data`) und räumt
   alte Stände auf.

Abwägung des Änderungsplans: Ein unverändertes Twenty läuft während des
Upgrades weiter, CRM-Änderungen bleiben also nach dem Recovery Point möglich.
Scheitert das Upgrade und spielst du diesen Recovery Point zurück, gehen diese
Änderungen (höchstens einige Minuten) verloren. Nimm `--full`, wenn während
des Upgrades niemand das CRM ändern darf.

Jede Phase beginnt mit einem Zeitstempel (`[14:02:31] upgrade: phase:
backup`), und am Ende steht, wie lange jede Phase gedauert hat. Das Backup
stempelt zusätzlich seine Schritte (`backup: step: dumps`).

### Vor dem Wartungsfenster vorbereiten

`./leonaid upgrade --prepare v2026.12.6` (auch `--latest` oder
`--channel edge`) erledigt den langsamen Teil vorher und ändert nichts: Es
lädt und prüft die Release-Dateien, holt den Tag, lädt jedes Image und führt
Vorprüfung und Änderungsplan aus einem temporären Checkout des Release aus
(ein Git-Worktree unter `/var/lib/leonaid/releases/<version>/`, danach
entfernt). Checkout, Umgebungsdatei und laufende Dienste bleiben, wie sie
sind. Das Upgrade selbst nimmt dann den geprüften Download und findet jedes
Image schon vor:

```sh
./leonaid upgrade --prepare v2026.12.6   # beliebig vorher
./leonaid upgrade v2026.12.6             # im Wartungsfenster
```

`./leonaid upgrade --latest` nimmt die neueste veröffentlichte Version und tut
nichts, wenn sie schon installiert ist. `./leonaid upgrade --channel edge`
nimmt den Build des neuesten `main`-Commits (das Pre-Release `edge`, Version
`edge-<shortsha>`) und checkt diesen Commit aus, der auf `main` liegen und
vom installierten Commit abstammen muss (kein Downgrade). Er verweigert den
Lauf, solange `/etc/leonaid/upgrade.env` nicht `LEONAID_UPGRADE_CHANNEL=edge`
enthält; das setzt nur ein Staging-Host. Produktion bleibt bei expliziten
Versionen. Die Langform mit `--release-manifest`
funktioniert weiter für einen Checkout, den du selbst umgeschaltet hast:
Übernimm dann zuerst die Pin-Zeilen aus `release-images.env` in die
Umgebungsdatei.

Backup, Upgrade und Restore laufen auf einem Host nie gleichzeitig: Sie
teilen die Sperre `/var/lib/leonaid/stack.lock` (anderer Pfad mit
`LEONAID_STACK_LOCK`). Ein von Hand gestarteter Befehl bricht mit Exit-Code 75
ab, solange ein anderer sie hält; die systemd-Timer lassen ihren Lauf still
ausfallen.

### Das erste Upgrade von einer Version ohne diesen Befehl

Versionen bis v2026.12.4 kennen nur die Langform. Für das erste Upgrade auf
eine Version mit `upgrade VERSION` checkst du den Tag einmal von Hand aus;
danach lädt, prüft und schreibt der neue Befehl die Pins selbst:

```sh
cd /opt/leonaid
git fetch --force --tags && git checkout v2026.12.5
./leonaid upgrade v2026.12.5
```

Staging ist freiwillig. Für einen Probelauf spielst du die letzte
Produktionssicherung mit `./leonaid pilot-restore` auf dem Staging-Host ein,
führst dort dasselbe `upgrade` aus und prüfst die Oberfläche. Eine
Staging-Installation wartet auf keine Entscheidung im Register.

## Edge auf Kubernetes

Edge kann statt auf einem Staging-Host auch auf einem Kubernetes-Cluster
unter Argo CD laufen. Der CI-Job `edge` schreibt dann die Digests jedes Builds
in den Branch `deploy/edge`, und Argo CD rollt `deploy/k8s/overlays/edge`
dieses Branches aus. Die Manifeste entstehen aus denselben Compose-Dateien wie
Staging und Produktion (`sh tools/deploy/render.sh`; CI schlägt fehl, wenn sie
veraltet sind). Der erste Sync provisioniert Twenty sowie Datenbank und Media-Bucket des
CMS. Nach jedem Sync legt ein Job den Edge-System-Admin an, schließt als
dieser Admin die EmDash-Einrichtung ab (Anmeldecode aus dem Edge-Mailpit),
installiert das Kampagnen-Schema und prüft Edge über den Proxy. Ein Release
mit neuen EmDash-Migrationen spielt sie bei geschlossenem CMS-Traffic ein,
bevor der CMS neu startet. Edge-Daten sind
wegwerfbar: kein Backup, kein Wartungsmodus. Ein Compose-Host mit
`LEONAID_UPGRADE_CHANNEL=stable` probt weiter das Produktions-Upgrade jedes
Releases.

Edge startet ohne Aktion. Um mit der Konfiguration einer echten Aktion zu
testen, exportierst du sie auf der Quellinstallation (nur lesend; nur
Konfiguration, keine Bestellungen, Kontakte oder Mitglieder):

```sh
python3 tools/deploy/edge_seed.py export-sql krapfentaxi-2027 \
  | docker exec -i <core-postgres-Container> psql -U leonaid -d leonaid -tA \
  > action.json
```

Lege `action.json` in die ConfigMap `leonaid-edge-seed` des Edge-Namespace,
außerhalb dieses Repositorys. Der nächste Sync kopiert die Aktion nach Edge,
solange Edge noch keine hat: Der Fortschritt beginnt bei null, der
Edge-System-Admin wird ihr Vereins-Admin, und die öffentliche App zeigt sie
an, bis Edge eine Kampagnenseite für sie hat.

Die Kampagnenseite kommt genauso mit `tools/deploy/edge_campaign_seed.py`
(`export-sql`, `export-media-js`, `pack`): die veröffentlichte Seite, ihre
Live-Version, ihre Bilder und deren Dateien, in den ConfigMaps
`leonaid-edge-campaign` und `leonaid-edge-campaign-1` bis `-16`. Nach der
CMS-Einrichtung lädt der Sync die Bilder in den Edge-Bucket, legt die Seite
an, solange Edge keine hat, und schaltet für den Alias der Aktion die
Kampagnenseite ein, wie die Quellinstallation es hat.

## Staging: automatisch aktualisieren

Ein Staging-Host kann sich selbst aktualisieren, wie ein Image-Updater:
`leonaid-auto-upgrade.timer` führt jede Minute `./leonaid upgrade --follow`
aus, und `LEONAID_UPGRADE_CHANNEL` in `/etc/leonaid/upgrade.env` sagt, wem er
folgt. Ohne diese Zeile tut die Unit nichts.

- `edge` folgt `main` (wie `--channel edge`). Edge erscheint etwa zwei
  Minuten nach jedem Push auf `main`, bevor die Prüfungen dieses Pushs fertig
  sind; Staging ist also eine Frühwarnung, kein geprüfter Build.
- `stable` folgt den Releases (wie `--latest`). So arbeitet der Host, der
  Releases probt, wenn Edge auf einem Kubernetes-Cluster läuft (siehe unten):
  Jedes neue Release durchläuft dort zuerst genau das Produktions-Upgrade.
  Ein Host, der vorher Edge gefolgt ist, läuft auf einem neueren `main`-Commit
  als das neueste Release: Er wartet auf das nächste Release, statt
  zurückzugehen.

Ist der neueste Build schon installiert, fragt der Lauf GitHub über eine
Release-Download-URL oder die Weiterleitung `releases/latest`, nie über die
GitHub-REST-API mit ihrer Grenze von 60 Anfragen pro Stunde ohne Token. Er
schreibt eine Zeile ins Journal und endet nach wenigen Sekunden. systemd
startet keinen zweiten Lauf, solange einer aktiv ist, und solange ein Backup,
Restore oder Upgrade von Hand die Sperre hält, entfällt der Lauf mit einer
Zeile. Die Unit schreibt ihre Ausgabe mit `notice` und lässt die Start- und
Stoppzeilen von systemd weg (`SyslogLevel=notice`, `LogLevelMax=notice`);
Fehler bleiben im Journal. Nach einer Änderung der Unit-Dateien `systemctl
daemon-reload && systemctl restart leonaid-auto-upgrade.timer` ausführen. Ein
Fehler lässt den Wartungsmodus an, wie ein gescheitertes Upgrade von Hand,
und jeder spätere Lauf verweigert, bis du den Fehler quittierst (siehe
„Rollback“); das Journal (`journalctl -u leonaid-auto-upgrade`) nennt den
Restore-Befehl. Aktiviere den
Timer nie auf einem Produktionshost.

Auf dem Staging-Host als root:

```sh
cp /opt/leonaid/infra/pilot/systemd/leonaid-auto-upgrade.* /etc/systemd/system/
install -o leonaid -g leonaid -m 0600 \
  /opt/leonaid/infra/pilot/systemd/upgrade.env.example /etc/leonaid/upgrade.env
# in /etc/leonaid/upgrade.env: LEONAID_ENV_FILE auf die Staging-Umgebungsdatei
# setzen (z. B. /etc/leonaid/staging.env) und LEONAID_UPGRADE_CHANNEL=edge ergänzen
systemctl daemon-reload && systemctl enable --now leonaid-auto-upgrade.timer
```

Das Konto `leonaid` muss `/opt/leonaid` und `/var/lib/leonaid/releases`
besitzen, GitHub erreichen und Docker benutzen dürfen.

## Rollback

Scheitert ein Upgrade nach dem Backup, bleibt der Wartungsmodus an, und der
Befehl gibt die aufbewahrte Manifest-Kopie und den fertigen
`./leonaid pilot-restore`-Befehl aus. Der Recovery Point eines gescheiterten
Upgrades liegt nur in `/var/lib/leonaid/evidence/recovery-repository` auf dem
Server, denn die externe Kopie folgt erst einem erfolgreichen Upgrade;
bewahre dieses Verzeichnis auf. `pilot-restore` nimmt den Snapshot mit dem
SHA-256 des Manifests, zuerst aus diesem Repository und sonst aus dem
externen. So stellt ein aufbewahrtes Pre-Upgrade-Manifest genau seinen
Recovery Point wieder her, auch nach neueren nächtlichen Backups. Scheitert
das Backup selbst, wurde nichts migriert: Der Befehl beendet den
Wartungsmodus wieder. Nur wenn auch das scheitert, bleibt er an, und die
Markierung nennt `recovery manifest: none`; nach `--clear-failed` setzt
dasselbe Upgrade im Wartungsmodus fort und erstellt zuerst einen neuen
Recovery Point. Der Befehl schreibt dieselben zwei Angaben
außerdem nach `/var/lib/leonaid/evidence/upgrade-failed` (neben das
Backup-Manifest). Solange diese Datei existiert, verweigert jedes Upgrade,
auch der Staging-Timer; so läuft kein Upgrade immer wieder über eine kaputte
Installation.

Um vorwärts zu gehen, behebe die Ursache (zum Beispiel mit einem korrigierten
Build), quittiere dann den Fehler und führe das Upgrade erneut aus:

```sh
./leonaid upgrade --clear-failed
./leonaid upgrade v2026.12.6        # auf Staging: --channel edge
```

`--clear-failed` entfernt die Markierung und schreibt die Fortsetzungsnotiz
`/var/lib/leonaid/evidence/upgrade-resume` mit dem Recovery-Manifest des
gescheiterten Versuchs. Fehlt die Markierung, ist aber der Wartungsmodus an,
nimmt er das neueste `….pre-upgrade-*.json`. Bei eingeschaltetem
Wartungsmodus läuft ein Upgrade nur mit dieser Notiz, auch der Staging-Timer.
Es setzt fort: Der Wartungsmodus bleibt an, es entsteht kein neues Backup
(die Datenbank ist schon über den Recovery Point hinaus), und Migrationen,
Deploy und Healthcheck laufen erneut. Jede Fehlermeldung nennt den
gespeicherten Recovery Point, und ein Erfolg löscht die Notiz. Führe vorher
nicht `infra/upgrade/maintenance.sh disable` aus: Das braucht gesunde Dienste,
die das gescheiterte Release nicht hochgebracht hat.

Um stattdessen zurückzugehen, spiele das Backup wie unten beschrieben zurück.
Quittiere die Markierung danach genauso.

Die Image-Pins der vorherigen Version stehen in
`/var/lib/leonaid/releases/<version>/operator.env.before`; nimm diese Datei
für die Umgebung des wiederhergestellten Projekts.

Nach der ersten Schemaänderung bedeutet Rollback Restore: Starte kein älteres
Image gegen eine vorwärts migrierte Datenbank. Halte die Schreibsperre aktiv,
stoppe das fehlerhafte Projekt und stelle denselben Recovery Point in ein neues,
explizit bestätigtes Projekt wieder her. Redis 7.4 kann auch die Datendateien
von Valkey nicht lesen; ein älteres Release startet deshalb nie auf einem
migrierten Queue-Volume, das restaurierte Projekt beginnt mit einem leeren.

## Twenty 2.24 auf 2.54

Twenty 2.54 schließt mehrere Sicherheitslücken, darunter eine Übernahme von
Einladungen ohne Anmeldung in Versionen bis 2.47. Seine Upgrade-Sequenz
enthält jeden Instanz- und Workspace-Befehl seit 1.21, deshalb migriert
`command:prod upgrade` eine 2.24-Datenbank in einem Schritt; ein
Zwischenrelease ist nicht nötig. `./leonaid test-upgrade` beweist genau diesen
Sprung mit Golden Data. Twenty 2.54 entfernt die Spalte `isCustom` der Views
und baut Indizes und Fremdschlüsselprüfungen einer Schemaänderung jetzt in
Hintergrundjobs. Bis diese fertig sind, lehnt es weitere Schemaänderungen ab;
`tools/twenty/provision.py` wartet und wiederholt die abgelehnte Anfrage. Die
Umgebungsvariablen, die LeonAid setzt, bleiben unverändert.

## RustFS beta.11 auf 1.0.4

RustFS 1.0.4 ist die erste stabile Release-Linie und behebt die curl-,
OpenSSL- und Brotli-Befunde des beta.11-Images. Es läuft auf dem vorhandenen
RustFS-Volume; eine Datenmigration oder ein Export ist nicht nötig. Es liest
die Objekt-, Versions-, Bucket- und IAM-Daten von beta.11 direkt und legt
unter `.rustfs.sys` nur Dateien für Pool-Identität, Bucket-Inkarnation und
Scanner-Zustand an. Die IAM-Migration aus den Release Notes von 1.0 wandelt
MinIO-Daten (`.minio.sys`) um und läuft auf einem RustFS-Volume nicht. Der
Image-Benutzer (UID 10001), der Entrypoint, der Pfad `/data` und die
Umgebungsvariablen, die LeonAid setzt, bleiben unverändert.

`upgrade` aktiviert den Wartungsmodus, erstellt das Backup und erzeugt
`rustfs` dann mit dem neuen Image neu, bevor Twenty und Core migrieren.
`./leonaid test-upgrade` und `./leonaid test-pilot-release` starten beta.11
mit Golden Data, hashen jede Objektversion vor und nach dem Imagewechsel und
schlagen fehl, wenn sich ein Key, eine Version, ein Delete Marker, ein ETag,
ein Metadateneintrag oder ein SHA-256 unterscheidet. Sie prüfen das zweimal:
im aktualisierten Staging-Projekt und im Produktionsversuch, der aus dem
Recovery Point wiederhergestellt wurde.

Nachdem 1.0.4 auf dem Volume lief, beta.11 nicht wieder starten. Der Rollback
stellt das vollständige RustFS-Volume zusammen mit Core-PostgreSQL aus dem
Recovery Point wieder her.

## Aktionsseiten-Migrationen im Pilot-Release

Mit `LEONAID_CMS_ENABLED=true` migriert `./leonaid upgrade` die
Aktionsseiten selbst; es gibt keinen Handschritt. Im Wartungsmodus, nach den
Core-Migrationen, erzeugt es `campaign-site` mit dem Release-Image neu, ohne
es zu starten, prüft das Image gegen den Checkout, schließt den CMS-Verkehr
und führt `upgrade-emdash` aus, wenn das Release EmDash-Migrationen mitbringt
(sonst `verify`). Das vorher erstellte Release-Backup enthält die
CMS-Datenbank, ihren Einrichtungsstand und die Medien. Der CMS-Verkehr öffnet
erst, wenn der migrierte Stand geprüft ist. `pilot-deploy` lehnt ein solches
Release ab und verweist auf `upgrade`.

Der CMS-Verkehr schließt, sobald der Wartungsmodus beginnt; die Redaktion
kann nach dem Wiederherstellungspunkt des Releases nichts mehr ändern.
Scheitert der CMS-Schritt, bleibt der CMS-Verkehr geschlossen und das CMS
gestoppt; eine scheiternde EmDash-Migration wird vollständig zurückgerollt.
Führe zuerst `./leonaid upgrade --clear-failed` und dann `upgrade` erneut
aus: Es setzt im Wartungsmodus fort und nimmt das geschlossene CMS an, wenn
keine Migrationssperre übrig ist. Scheitert
auch das, rolle aus dem Wiederherstellungspunkt des Releases zurück, wie im
Release-Runbook beschrieben (`infra/pilot/RELEASE-RUNBOOK.md`, „Failure and
rollback“); starte nie das vorherige CMS-Image auf einer migrierten
Datenbank.

## EmDash-Kampagnenseite 0.36 auf 1.4

Dieser Abschnitt gilt nur, wenn die optionale Kampagnenseite
(Compose-Profil `emdash`) läuft. EmDash 1.4 bringt die Datenbankmigrationen
`074` bis `091`. Sie ändern vorhandene Inhalte: Migration `079` schreibt jedes
Inhaltsdatum und jeden Revisionsstand in das UTC-ISO-Format um, `080` und `081`
ergänzen eindeutige Indizes und Schreibschutz für Inhalte und Weiterleitungen.
EmDash migriert nicht selbst: Die Kampagnenseite prüft das Schema beim Start
und lehnt eine nicht vollständig migrierte Datenbank ab.

1. Einen Recovery Point mit CMS-Datenbank, Medien-Bucket,
   Verschlüsselungsschlüssel und CMS-Image anlegen und prüfen
   (`./leonaid backup`).
2. Den CMS-Verkehr mit dem bisherigen Image schließen:
   `docker compose … run --rm --no-deps --entrypoint node campaign-site
/app/operator/cms-migration-operator.mjs close`. Die dauerhafte Markierung
   im Volume `cms-bootstrap-state` hält jeden späteren CMS-Prozess geschlossen.
3. Das neue CMS-Image bauen und `campaign-site` daraus neu anlegen, ohne es zu
   starten (`docker compose … up --no-deps --no-start campaign-site`).
4. Den geprüften Controller mit denselben Compose-Dateien wie die Installation
   ausführen: `tools/pilot_release/migrate-cms.sh <Checkout> <Projekt> <Image>
upgrade-emdash <Compose-Dateien…>`. Er prüft die Image-Identität, lehnt eine
   unbekannte oder lückenhafte Migrationshistorie ab, führt den EmDash-eigenen
   Migrator hinter der Verkehrssperre aus und prüft danach das exakte
   Migrationsinventar, die Kampagnenbindungen, den Medienschutz und das
   Kampagnenschema. Ein zweiter Lauf ändert nichts. Danach muss `verify`
   bestehen.
5. Die Kampagnenseiten prüfen. Dann den CMS-Verkehr wieder öffnen, indem die
   Markierung entfernt wird (`docker compose … run --rm --no-deps --entrypoint
rmdir campaign-site /app/bootstrap-state/cms-maintenance`), und
   `campaign-site` starten.

Lehnt der Controller ab oder scheitert eine Migration, bleibt der CMS-Verkehr
geschlossen. Das alte Image nie gegen die teilweise oder vollständig
migrierte Datenbank starten. Stattdessen CMS-SQL, Medien, Schlüssel und Image
aus dem Recovery Point wiederherstellen.
`./leonaid test-emdash-spike --case emdash-upgrade` belegt diesen Weg. Der Test
importiert die echte Krapfentaxi-Kampagne mit EmDash 0.36.0, migriert dieselbe
Datenbank mit diesem Controller, vergleicht jede Inhaltszeile, Revision,
Mediendatei und Bindung vor und nach dem Upgrade und bearbeitet und
veröffentlicht die Seite in drei Browsern.
