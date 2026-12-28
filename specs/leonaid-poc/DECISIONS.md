# PoC-Entscheidungsregister

Stand: 2026-07-27

Dieses Register verhindert, dass offene fachliche oder rechtliche Fragen
stillschweigend durch technische Annahmen entschieden werden. Ein offener
Eintrag blockiert erst den genannten Task, nicht automatisch frühere,
unabhängige Implementierung.

## Angenommene Entscheidungen

| ID | Entscheidung | Owner | Datum | Nachweis |
|---|---|---|---|---|
| ARC-001 | Krapfentaxi ist der alleinige PoC-Use-Case | Produktverantwortlicher | 2026-07-25 | ADR-0001 |
| ARC-002 | Tasks werden nur nach realem Golden-Data-Nachweis committed und gepusht | Produktverantwortlicher / Implementierung | 2026-07-25 | ADR-0002 |
| ARC-003 | Der gesamte PoC läuft Docker-basiert | Produktverantwortlicher / Implementierung | 2026-07-25 | ADR-0002, ADR-0003 |
| ARC-004 | Core ist Python/FastAPI; Fachlogik bleibt adapterunabhängig | Produktverantwortlicher / Implementierung | 2026-07-25 | ADR-0003 |
| ARC-005 | RustFS ist PoC-Default hinter einem S3-Port | Produktverantwortlicher / Implementierung | 2026-07-25 | Produktkonzept 7.2 |
| ARC-006 | SeaweedFS 4.40 ist die zweite reale, ausschließlich im Contract-Test verwendete S3-Implementierung | Produktverantwortlicher / Implementierung | 2026-07-27 | ADR-0006 |
| ARC-007 | Dokumente werden über explizite Fachreferenzen gefunden; eine zentrale Finanzberechtigung schützt Listen und Download | Produktverantwortlicher / Implementierung | 2026-07-27 | ADR-0007 |
| ARC-008 | OpenFeature ist die gemeinsame Rollout-Schnittstelle; der PoC nutzt offizielle Python-/React-SDKs und einen PostgreSQL-basierten LeonAid-Provider | Produktverantwortlicher / Implementierung | 2026-07-27 | ADR-0010 |
| ARC-009 | Betriebssignale werden request-korreliert und payloadfrei geloggt; Dead-Letter-Retry ist eine frische System-Admin-Aktion | Produktverantwortlicher / Implementierung | 2026-07-27 | ADR-0013 |
| ARC-010 | Web Push ist eine eigene Implementierung nach RFC 8291 und RFC 8292 auf `cryptography` und `httpx`; ein Push trägt nur Art, Anzahl und Zielpfad; gesendet wird nur an die Push-Dienste der Browserhersteller | Produktverantwortlicher / Implementierung | 2026-11-10 | ADR-0017 |
| LEG-001 | Rechnungsaussteller kommt aus einem je Aktion explizit bestätigten Profil; das Golden-Profil ist synthetisch | Produktverantwortlicher / Implementierung | 2026-07-27 | ADR-0004 |
| LEG-002 | Steuerfall und Rechtstext sind explizit; Golden nutzt ausschließlich den synthetischen Kleinunternehmerfall | Produktverantwortlicher / Implementierung | 2026-07-27 | ADR-0004 |
| LEG-003 | Nummern werden transaktional eindeutig vergeben und nie wiederverwendet; Storno/Korrektur überschreibt keinen Beleg | Produktverantwortlicher / Implementierung | 2026-07-27 | ADR-0004 |
| LEG-006 | Im PoC wird nur eine exakte Vollzahlung verbucht; Storno ist ein eigener begründeter Vorgang und verändert Rechnung oder PDF nicht | Produktverantwortlicher / Implementierung | 2026-07-27 | ADR-0009 |
| LEG-007 | Eine Rechnung hält mehrere Zahlungseinträge; offen, teilweise bezahlt, bezahlt und überzahlt folgen aus der Summe; Einträge werden begründet zurückgebucht statt gelöscht. Ersetzt den Vollzahlungsteil von LEG-006 | Produktverantwortlicher / Implementierung | 2026-11-06 | ADR-0014 |
| LEG-008 | Ein Nummernkreis je Belegart und Präfix gilt für die Installation, nicht je Aktion; jede Nummer gibt es einmal. Ein Storno stellt eine Stornorechnung mit der nächsten Nummer des Rechnungsnummernkreises aus; die Rechnung bleibt unverändert. Ersetzt „pro Aktion und Präfix“ aus LEG-003 | Produktverantwortlicher / Implementierung | 2026-11-10 | ADR-0015 |
| LEG-009 | Spenden sind eine eigene Fähigkeit der Aktion. Die empfangende Körperschaft steht als freiwilliger Teil in der Rechtskonfiguration und darf ein anderer Rechtsträger sein als der Rechnungsaussteller; ohne sie entsteht keine Spende. Jede Spende hat eine Nummer aus dem Nummernkreis `donation` und eine Spendenzusage, die keine Rechnung ist. Eine Zahlung je Spende; Storno nur ohne Zahlung | Produktverantwortlicher / Leitung / Implementierung | 2026-11-10 | ADR-0016 |
| LEG-010 | Die Rechtskonfiguration braucht keine zweite Person mehr: Eine System-Administration darf einen Entwurf speichern, freigeben und aktivieren. Die Audit-Ereignisse nennen die handelnde Person jedes Schritts; ohne Evidence-ID vergibt der Server `EVID-LEG-<Version>-<JJJJMMTT>` | Produktverantwortlicher | 2026-12-28 | ADR-0018 |

## Offene Entscheidungen mit spätestem Klärpunkt

| ID | Offene Entscheidung | Owner | Fällig vor | Status |
|---|---|---|---|---|
| LEG-004 | Aufbewahrungs- und Löschfristen je Fachobjekt | Produktverantwortlicher plus Datenschutz/Recht | Produktivfreigabe | offen; POC-111 kennzeichnet Rechtsgrundlagen als `legal_review_pending` und bewahrt ausgestellte Rechnungen/PDFs unverändert |
| LEG-005 | Produktive Trägerdaten, Steuerfall und E-Rechnungsbedarf der konkreten Installation | Rechtlicher Träger plus Steuerberatung | Produktivfreigabe | offen; der PoC verwendet nur synthetische Daten |
| OPS-001 | Produktiver SMTP/API-Relay | Betrieb | POC-094 | offen; Mailpit ist nur Testsystem |

## Scope-Review

Am 2026-07-25 wurde der Scope durch den Produktverantwortlichen in der
Konzeptiteration bestätigt:

- Krapfentaxi ist der erste und einzige Use Case, den der PoC beweisen muss.
- Lions Open und Weihnachtsmarkt sind nachgelagert.
- `specs/leonaid-poc/PLAN.md` ist der verbindliche Implementierungs- und
  Abnahmeplan.
- Jeder Task wird nur nach vollständigem Beweis abgehakt, committed und
  gepusht.
- Testlogins werden erzeugt, lokal erreichbar gemacht und nicht committed.
- Der PoC wird ausschließlich Docker-basiert betrieben.

Änderungen an diesem Scope benötigen einen neuen Registereintrag und, wenn
architektonisch relevant, eine neue ADR. Historische Entscheidungen werden
nicht rückwirkend überschrieben.
