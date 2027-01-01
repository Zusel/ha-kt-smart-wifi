# KT Smart WiFi für Home Assistant

**Der Code in diesem Repository ist KI-generiert.**

Inoffizielle Integration für WLAN-Steckdosen der App **KT Smart WiFi** (Kangtai Electric).
Sie spricht direkt über das lokale Netz mit der Steckdose, ohne Cloud und ohne Konto.

> **Status: frühe Version.** Das Protokoll wurde aus der Android-App (2.3.8) gelesen. An einer echten
> Steckdose (Typ 1) getestet sind Kopplung, Suche, Statusabfrage, Schalten und die Einrichtung in
> Home Assistant.

## Funktionen

- Neue Steckdose ins WLAN bringen (ESPTouch), ohne KT-App
- Steckdose im Netzwerk suchen oder per IP-Adresse hinzufügen
- Ein- und Ausschalten
- Status alle 10 Sekunden abfragen (auch Änderungen am Gerät selbst)
- Neue IP-Adresse der Steckdose automatisch finden
- Firmware-Version in den Geräteinfos
- Sensor für die Zahl der aktiven Timer, die in der Steckdose gespeichert sind
- Aktion **Für eine Zeit einschalten** (`kt_smart_wifi.turn_on_for`): Die Steckdose schaltet sich selbst wieder
  aus, auch wenn Home Assistant oder das WLAN zwischendurch ausfällt
- Auf Wunsch Sofortmeldungen ohne Hersteller-Cloud (siehe unten)

```yaml
action: kt_smart_wifi.turn_on_for
target:
  entity_id: switch.wi_fi_socket
data:
  duration: "00:30:00"
```

Timer, die mit der KT-App angelegt wurden, liegen in der Steckdose und schalten sie weiterhin.

Nicht unterstützt: Timer anlegen oder löschen, Funk-Gateways, Rollläden, Garagentore, Dimmer und Lampen.

<!-- ha-marketplace:exclude-start -->
## Installation

[![Repository in Home Assistant öffnen](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Zusel&repository=ha-kt-smart-wifi&category=integration)

**Marketplace** (Home Assistant ab 2026.11) oder **HACS** (ältere Versionen): Über den Knopf oben das
Repository hinzufügen und **KT Smart WiFi** installieren. Der Marketplace braucht dafür eine
GitHub-Verbindung.

**Von Hand:** Den Ordner `custom_components/kt_smart_wifi` in den Ordner `custom_components` der
Home-Assistant-Konfiguration kopieren und Home Assistant neu starten.
<!-- ha-marketplace:exclude-end -->

## Einrichtung

1. **Einstellungen → Geräte & Dienste → Integration hinzufügen → KT Smart WiFi** öffnen.
2. **Neue Steckdose koppeln** wählen (Steckdose im Pairing-Modus, 2,4-GHz-WLAN) oder
   **Steckdose ist schon im WLAN**.

| Feld | Bedeutung |
|---|---|
| IP-Adresse | Nur nötig, wenn die Suche die Steckdose nicht findet |
| WLAN-Name (SSID) | 2,4-GHz-Netz, in das die Steckdose soll |
| WLAN-Passwort | Wird nicht gespeichert; bei offenem Netz leer lassen |
| Router-Adresse (BSSID) | Optional, kann helfen, wenn die Kopplung scheitert |

Home Assistant muss im selben Netz sein wie die Steckdose, darf aber per Kabel angeschlossen sein.
Die Kopplung benutzt die UDP-Ports 7001 und 18266, die Suche UDP 28530, das Schalten TCP 28536. Läuft Home Assistant in Docker,
braucht der Container `network_mode: host`, denn die Steckdose antwortet auf einen festen Port.

## Sofortmeldungen, ohne Hersteller-Cloud

Unter **Einstellungen → Geräte & Dienste → KT Smart WiFi → Konfigurieren** lässt sich einstellen, dass sich die
Steckdose bei Home Assistant statt beim Hersteller meldet. Home Assistant zeigt Änderungen dann sofort, auch vom
Knopf am Gerät. Die Abfrage alle 10 Sekunden läuft als Absicherung weiter.

- Die KT-App erreicht die Steckdose dann nicht mehr von unterwegs.
- Home Assistant braucht eine feste IP-Adresse und den freien TCP-Port 27531.
- **Jede Umstellung startet die Steckdose neu.** Der Strom ist einige Sekunden weg. War sie an, schaltet Home
  Assistant sie danach wieder ein. Läuft gerade „Für eine Zeit einschalten“, wird die Umstellung verschoben.
- Nach dem Einschalten kann es etwa eine Minute dauern, bis sich die Steckdose meldet.
- **Prüfen:** Die Diagnose-Anzeige „Verbindung für Sofortmeldungen“ auf der Geräteseite zeigt, ob die Steckdose
  Home Assistant wirklich erreicht. Meldet sie sich drei Minuten lang nicht, erscheint ein Hinweis unter
  **Einstellungen → System → Reparaturen**. Ist der Port schon belegt, meldet das gleich der Dialog.
- **Docker:** Mit `network_mode: host` ist nichts weiter nötig. Sonst den Port mit `27531:27531` freigeben und in der
  Option die IP-Adresse des Docker-Rechners eintragen, denn der Container kennt nur seine interne Adresse.
- Beim Ausschalten der Option oder Löschen des Eintrags wird genau der Server wieder eingetragen, der vorher in der
  Steckdose stand. Dafür muss sie erreichbar sein. Wer die Option schon mit 0.3.0 eingeschaltet hat: Diese Version
  hat den alten Server nicht gespeichert, die Steckdose bleibt dann auf Home Assistant eingestellt.
- **Sicherheit:** Home Assistant nimmt Meldungen nur von der IP-Adresse der Steckdose an. Ist die Adresse von Home
  Assistant von Hand eingetragen (Docker ohne Host-Netzwerk), kann Docker den Absender verändern. Eine Meldung von
  einer anderen Adresse löst dann nur eine Abfrage der Steckdose aus, ihr Inhalt wird nicht übernommen. Andere Geräte
  im Netz könnten den Server in der Steckdose aber ebenfalls ändern.

## Fehlersuche

- **Integration wird nicht gefunden:** Home Assistant nach dem Kopieren neu starten und die Seite neu laden.
- **Suche findet nichts:** IP-Adresse von Hand eintragen. In Docker `network_mode: host` prüfen.
- **Kopplung scheitert:** Pairing-Modus, Passwort und 2,4-GHz-Netz prüfen.
- **Steckdose schaltet von selbst:** Der Sensor zeigt, ob in ihr noch Timer aus der KT-App gespeichert sind.

## Entfernen

1. Unter **Einstellungen → Geräte & Dienste → KT Smart WiFi** beim Eintrag im Drei-Punkte-Menü **Löschen** wählen.
2. Die Integration im Marketplace oder in HACS entfernen, bei Installation von Hand den Ordner
   `custom_components/kt_smart_wifi` löschen. Danach Home Assistant neu starten.

Die Steckdose bleibt mit dem WLAN verbunden und kann neu hinzugefügt werden.

## Sicherheit

Beim Koppeln wird das WLAN-Passwort so übertragen, dass jemand in Funkreichweite es mitschneiden und
auslesen kann. Das liegt am Verfahren und ist bei der KT-App genauso. Die Integration speichert das
Passwort nicht.

Der Schlüssel des Protokolls steckt fest in der App und ist für alle gleich. Er schützt also nicht: Wer
im selben Netz ist, kann die Steckdose schalten. Ein getrenntes IoT-Netz ist sinnvoll.

## Entwicklung

Ohne Home Assistant koppeln, suchen und den Status lesen (braucht das Python-Paket
`cryptography`):

```bash
python3 tools/pair.py
python3 tools/pair.py --search
```

```bash
docker build -t kt-smart-wifi-test -f tests/Dockerfile .
docker run --rm -v "$PWD":/work:ro kt-smart-wifi-test pytest -p no:cacheprovider
ruff check . && ruff format --check .
```

## Lizenz

Copyright (C) 2026 Zusel

[GPL-3.0-or-later](LICENSE): Du darfst den Code frei nutzen, verändern und weitergeben. Wenn du ihn
oder eine veränderte Fassung weitergibst, muss der Quellcode unter derselben Lizenz offen bleiben.

Dies ist ein inoffizielles Projekt ohne Verbindung zu Kangtai Electric. Die App KT Smart WiFi gehört
ihrem Hersteller und ist nicht Teil dieses Repositorys.
