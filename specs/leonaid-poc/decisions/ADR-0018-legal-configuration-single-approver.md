# ADR-0018: Rechtskonfiguration ohne Vier-Augen-Regel

- Status: angenommen
- Datum: 2026-12-28
- Entscheider: Produktverantwortlicher
- Referenz: PILOT-044, ADR-0016

## Kontext

Bisher durfte die Person, die einen Entwurf der Rechtskonfiguration
(„Rechtliches“) gespeichert hatte, ihn nicht selbst freigeben. Ein Club hat
oft nur eine Person mit Systemverwaltung. Sie konnte Impressum,
Datenschutztexte oder den Teil „Spenden“ dann nicht allein ändern.

## Entscheidung

Die Vier-Augen-Regel entfällt. Eine System-Administration darf einen Entwurf
speichern, freigeben und aktivieren. Die Oberfläche fasst Freigabe und
Aktivierung zu einer Aktion „Prüfen und aktivieren“ zusammen.

Die API bleibt unverändert nutzbar: Freigabe und Aktivierung sind weiter zwei
Endpunkte. Die Evidence-ID der Freigabe ist optional. Fehlt sie, vergibt der
Server `EVID-LEG-<Version, dreistellig>-<JJJJMMTT>` (Datum in Europe/Berlin).

## Konsequenzen

- Der Fehlercode `legal_configuration_four_eyes_required` entfällt.
- Nachvollziehbarkeit bleibt über die Audit-Ereignisse
  `legal_configuration_draft_saved`, `legal_configuration_approved` und
  `legal_configuration_activated`; jedes nennt die handelnde Person.
- Versionen bleiben unveränderlich; jede Änderung ist eine neue Version mit
  Freigabe und Aktivierung.
- Eine Datenbankregel gegen Freigabe durch den Ersteller gab es nie; es ist
  keine Migration nötig.
