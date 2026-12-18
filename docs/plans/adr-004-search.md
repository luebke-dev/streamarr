# ADR 004 – Suchbackend

Entschieden am 3. Juli 2026

## Entscheidung

Streamarr behält Elasticsearch für die katalogübergreifende Suche. PostgreSQL bleibt die maßgebliche Datenquelle. Änderungen an den Medien müssen in den Suchindex übernommen werden.

## Gründe

Die Suche kombiniert die Relevanz von Titeln und Originaltiteln mit Genre-Facetten, externen IDs und Filtern für Verfügbarkeit und Altersfreigaben. Ein Austausch des Suchbackends muss diese Funktionen und die Reihenfolge der Ergebnisse berücksichtigen.

## Konsequenzen

Elasticsearch benötigt eigenen Speicher und einen laufenden Indexabgleich. PostgreSQL mit Volltextindizes und `pg_trgm` könnte den Betrieb kleiner Installationen vereinfachen. Vor einem Wechsel sollen beide Varianten am selben Katalog auf Tippfehlertoleranz, Trefferqualität, Facetten, Latenz und Ressourcenbedarf geprüft werden.
