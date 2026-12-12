# Streamarr Cloud Backend

Entwurf zum [Cloud-Angebot](streamarr-cloud.md). Hochverfügbarkeit ist eine Voraussetzung für den öffentlichen Pilotbetrieb. Kubernetes ist unser bevorzugter Betriebsweg für die Cloud. Für die eigene Streamarr-Installation bleibt Docker Compose der Standard. Die einzige hier bereits getestete Komponente ist die [Platzvergabe](#lokaler-test).

## Welche Ausfälle müssen wir verkraften?

Ein einzelner ausgefallener Host oder eine geplante Wartung darf weder das Projektkonto noch die Vermittlung dauerhaft blockieren. Drei unabhängige Ausfallbereiche in einer Region einplanen. Wo es nur getrennte Hosts gibt, gilt die Aussage nur für den Hostausfall. Den Ausfall einer ganzen Region deckt die erste Stufe nicht ab.

| Ausfall | Gewünschtes Verhalten | Abnahmeziel unter Last |
| --- | --- | --- |
| API-Pod oder Ingress-Knoten | Andere Replik übernimmt wiederholbare Anfragen | Neue Anfragen binnen 5 s erfolgreich |
| PostgreSQL-Primary | Schreibzugriffe kurz anhalten, sicheren Nachfolger wählen | Binnen 60 s wieder schreiben, kein bestätigter Pilotplatz verloren |
| Tunnelknoten | Bereits verbundene Reserve wird aktiv, Client verbindet neu | Binnen 10 s wieder Zugriff auf den lokalen Server |
| TURN-Knoten | Direkte Spiele laufen weiter. Betroffene Clients verbinden sich mit derselben Spielinstanz über das zweite Relay | p95 bis zum ersten neuen Bild unter 15 s |
| Gesamte Cloud | Lokale Anmeldung, eigene URLs, Wiedergabe, KI und MCP bleiben unabhängig | Lokaler Integrationstest mit blockierten Cloud-Adressen |

Alle Zeiten sind Zielwerte. Verfügbarkeit für API und für den Aufbau einer Verbindung separat von außen messen. 99,95 % pro 30 Tage entsprechen 21,6 Minuten Ausfallbudget. Abbrüche laufender Streams und Wiederanlaufzeiten separat erfassen. Ein erfolgreicher Healthcheck sagt wenig über die Wiedergabe aus.

## Rust und Zuständigkeiten

Ein Rust-Workspace mit gemeinsamen Protokolltypen und drei getrennt skalierbaren Prozessen. Tokio, Axum und tracing wie in den Downloadern, dazu Tower, rustls, serde, tokio-postgres und deadpool-postgres. Zunächst eine logische PostgreSQL-Datenbank für die Verwaltung.

| Prozess | Aufgabe | Grenzen |
| --- | --- | --- |
| cloud-api | Haushalte, Pilot, Kopplung, Berechtigungen, Backup-Metadaten und kurzlebige Verbindungsdaten | Keine Videoübertragung, begrenzte Pools, Fristen und Ratenlimits |
| cloud-worker | Benachrichtigungen, Bereinigung, später Zahlungsabgleich | Aufgaben per FOR UPDATE SKIP LOCKED kurz reservieren, externe Arbeit nach Commit, abgelaufene Reservierungen erneut zustellen |
| cloud-edge | Ausgehende Tunnel der Installationen und Weiterleitung zum Streamarr-Gateway | Pro Verbindung und Haushalt begrenzte Puffer und Datenraten, langsame Empfänger bremsen nur ihren eigenen Datenstrom |
| coturn | WebRTC-Relay für Lightrays bei Bedarf | Eigene öffentliche Adressen, Ports und Bandbreitenbudgets |

### Verwaltung und Kopplung

1. Cloud-Anmeldung über einen redundanten OIDC-Anbieter. Identität über Aussteller und Subject, Mitgliedschaften über Haushalt. Die [lokale Anmeldung](../../backend/src/streamarr/auth/) und lokale Gruppenrechte bleiben maßgeblich für Medien und Spiele.
2. POST /v1/households mit Idempotenzschlüssel. Im Pilot gilt ein Platz je Haushalt. Für den Pilot nur einen Haushalt pro verifiziertem Eigentümer erlauben. Eindeutigkeit in der Datenbank durchsetzen. Gerätewechsel, erneute Kopplung und Löschung setzen den historischen Zähler nicht zurück.
3. Der lokale Administrator startet POST /v1/pairings mit einem lokal erzeugten öffentlichen Schlüssel. Der angemeldete Eigentümer bestätigt den kurzlebigen Einmalcode und den Schlüsselfingerabdruck. Der lokale Server signiert eine Challenge. Erst nach beiden Bestätigungen die Installation atomar binden. Fehlversuche begrenzen, Code nur gehasht speichern, Schlüsselwechsel und Widerruf protokollieren.
4. POST /v1/installations/{id}/leases prüft Schlüsselbesitz und Haushalt. Signierte, an Installation und Zweck gebundene Freigaben lokal am Edge prüfen. Als Startwert fünf Minuten Laufzeit, nach zwei Minuten mit Zufallsversatz erneuern. Widerruf aktiv verteilen. Bei abgelaufener Freigabe den Cloud-Zugang schließen. Die eigene URL bleibt erreichbar.
5. POST /v1/backups vergibt eine kurze Upload-Freigabe für genau ein Objekt mit Größenlimit. [Einstellungen](../../backend/src/streamarr/api/v1/backups.py) ohne Geheimnisse exportieren, lokal authentifiziert verschlüsseln, direkt in redundant gespeicherten Objektspeicher übertragen. Wiederherstellungsschlüssel beim Nutzer. Prüfsumme, Formatversion und Vorschau vor dem Einspielen prüfen.

Dauerhafte Tabellen für Identitäten, Haushalte, Installationsschlüssel, Pilotvergaben, Berechtigungen, Sicherungen und aggregierte Nutzung. Änderung und zugehöriges Ereignis gemeinsam in einer Transaktion speichern. Empfänger deduplizieren anhand der Ereignis-ID. Spätere Zahlungsereignisse zusätzlich über Anbieter und Ereignis-ID absichern. Die lokalen Serverabos bleiben getrennt. Bei Platz 100 schließt die Vergabe. Keine Zahlung ohne ausdrückliche Buchung, keine Cloud-Pflicht für KI oder MCP.

### Fernzugriff und Parallelität

Der Connector öffnet zwei authentifizierte, ausgehende Tunnel zu unterschiedlichen Knoten. Ein konsistentes Hashverfahren ordnet Installationen einem Knotenpaar zu. Beide halten ihre Verbindungen lokal. Für neue Anfragen bevorzugt der Eingang den primären Knoten und nutzt bei Ausfall die Reserve. Eine Verbindung trägt eine Generation, damit eine verspätete Abmeldung keine neuere Route entfernt. Beim Wechsel der Knotenzuordnung zuerst neue Tunnel aufbauen. Keine globale Schreiboperation je Heartbeat.

Der Eingang liest den öffentlichen Hostnamen per SNI und leitet TLS zum lokalen Gateway durch. Zertifikatsausstellung, Erneuerung und Verhalten bei fehlendem SNI vor Freigabe testen. Der private TLS-Schlüssel bleibt lokal. Die Cloud sieht Verbindungsmetadaten und Volumen. Nur das fest konfigurierte Streamarr-Gateway ist Ziel. Anfragen über den Tunnel gelten lokal als extern. Client-IP nur von einem authentifizierten Proxy übernehmen, lokale Vertrauensregeln und Admin-Endpunkte gegen Umgehung prüfen. Bestehende HTTPS-, WebSocket- und Range-Anfragen über denselben Weg testen.

10.000 Installationen mit je zwei Tunneln und 30 Sekunden Intervall ergeben rund 667 Heartbeats pro Sekunde. Das ist eine Rechengröße für den Lasttest. Volumen in Intervallen mit eindeutiger Sequenz melden. Für harte Limits kleine Kontingente pro Knoten vorab reservieren. Keine Datenbankabfrage pro Paket. Warteschlangen, offene Streams, Dateideskriptoren und Puffer begrenzen. Bei Überlast neue Streams fair pro Haushalt ablehnen. Wiederverbindungen mit zufällig gestaffelten Pausen. Skalierung anhand Durchsatz, Paketrate, Speicher, aktiven Verbindungen und Wartezeiten steuern.

## Betrieb auf Kubernetes

- Drei Control-Plane-Knoten mit verteiltem etcd-Quorum oder gleichwertiger verwalteter Dienst. Redundanter externer Eingang und DNS. API und Edge jeweils mindestens drei Repliken über unabhängige Hosts und Zonen verteilen, mindestens zwei Worker. Topology Spread, Readiness, PodDisruptionBudgets und geordneter Verbindungsabbau bei Updates. Auch bei Ausfall des größten Knotens muss die Restkapazität die geplante Spitzenlast tragen.
- PostgreSQL mit einem schreibenden Primary und zwei Standbys in getrennten Ausfallbereichen. Mindestens eine synchrone Bestätigung bei kritischen Writes. Vor Promotion alten Primary isolieren und nachweisen, dass der Nachfolger alle bestätigten Transaktionen besitzt. Bei unklarer Datenlage Schreibpause. [CloudNativePG beschreibt die Grenzen synchroner Replikation beim Failover](https://cloudnative-pg.io/documentation/1.27/failover/). Operator und konkrete Version erst nach Partitionstest freigeben. Verschlüsselte WAL-Archive und Basissicherungen außerhalb des Clusters, Wiederherstellung auf einen Zeitpunkt regelmäßig proben.
- Datenbankbudget über alle Repliken inklusive Updates begrenzen. Keine zentrale Redis-Abhängigkeit für den Betrieb der Tunnel. Für OIDC, Objektspeicher, Zertifikate und Schlüsselverwaltung Ausfälle separat testen. Cloud-Kosten für diese Infrastruktur zusätzlich zum [Relay-Rechner](relay-kosten.html) kalkulieren.

## Eigener TURN-Server

Betreiber können ein eigenes Relay ohne Cloud-Konto, Abo oder Cloud-Kontingent verwenden. [Compose und Helm](../docs/getting-started/installation.md#your-own-turn-server) reichen die bestehende Konfiguration an Lightrays weiter. Eigene TURN-Zugangsdaten bleiben zwischen Installation und berechtigten Clients. Kein Upload in die Cloud, auch bei einer Konfigurationssicherung.

Für die Cloud-Integration gilt die lokale Auswahl. Direkte Verbindungen bleiben bevorzugt. Bei konfiguriertem eigenem TURN darf der Client ausschließlich eigene Relay-Kandidaten erhalten. Cloud-Backups und Fernzugriff ändern diese Auswahl nicht. Ein Wechsel zum Cloud-Relay erfordert eine ausdrückliche Freigabe. Bei unerreichbarem eigenen Relay die Ursache anzeigen und keine kostenpflichtige Weiterleitung starten.

Abnahmetest für alle Clients mit blockiertem Direktweg und gesperrten Cloud-Endpunkten durchführen. Das ausgewählte ICE-Paar muss das eigene Relay nutzen. Mit aktivem Cloud-Konto wiederholen und prüfen, dass keine Cloud-Allocation und kein Relay-Verbrauch gebucht wurden.

## TURN für zwei externe Endpunkte

Bei uns laufen Lightrays im Haushalt und der Client beispielsweise im Mobilfunk. Beide müssen eine öffentliche Relay-Adresse erreichen können. HTTP-Ingress und TURN haben unterschiedliche Anforderungen.

| Kandidat | Eignung |
| --- | --- |
| [coturn](https://github.com/coturn/coturn/blob/master/docker/coturn/README.md) | Erste Wahl für den Pilot. Bereits in [Compose](../../docker-compose.yml) vorhanden. Je ein Pod pro dediziertem Relay-Knoten per DaemonSet mit Host-Netzwerk, eigener öffentlicher IP und festem Portbereich. Alternativ dieselbe Konfiguration auf separaten Hosts. |
| [STUNner](https://docs.l7mp.io/en/latest/WebRTC/) | Interessant für Medienserver im Cluster. Für öffentliche Peers müssen die publizierte Relay-Adresse und die erlaubten Peer-Netze stimmen. Die [Herstellerdokumentation](https://docs.l7mp.io/en/stable/PREMIUM_REFERENCE/) führt automatische öffentliche Relay-Adressfindung unter Member und Enterprise. Vor Auswahl Lizenz, erforderliche Funktionen und reale externe Erreichbarkeit prüfen. |

Mindestens zwei öffentliche Relay-Knoten in unterschiedlichen Ausfallbereichen. Jeder muss im Pilot die gesamte geplante Relay-Last alleine tragen können. Eigene DNS-Namen je Knoten, keine zufällige Verteilung von Folgepaketen. Eine [TURN-Allocation](https://www.rfc-editor.org/rfc/rfc8656.html#section-2) ist an den Server und die Transportverbindung gebunden. Ein neuer Pod kann sie nicht einfach fortsetzen.

1. [Lightrays](../../lightrays/src/launch.rs) baut aktuell ein TURN-Ziel aus der Konfiguration. Die bestehende ICE-Liste für mehrere Ziele mit zeitlich begrenzten Zugangsdaten erweitern. Auch den [serverseitigen Aufbau](../../lightrays/src/server.rs) und die Clients prüfen. Eigene lokale TURN-Konfiguration weiter unterstützen. Keine dauerhaften Cloud-Zugangsdaten ausliefern. Erneuerung bei langen Sitzungen testen.
2. Direktverbindungen bevorzugen. Bei Ausfall des gewählten Relays andere Kandidaten nutzen, nötigenfalls ICE neu starten oder über den vorhandenen Join mit frischem Ticket dieselbe Sitzung öffnen. Spielprozess und Spielstand bleiben auf dem Host. Während der Unterbrechung Eingaben freigeben, letztes Bild halten und Wiederverbindung anzeigen.
3. Relay-Knoten von internen Netzen isolieren. Private, lokale und Metadatenziele auch für IPv6 sperren. Kurzlebige Credentials, Quoten und Bandbreitenlimits durchsetzen. Erreichbarkeit von außen mit echter Allocation und Paketübertragung prüfen.
4. Den lokalen Bereich 49200–49220 nicht für die Cloud übernehmen. Ports je Sitzung einschließlich paralleler Kandidaten, zweiter Geräte, Wiederverbindungen und noch nicht abgelaufener Reservierungen messen. Freie Ports, ausbleibende Freigaben, Paketrate, Egress und Fehler bei Allocation alarmieren. Wartung beginnt mit einem Stopp neuer Zuweisungen. Bestehende Sitzungen möglichst auslaufen lassen.

## Umsetzung und Freigabe

1. Rust-Verwaltung mit Migrationen, OIDC, Kopplung, Pilot und verschlüsseltem Testbackup. Unter Last Primary abschalten und anschließend eine Netzpartition simulieren. Unklare Commit-Ergebnisse über denselben Schlüssel erneut anfragen. Vergaben, Ereignisse und wiederhergestellte Sicherung prüfen.
2. Tunnel mit 20.000 offenen Verbindungen testen. Einen Knoten entfernen, Wiederanlauf und Speicher messen. HTTP-Seek, WebSocket, MCP und gleichzeitige Streams über langsame und schnelle Clients prüfen.
3. coturn und STUNner mit identischem Profil vergleichen. Beide Endpunkte außerhalb des Clusters, erzwungenes Relay, WLAN und Mobilfunk, Browser, Android und Desktop. Während der Wiedergabe den aktiven Relay-Knoten abschalten. Sitzungs-ID und Prozess prüfen, Zeit bis zum nächsten dekodierten Bild, Paketverlust, CPU pro Gbit/s und Kosten erfassen. Den [Portfreigabetest](../../lightrays/README.md) mit mehr Verbindungszyklen als verfügbaren Ports wiederholen. Erst nach bestandenen Ausfalltests öffentlich starten.

## Lokaler Test

Der [Rust-Versuch](spikes/cloud-pilot/src/main.rs) verwendet drei Pools mit je vier Verbindungen zu einer einzelnen PostgreSQL-Instanz. Nur die seltene Pilotvergabe serialisiert auf einer gesperrten Zeile. Nach dem Sperren prüft die Transaktion die Haushalts-ID erneut. Zähler und Platz werden gemeinsam bestätigt oder zurückgerollt.

Für eine isolierte PostgreSQL-17-Testdatenbank auf 127.0.0.1 die Variable PILOT_TEST_DATABASE_URL setzen. Der Test legt ein zufällig benanntes Schema an und entfernt es anschließend.

```sh
cargo run --locked --manifest-path docs/plans/spikes/cloud-pilot/Cargo.toml
```

Geprüft werden 20 parallele Anfragen desselben Haushalts, ein erzwungener Schreibfehler, die lückenlose Vergabe bis Platz 99, 50 Bewerber für Platz 100 und Wiederholungen nach Schließung. Der Test misst weder Cluster-Failover noch maximalen Durchsatz.
