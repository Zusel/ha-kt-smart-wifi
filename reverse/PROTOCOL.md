# KT Smart WiFi – lokales Protokoll

Quelle: statische Analyse von `com.ktapp.wifi` 2.3.8 (Versionscode 78), dekompiliert mit jadx 1.5.7.
**Stand:** aus dem Code gelesen. Am 2026-12-31 an einer echten Steckdose (Typ 1, "Wi-Fi SOCKET") bestätigt:
Kopplung per ESPTouch, Suche (1035), Status (1292), Schalten (1291) und die unten genannten Leseabfragen.

## Transport

| Zweck | Weg |
|---|---|
| Suche im LAN | UDP 28530 (App lauscht selbst auch auf 28530) |
| Schalten im LAN-Modus der App (ohne Konto) | TCP 28536 an die IP der Steckdose |
| Schalten mit Konto | gemeinsame Sendefunktion `y0.c.d`, LAN/Cloud-Auswahl dort noch nicht im Detail geprüft |
| Kopplung im AP-Modus | TCP 28536 an `192.168.4.1` |
| Cloud | `iot.kangtai.com.cn:27531` (TCP) |

## Paketaufbau (alle Zahlen Big Endian)

Kopf, 18 Byte, unverschlüsselt:

| Offset | Länge | Inhalt |
|---|---|---|
| 0 | 1 | Version, immer `02` |
| 1 | 1 | in allen gelesenen App-Anfragen `02`; Antworten auf UDP werden nur mit `03` akzeptiert (Kopf beginnt mit 515 = `02 03`) |
| 2 | 1 | `00` |
| 3 | 1 | Gerätetyp |
| 4 | 6 | MAC Absender (Reihenfolge aus dem Sendecode) |
| 10 | 6 | MAC Ziel, Broadcast `FF:FF:FF:FF:FF:FF` |
| 16 | 2 | Länge der verschlüsselten Nutzlast |

In TCP-Antworten steht die MAC der Steckdose im Absenderfeld (Offset 4), Byte 1 ist `03` (am Gerät gesehen).

Nutzlast: AES/CBC/PKCS5Padding, IV = Schlüssel (16 ASCII-Zeichen).

| Offset | Länge | Anfrage | Antwort |
|---|---|---|---|
| 0 | 2 | laufende Nummer | laufende Nummer (Zuordnung) |
| 2 | 2 | `0001` | `0009` (am Gerät gesehen) |
| 4 | 2 | `4B54` ("KT", 19284) | `4249` (am Gerät gesehen, nicht `4B54`) |
| 6 | 2 | Befehl | Befehl |
| 8 | 1 | erstes Datenbyte | Ergebnis (0 = OK) |
| 9 | n | weitere Daten | Daten |

## Schlüssel

- **Standardschlüssel:** fest in der App, für alle gleich (`APP_KEY` in `const.py`). Für Suche und Kopplung.
- **Geräteschlüssel:** steht in der Suchantwort und gilt danach für Status und Schalten im LAN.
  Bei der getesteten, frisch gekoppelten Steckdose ohne KT-Konto ist er **gleich dem Standardschlüssel**.
- **Cloud-Schlüssel:** wird beim Login ausgehandelt, für LAN nicht nötig.

Folge: Wer im selben Netz ist und den Standardschlüssel kennt, kann sich vermutlich den
Geräteschlüssel holen und schalten. Steckdose möglichst in ein getrenntes IoT-Netz.

## Befehle

| Dez | Hex | Bedeutung | Daten |
|---|---|---|---|
| 1035 | 040B | Suche | Antwort: MAC(6), IP(4), Schlüssellänge(1), Schlüssel, Namenslänge(1), Name |
| 1048 | 0418 | WLAN-Daten setzen (AP-Modus) | SSID(32, mit 0 aufgefüllt), Passwort(64), 7 × 0 |
| 1291 | 050B | Schalten | 1 = an, 0 = aus |
| 1292 | 050C | Status abfragen | Antwort: Zustand(1), Parameter |
| 1293 | 050D | von der App als unaufgeforderte Meldung behandelt | vermutlich Zustandsänderung |
| 1047 | 0417 | `setGWSetDef`, vermutlich Werksreset | **nicht testen** |
| 1037 | 040D | Keep-Alive per UDP | Unix-Zeit(8); Antwort: Intervall(2) = 30 s |
| 1040 | 0410 | Geräteinfo lesen | Antwort, 20 Byte: Firmware(3, z. B. `01 01 06` = 1.1.6), Rest unklar |
| 1294 | 050E | Timer lesen | Antwort: je 8 Byte, siehe unten |
| 1295 | 050F | Timer anlegen | Eintrag wie unten mit Nummer 0; Antwort enthält die vergebene Nummer |
| 1296 | 0510 | Timer löschen | Nummer(1) |
| 1297 | 0511 | Timer ändern | nicht getestet |
| 1298 | 0512 | Countdown lesen | Antwort, 8 Byte: Nummer(1, 0 = keiner), Restsekunden(2), Befehl(1), Rest(4) |
| 1299 | 0513 | Countdown starten | Nummer 0(1), Sekunden(2), Befehl(1), 4 × 0 |
| 1300 | 0514 | Countdown löschen | Nummer(1) |
| 1301 | 0515 | Anwesenheitssimulation lesen | Antwort, 22 Byte: Nummer(1, 0 = keine), von(8), bis(8), Intervall(1), Rest(4) |
| 1302 | 0516 | Anwesenheitssimulation anlegen | Nummer 0(1), von(8), bis(8), Intervall(1); Antwort wie 1301 |
| 1303 | 0517 | Anwesenheitssimulation löschen | Nummer(1) |

1037, 1040, 1294 bis 1296, 1298 bis 1303 sind am Gerät getestet; Status und Schalten gehen auch per UDP. Messwerte wie Leistung oder Verbrauch gibt es bei Typ 1 nicht.

Timer: Nummer(1), Merker(1), Stunde(1), Minute(1), Befehl(1: 1 = an, 0 = aus), 3 × 0. Die Zeiten sind **UTC**.
Merker: Bit 7 = aktiv, Bit 0 bis 6 = Sonntag bis Samstag. Die Steckdose führt Timer selbst aus; ihre
Uhr ging im Test richtig (Auslösung wenige Sekunden nach der vollen Minute).

Anwesenheitssimulation: von und bis in Unix-Sekunden, Intervall in Minuten (laut App 1 bis 60).
Am Gerät getestet (8 Minuten, Intervall 1): Die Steckdose schaltet zu Beginn ein und wechselt dann genau im
Intervall, nicht zufällig. Am Ende war sie aus. Der Eintrag bleibt nach Ablauf gespeichert, bis er gelöscht
wird. Andere Intervalle sind nicht getestet.

Meldungen von sich aus (1293) kamen im Test nicht, weder beim Schalten über das Netz noch beim Ablauf eines
Countdowns, auch nicht nach Keep-Alive. Der Knopf am Gerät ist nicht getestet. Es bleibt beim Abfragen.

Gerätetypen 1, 2, 6, 11, 12, 14, 16, 33–36 heißen in der App "Wi-Fi Switch".

## Kopplung

- **Quick Mode:** ESPTouch v1 von Espressif (Log-Text der App: "Esptouch 2.3.7"; Code in `h4`, `i4`, `k4`, `l4`, `m4`).
  Die Steckdose öffnet dabei kein eigenes WLAN, sondern liest SSID und Passwort aus den **Längen** von
  UDP-Broadcasts an `255.255.255.255:7001`.
  - Ablauf: 2 s Startfolge (515, 514, 513, 512 Byte), 4 s Daten, im Wechsel für 20 s; 8 ms Abstand.
  - Antwort der Steckdose an UDP 18266, 11 Byte: Länge(SSID)+Länge(Passwort)+9, MAC(6), IP(4).
  - Die App wartet insgesamt höchstens 70 s, danach sucht sie die Steckdose mit Befehl 1035.
  - Nachbau: `custom_components/kt_smart_wifi/esptouch.py`, gegen die kompilierten Original-Klassen geprüft.
  - Die Zugangsdaten sind nicht geschützt: Wer den Funkverkehr mitschneidet, kann sie auslesen.
  - Der ältere Hi-Flying-Code (`com.example.smartlinklib`) ist in der App, wird aber nicht zum Koppeln benutzt.
- **AP Mode:** Hotspot `Smart-XXXXXX`, Adresse `192.168.4.1`. Laut App erst ab Firmware V1.0.3.
- Nur 2,4 GHz. Bluetooth-Berechtigungen hat die App nicht.

ESPTouch und die Adresse `192.168.4.1` sprechen klar für einen Espressif-Chip (ESP8266/ESP32).
Am Gerät geprüft ist das nicht.
