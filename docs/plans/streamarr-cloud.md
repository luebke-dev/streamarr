# Streamarr Cloud

**Produktvorschlag vom 12. Dezember 2026.** Es gibt noch keinen buchbaren Dienst. Die Beträge sind Preisideen für einen Pilotversuch.

## Nutzen und Finanzierung

Ein Haushalt betreibt Streamarr selbst und kann die Entwicklung durch ein freiwilliges Abo unterstützen. Der erste konkrete Vorteil ist eine verschlüsselte Kopie der Serverkonfiguration außerhalb des Hauses. Danach soll der externe Zugriff ohne manuelle Portfreigaben einfacher werden. Ein Serverbetreiber bezahlt einmal für seinen Haushalt.

[Home Assistant Link](https://www.home-assistant.io/link/), vormals Home Assistant Cloud, verbindet Fernzugriff, verschlüsselte Backups, Sprachdienste und Support mit der Finanzierung von Open Source. [Nabu Casa](https://www.nabucasa.com/link/) nennt 7,50 EUR monatlich oder 75 EUR jährlich als Euro-Preise. Bei Streamarr bestimmen vor allem Video- und Spieleverkehr die Kosten.

**Vorschlag für den Pilotversuch** — 5 EUR pro Monat oder 50 EUR pro Jahr für einen Server. Vor dem Verkauf Kosten für Speicher, Wiederherstellungen, Zahlungsabwicklung, Support und Steuern prüfen. Keine dauerhafte Zusage für Preis, Kapazität oder Verfügbarkeit vor dem Pilotversuch.

## Bestehende Funktionen erhalten

- Wer Streamarr selbst hostet, kann Installation, eigene Domains, Fernzugriff über eigene Infrastruktur, MCP, Smart Play, lokale Sicherungen, Spiele und alle Clients weiterhin ohne Cloud-Konto nutzen.
- Die vorhandenen Stripe-Mitgliedschaften verkaufen Zugriffsrechte auf einem einzelnen privaten Server. Zahlungen für den Betrieb des Projekts laufen getrennt an das Projekt. Serverbetreiber brauchen dafür keinen eigenen Stripe-Schlüssel. Die Cloud vergibt keine lokalen Administratorrechte.
- Der lokale Server entscheidet über Nutzer, Jugendschutz und Freigaben. Der Ausfall der Cloud oder das Ende eines Abos darf lokale Anmeldung, Wiedergabe und eigene Verbindungen nicht blockieren.

## Reihenfolge

1. **Sicherung und Wiederherstellung.** Den bestehenden Konfigurationsexport aus dem BackupService verwenden. Vor dem ersten Upload den Inhalt anzeigen, nur freigegebene Einstellungen exportieren und auf dem eigenen Server verschlüsseln. Keine Medien, Dateimanifeste, Wiedergabeverläufe oder vollständigen Datenbankabzüge im ersten Umfang. Die Wiederherstellung nutzt den vorhandenen Prüfmodus. Entfernte Zugangsdaten müssen anschließend neu eingetragen werden. Die Einrichtung ist erst nach einem erfolgreichen Test auf einer leeren Installation abgeschlossen.
2. **Geräte koppeln.** Der angemeldete lokale Admin bestätigt einen kurzlebigen Code. Der Server stellt eine ausgehende Verbindung her. Der Dienst vermittelt Verbindungsinformationen und eine stabile Adresse. Die Anmeldung am Ziel und die Prüfung von MCP-Schlüsseln bleiben bei Streamarr. Vorab festlegen, wo TLS endet und welche Verbindungsdaten beim Betreiber sichtbar sind. Keinen allgemeinen Zugriff auf das Heimnetz erlauben.
3. **Direktverbindungen und begrenzte Weiterleitung.** Für Lightrays den vorhandenen WebRTC- und TURN-Weg verwenden. Zuerst direkte Verbindungen versuchen. Reguläre HTTP-Videostreams benötigen einen separat getesteten Übertragungsweg. Bei fehlender Direktverbindung vor dem Start über einen möglichen Verbrauch informieren. Ohne Kontingent bleibt die eigene Verbindung nutzbar. Keine automatische Nachberechnung.
4. **Pilot auswerten.** Pro Server übertragene Bytes, Anteil direkter Sitzungen, Verbindungszeit, Abbrüche und Supportaufwand erfassen. Titel und Dateinamen sind dafür entbehrlich. Erst nach Messung über Inklusivvolumen und Regionen entscheiden.

## Was kostet die Weiterleitung?

Annahme für ausgehenden Nutzdatenverkehr in dezimalen GB, ohne Protokollaufwand. GB pro Stunde = Mbit/s × 0,45. Bei mehreren parallelen Sitzungen addieren sich die Bitraten. Die Tabelle verwendet beispielhaft 0,01 EUR pro ausgehendem GB und 30 Stunden im Monat. Das ist kein Anbieterangebot.

| Durchschnittliche Bitrate | GB je Stunde | GB für 30 Stunden | Beispielkosten |
| --- | ---: | ---: | ---: |
| 5 Mbit/s | 2,25 | 67,5 | 0,68 EUR |
| 20 Mbit/s | 9 | 270 | 2,70 EUR |
| 50 Mbit/s | 22,5 | 675 | 6,75 EUR |
| 100 Mbit/s | 45 | 1.350 | 13,50 EUR |

Schon ein einzelner Spieler mit 50 Mbit/s kann in diesem Szenario mehr ausgehenden Traffic verursachen, als das Abo einbringt. Bei einer direkten Verbindung fließt der Stream zwischen Heimserver und Endgerät. Vermittlung und Betrieb verursachen weiterhin Kosten.

## Vor einer öffentlichen Beta

- Den Wiederherstellungsschlüssel beim Nutzer aufbewahren. Einen Verlustfall erklären und vorab testen. Sicherungen dürfen auf einem neuen Host ohne den alten Server wiederherstellbar sein.
- Kopplung widerrufen, ausgeschiedene Geräte sperren, manipulierte Sicherungen ablehnen und fehlgeschlagene Uploads sichtbar machen.
- Kostenobergrenzen, Missbrauchsschutz, Speicherort, Löschfristen, Export, Kündigung und Verantwortlichkeiten veröffentlichen. Zahlungen erst nach Festlegung des Betreibers und Freigabe des Angebots aktivieren.
- Eine externe Verbindung mit zwei echten Netzen, hinter CGNAT und bei ausgefallener Vermittlung testen. Ein funktionierender lokaler HTTPS-Test ist dafür kein Nachweis.
