# V91 Agathon File-Transport (2026-11-29)

Bezug: Issue #24 Stufe 2, Wortlaut „Austausch über dokumentierte, austauschbare Transportadapter; lokaler Kern arbeitet ohne Netz". PR: File-Transport-Adapter.

## Was geliefert wurde

`src/v91/transport.py` implementiert `FileTransport`, den zweiten Adapter für das bestehende `PeerTransport`-Vertrag aus `peer_coordination.py` (deliver/receive):

- Atomarer Schreibvorgang (NamedTemporaryFile + `os.replace`): ein Empfänger liest nie eine halb geschriebene Nachricht.
- FIFO-Auslieferung (älteste Datei zuerst), Single-Consumer-Claim: `receive()` verschiebt die Datei vor der Rückgabe aus dem Posteingang, damit zwei Empfänger dieselbe Nachricht nicht doppelt lesen (Replay-Vermeidung auf Transportseite; die verbindliche Replay-Prüfung bleibt in der PeerRegistry).
- Quarantäne statt Löschung: unlesbare oder übergroße Dateien werden in `corrupt/` isoliert (ISOLATE_NOT_DESTROY) und blockieren die Warteschlange nicht.
- Größenbegrenzung 16 KiB je Umschlag, absolute Pfade Pflicht, keine Ausführung von Nachrichtencode, keine Netzwerkklassen im Modul (Quelltext-Test verbietet socket/subprocess/urllib/eval/exec/__import__).

`tests/test_file_transport.py`: 9 Tests, darunter Roundtrip zwischen zwei unabhängigen Instanzen (kein geteilter Python-Zustand, wie zwei Prozesse auf einem Host), Fail-closed bei leerem Posteingang, Quarantäne, Fremddateien-Ignorierung, Vertrags-Gleichheit mit `InMemoryTransport`.

## Was damit bewiesen ist

- Der `PeerTransport`-Vertrag ist real austauschbar: InMemoryTransport (ein Prozess) und FileTransport (getrennte Prozesse) sind ohne Kernänderung ersetzbar.
- Getrennte lokale Prozesse können signierte Umschläge über ein Verzeichnis austausgen; die PeerRegistry-seitige Prüfung (Signatur, Ablauf, Replay, Scopes) bleibt unverändert zuständig.

## Ehrliche Grenzen (verbindlich)

- FILE != VERBINDUNG: Eine abgelieferte Datei beweist nichts über einen entfernten Peer.
- HOST != MULTI-NODE: Austausch zwischen Prozessen auf einem Host ist kein Betrieb über physische Nodes; das bleibt NICHT_GEPRUEFT bis auf echter Hardware gemessen.
- VERZEICHNIS != SICHER: Dateirechte, andere Schreiber und Manipulation außerhalb des Adapters sind Betreiberverantwortung.
- CI-Grün, lokaler Testlauf und Merge begründen keinen Produktions- oder Echtweltanspruch.
