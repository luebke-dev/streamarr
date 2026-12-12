# Streamarr Cloud

**Produktvorschlag vom 12. Dezember 2026.** Es gibt noch keinen buchbaren Dienst. Die Pilotphase ist kostenlos. Die angegebenen Preise gelten erst nach der Pilotphase.

[Technischer Entwurf für Rust, Hochverfügbarkeit und TURN](cloud-backend.md)

## Nutzen und Finanzierung

Ein Haushalt betreibt Streamarr selbst und kann die Entwicklung durch ein freiwilliges Abo unterstützen. Der erste konkrete Vorteil ist eine verschlüsselte Kopie der Serverkonfiguration außerhalb des Hauses. Danach soll der externe Zugriff ohne manuelle Portfreigaben einfacher werden. Ein Serverbetreiber bezahlt einmal für seinen Haushalt.

[Home Assistant Link](https://www.home-assistant.io/link/), vormals Home Assistant Cloud, verbindet Fernzugriff, verschlüsselte Backups, Sprachdienste und Support mit der Finanzierung von Open Source. [Nabu Casa](https://www.nabucasa.com/link/) nennt 7,50 EUR monatlich oder 75 EUR jährlich als Euro-Preise. Bei Streamarr bestimmen vor allem Video- und Spieleverkehr die Kosten.

### Kostenlose Startphase bis einschließlich 100 Cloud-Haushalte

Die ersten 100 Cloud-Haushalte nutzen Streamarr Cloud während der Pilotphase kostenlos. Ein Haushalt zählt einmal, unabhängig von Nutzerprofilen und Geräten. Es ist keine Zahlungsmethode erforderlich. Das Projekt trägt die Betriebskosten. Bei 100 Haushalten liegen allein die geschätzten monatlichen Relay-Kosten je nach Szenario zwischen 17,97 € und 41,93 €.

Mit dem 100. Haushalt ist das Pilotziel erreicht. Wir kündigen das Ende der kostenlosen Phase vorab an. Der Zähler löst keine Zahlung aus. Wer danach die Cloud weiter nutzen möchte, bucht aktiv ein Abo. Es gibt keine rückwirkenden Gebühren. Die ersten 100 erhalten damit keinen dauerhaften Gratistarif. Nach dem Übergang bleibt der reguläre Betrieb auch bei sinkender Nutzerzahl bestehen. Die eigene Installation funktioniert unabhängig davon weiter.

### Reguläre Preise nach der Pilotphase für einen Haushalt mit einem Server

| Abrechnung | Bruttopreis | Pro Monat | Pro Jahr |
| --- | ---: | ---: | ---: |
| Monatlich | 7,50 € | 7,50 € | 90 € |
| Jährlich | 75 € | 6,25 € | 75 € |

Das Jahresabo spart 15 € gegenüber zwölf Monatszahlungen. Das entspricht zwei Monatsbeiträgen. Bei 1.000 zahlenden Haushalten mit je 500 Monats- und Jahresabos ergibt sich ein durchschnittlicher Bruttoumsatz von 6.875 € pro Monat. Der [Rechner](relay-kosten.html) zeigt auch die beiden Extremfälle. Vor dem Verkauf Kosten für Speicher, Wiederherstellungen, Zahlungsabwicklung, Support und Steuern prüfen.

## KI und MCP bleiben unabhängig

Alle KI-Funktionen und MCP-Werkzeuge sollen ohne Streamarr-Cloud-Konto und ohne Abo verfügbar sein. Der [MCP-Server](../docs/administration/mcp.md) läuft in der eigenen Streamarr-Instanz. Auch externe Clients können ihn über die eigene HTTPS-Adresse erreichen. Betreiber sollen für KI zwischen lokalen Modellen und selbst gewählten Anbietern mit eigenem Schlüssel wählen können. Gebühren eines gewählten Anbieters sind separat. Die Cloud darf die Verbindung vereinfachen. Sie schaltet keine Werkzeuge frei und ist kein obligatorischer Weg für Prompts oder Bibliotheksdaten.

## Bestehende Funktionen erhalten

- Wer Streamarr selbst hostet, kann Installation, eigene Domains, Fernzugriff über eigene Infrastruktur, MCP, Smart Play, lokale Sicherungen, Spiele und alle Clients weiterhin ohne Cloud-Konto nutzen.
- Die vorhandenen Stripe-Mitgliedschaften verkaufen Zugriffsrechte auf einem einzelnen privaten Server. Zahlungen für den Betrieb des Projekts laufen getrennt an das Projekt. Serverbetreiber brauchen dafür keinen eigenen Stripe-Schlüssel. Die Cloud vergibt keine lokalen Administratorrechte.
- Der lokale Server entscheidet über Nutzer, Jugendschutz und Freigaben. Der Ausfall der Cloud oder das Ende eines Abos darf lokale Anmeldung, Wiedergabe und eigene Verbindungen nicht blockieren.

## Reihenfolge

1. **Sicherung und Wiederherstellung.** Den bestehenden Konfigurationsexport aus dem BackupService verwenden. Vor dem ersten Upload den Inhalt anzeigen, nur freigegebene Einstellungen exportieren und auf dem eigenen Server verschlüsseln. Keine Medien, Dateimanifeste, Wiedergabeverläufe oder vollständigen Datenbankabzüge im ersten Umfang. Für die Wiederherstellung von Einstellungen müssen wir vor dem Anwenden eine Vorschau ergänzen. Entfernte Zugangsdaten müssen anschließend neu eingetragen werden. Die Einrichtung ist erst nach einem erfolgreichen Test auf einer leeren Installation abgeschlossen.
2. **Geräte koppeln.** Der lokale Admin meldet sich über OpenID Connect an und bestätigt den Server anhand seines Schlüsselfingerabdrucks. Der Server stellt eine ausgehende Verbindung her. Der Dienst vermittelt Verbindungsinformationen und eine stabile Adresse. Die Anmeldung am Ziel und die Prüfung von MCP-Schlüsseln bleiben bei Streamarr. Vorab festlegen, wo TLS endet und welche Verbindungsdaten beim Betreiber sichtbar sind. Keinen allgemeinen Zugriff auf das Heimnetz erlauben.
3. **Direktverbindungen und begrenzte Weiterleitung.** Für Lightrays den vorhandenen WebRTC- und TURN-Weg verwenden. Zuerst direkte Verbindungen versuchen. Reguläre HTTP-Videostreams benötigen einen separat getesteten Übertragungsweg. Bei fehlender Direktverbindung vor dem Start über einen möglichen Verbrauch informieren. Ohne Kontingent bleibt die eigene Verbindung nutzbar. Keine automatische Nachberechnung.
4. **Pilot auswerten.** Pro Server übertragene Bytes, Anteil direkter Sitzungen, Verbindungszeit, Abbrüche und Supportaufwand erfassen. Titel und Dateinamen sind dafür entbehrlich. Erst nach Messung über Inklusivvolumen und Regionen entscheiden.

## Was kostet die Weiterleitung?

Der [interaktive Rechner](relay-kosten.html) läuft lokal im Browser. Die Voreinstellungen sind Modellannahmen für eine europäische Region und keine Messwerte. Für einen zweiten Standort pro Region mit den dortigen Haushalten und jeweils eigener Reserve rechnen.

### Preise und Kapazitätsannahmen

Nettopreise einschließlich einer IPv4-Adresse laut Produktseiten, abgerufen am 12. Dezember 2026. Vor dem Kauf Preise, Verfügbarkeit und zulässige Nutzung bestätigen.

| Relay | Monatlich | Einmalig | Enthaltener Ausgang | Geplante Kapazität je Richtung |
| --- | ---: | ---: | --- | ---: |
| [CX23](https://www.hetzner.com/cloud/cost-optimized/) | 5,99 € | 0 € | 20 TB | 150 Mbit/s |
| [AX42](https://www.hetzner.com/dedicated-rootserver/ax42/) | 99 € | 49 € | Unbegrenzt am 1-Gbit-Port | 800 Mbit/s |
| AX42 mit [10G-Option](https://docs.hetzner.com/robot/dedicated-server/dedicated-server-hardware/price-server-addons/) | ab 142 € | ab 49 € | 20 TB | 7.000 Mbit/s |

Die 10G-Rechnung setzt eine kompatible Neubestellung voraus. [Anschluss und mögliche Hardwarekosten](https://docs.hetzner.com/robot/dedicated-server/network/10g-uplink/) vorab prüfen. Hetzner zählt [ausgehenden Traffic](https://docs.hetzner.com/robot/general/traffic/). Zusätzliches Volumen ist mit 1 €/TB angesetzt. Das bisherige Rechenbeispiel mit 0,01 €/GB entsprach 10 €/TB. Über den Preis je TB allein lassen sich die Kosten einer Lastspitze nicht vorhersagen.

Die [Cloud-FAQ](https://docs.hetzner.com/cloud/technical-details/faq/) nennt typischerweise 300 bis 500 Mbit/s ohne Garantie. Ein Relay empfängt und sendet gleichzeitig. Im Pilotversuch kalkulieren wir vorsichtig mit 150 Mbit/s je Richtung und müssen Durchsatz, Paketverlust, CPU und Latenz bei parallelen HTTPS- und TURN-Sitzungen messen. Die Slots im Rechner entstehen aus der Bandbreite, keine feste Nutzerzahl pro Server.

### Nutzungsprofile

Je aktivem Haushalt summieren wir die Stunden aller außer Haus genutzten Geräte. GB pro Monat = Stunden × Mbit/s × 0,45 × 1,10 × Relay-Anteil. Der Aufschlag von 10 % ist eine Annahme für Protokolle und Rückverkehr. Der letzte Kostenvergleich simuliert jeweils 1.000 Haushalte desselben Typs mit einem Reserve-CX23.

| Profil | Anteil | h/Monat | Mbit/s | GB bei 20 % | GB bei 100 % | CX23 pro Haushalt bei 100 % |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Musik | 10 % | 40 | 0,32 | 1,27 | 6,34 | 0,012 € |
| Full HD | 40 % | 30 | 8 | 23,76 | 118,80 | 0,066 € |
| 4K | 20 % | 40 | 25 | 99 | 495 | 0,276 € |
| Gaming | 25 % | 40 | 50 | 198 | 990 | 0,677 € |
| Vielspieler | 5 % | 100 | 80 | 792 | 3.960 | 3,336 € |

### Monatliche CX23-Kosten für den Mix

720 Stunden pro Monat. Zur Abendspitze rechnen wir mit dem Vierfachen der mittleren Zahl gleichzeitiger Streams je Profil, jeweils aufgerundet. Ganze Streams werden nach absteigender Bitrate auf die Knoten verteilt. Ein zusätzlicher Knoten bleibt als Reserve frei. Das Monatsvolumen ist für die Abrechnung gleichmäßig über die aktiven Knoten verteilt. Bei den hier gezeigten CX23-Szenarien fällt dadurch kein Mehrtraffic an. Kleine Gruppen können durch Rundung und gleichzeitige Profilspitzen überzeichnet sein.

| Haushalte | Beide 20 % | Medien 100 %, Gaming 20 % | Beide 50 % | Beide 100 % |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 17,97 € | 23,96 € | 29,95 € | 41,93 € |
| 500 | 41,93 € | 71,88 € | 83,86 € | 161,73 € |
| 1.000 | 71,88 € | 131,78 € | 161,73 € | 311,48 € |
| 5.000 | 311,48 € | 610,98 € | 766,72 € | 1.521,46 € |
| 10.000 | 616,97 € | 1.209,98 € | 1.521,46 € | 3.036,93 € |

Bei 1.000 Haushalten und 20 % entstehen 118,53 TB ausgehend und etwa 1,56 Gbit/s in der Spitze. Die Kosten der 11 aktiven CX23 und einer Reserve betragen 71,88 €. Mit nur 100 Mbit/s pro Richtung steigt das auf 113,81 €, bei 250 Mbit/s sinkt es auf 47,92 €. Zwei aktive AX42 mit 1 Gbit/s und eine Reserve kosten 297 € monatlich und 147 € einmalig. Beim 10G-Modell fallen für einen aktiven und einen Reserveknoten mindestens 284 € Grundkosten sowie 98,53 € Mehrtraffic an. Die Einrichtung kostet mindestens 98 €.

### Entscheidung für den Pilotbetrieb

Für einen kleinen technischen Test mit zwei CX23 starten und bei 100 Haushalten im gemischten 20-Prozent-Szenario einen dritten Knoten vorsehen. Der zweite und dritte Knoten helfen nur, wenn der Verbindungsdienst die Sitzungen verteilen und nach einem Ausfall neu zuweisen kann. Vor Ausbau die real verfügbare Bandbreite und Vertragsbedingungen für den dauerhaften Betrieb prüfen. Bei mehreren Hundert Cloud-Instanzen sind Kontingente und Betrieb eigene Kostenfaktoren. Die großen Szenarien sind rechnerische Hochrechnungen.

Für die erste Budgetplanung alle über den HTTP-Tunnel transportierten Filme und Musikstücke mit 100 % ansetzen. Den Anteil direkter Spielverbindungen messen. Beim Mischszenario ergeben sich rund 0,13 € monatliche Relay-Kosten je Haushalt bei 1.000 Haushalten. Bei überwiegend intensiver Nutzung kann allein der Relay-Betrieb mehrere Euro je Haushalt kosten. Erst mit echten Lastdaten Kontingente für weitergeleitetes Volumen festlegen. Unbegrenzte Direktverbindungen beibehalten. Vermittlung, Authentifizierung, Datenbank, Offsite-Backups, Monitoring, Personal, Zahlungsabwicklung und Steuern gehören in eine separate Gesamtkalkulation.

## Vor einer öffentlichen Beta

- Den Wiederherstellungsschlüssel beim Nutzer aufbewahren. Einen Verlustfall erklären und vorab testen. Sicherungen dürfen auf einem neuen Host ohne den alten Server wiederherstellbar sein.
- Kopplung widerrufen, ausgeschiedene Geräte sperren, manipulierte Sicherungen ablehnen und fehlgeschlagene Uploads sichtbar machen.
- Kostenobergrenzen, Missbrauchsschutz, Speicherort, Löschfristen, Export, Kündigung und Verantwortlichkeiten veröffentlichen. Zahlungen erst nach Festlegung des Betreibers und Freigabe des Angebots aktivieren.
- Eine externe Verbindung mit zwei echten Netzen, hinter CGNAT und bei ausgefallener Vermittlung testen. Ein funktionierender lokaler HTTPS-Test ist dafür kein Nachweis.
