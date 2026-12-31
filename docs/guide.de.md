# HB-RF-ETH in Home Assistant

[English](guide.md) · [Projekt-README](../README.md) · [Projekt unterstützen](../README.md#support-the-project)

## Installieren und verbinden

Voraussetzungen sind Home Assistant ab 2026.12.0 und Gateway-Firmware ab
2.4.0. Installiere **HB-RF-ETH** aus dem Home-Assistant-Marketplace (zu
finden unter *Hubs & Protokolle › Smart-Home-Hubs*), füge
`Xerolux/hb-rf-eth-hass` dort oder in HACS als benutzerdefiniertes Repository
der Kategorie **Integration** hinzu, oder entpacke das Release-ZIP so, dass
`manifest.json` direkt in `<config>/custom_components/hb_rf_eth/` liegt.
Starte Home Assistant neu, wenn eine Reparatur dazu auffordert.

Öffne **Einstellungen → Geräte & Dienste** und bestätige das gefundene
Gateway. Falls es dort nicht erscheint, wähle **Integration hinzufügen →
HB-RF-ETH** und gib die IP-Adresse oder den mDNS-Namen ein. Verwende die
Zugangsdaten der Gateway-Weboberfläche.

## Entferntes Gateway über Tailscale verbinden

Betreibe am Gateway-Standort einen [Tailscale-Subnet-Router](https://tailscale.com/docs/features/subnet-routers).
Gib die LAN-Adresse als Einzelroute oder das passende Subnetz frei.
Genehmige die Route in Tailscale und erlaube Home Assistant den Zugriff auf
den HTTP-Port des Gateways. Der Home-Assistant-Prozess muss diese Route
nutzen können. Füge jedes Gateway manuell über seine LAN-IP hinzu.

Wenn ein Tailscale-Knoten HTTP an das Gateway weiterleitet, verwende seine
Tailscale-IP oder seinen MagicDNS-Namen. Gib bei einem abweichenden Port
auch den Port an. Trage die Adresse ohne HTTP-Präfix ein und verwende pro
Gateway eine eigene Adresse oder einen eigenen Port. Die Integration nutzt
diese Verbindung für REST-Status und Aktionen. Eine CCU oder OpenCCU
braucht einen eigenen Netzwerkpfad zur Funkschnittstelle des Gateways.

## Adresse oder Passwort ändern

Öffne **Neu konfigurieren** am Integrationseintrag und gib die aktuelle
IP-Adresse oder den Hostnamen ein. Lasse das Passwortfeld leer, um das
gespeicherte Passwort zu verwenden. Wenn das Gateway das gespeicherte
Passwort ablehnt, fordert Home Assistant zur erneuten Anmeldung auf. Beim
Adresswechsel behält die Integration die bestehenden Entitäts-IDs bei.

## Entitäten über REST oder MQTT

- **REST-Entitäten:** Die Integration zeigt Ethernet- und CCU-Verbindung,
  CPU- und Speicherauslastung, Laufzeit sowie Firmware- und WebUI-Updates.
  Das Abfrageintervall liegt bei 10–300 Sekunden und standardmäßig bei 30 Sekunden.
- **Nur Dienste:** Aktiviere diese Option, wenn das Gateway bereits
  Entitäten über MQTT-Discovery bereitstellt. Diese findest du unter der
  MQTT-Integration. Backup, Wiederherstellung, Log-Download, Neustart und
  Update-Suche bleiben über HB-RF-ETH verfügbar. Für einen vorhandenen
  REST-Geräteeintrag wird alle zehn Minuten ausschließlich sysinfo gelesen,
  um die Gerätedaten zu aktualisieren, sofern Abfragen in Home Assistant nicht
  deaktiviert sind. Keine doppelten Entitäten oder vollständigen REST-Abfragen;
  ein von Anfang an im Dienste-Modus eingerichteter Eintrag wird nicht regelmäßig abgefragt.

## Aktionen und Fehlersuche

- **Backup und Wiederherstellung:** Backups liegen in
  `<config>/hb_rf_eth_backups/` und enthalten Zugangsdaten und Zertifikate.
  Gib zum Wiederherstellen den Namen der JSON-Datei aus diesem Ordner ein.
- **Aktionsziel:** Wähle das Gateway-Gerät oder eine seiner Entitäten.
  Bei genau einem geladenen HB-RF-ETH-Gateway ist das Ziel optional.
- **Systemlog:** Aktiviere zuerst die Log-Aufzeichnung in der WebUI.
- **Unbekannte Update-Version:** Führe **Nach Updates suchen** aus. Wenn
  die Suche übersprungen wurde oder fehlgeschlagen ist, prüfe die Attribute
  `update_check_status` und `update_check_reason`. Firmware und WebUI
  aktualisierst du über ihre jeweilige Update-Entität.
- **Gateway offline:** Ein nicht erreichbares Gateway wird einmal auf
  Info-Ebene geloggt (`… is unavailable`) und einmal, wenn es wieder
  erreichbar ist (`… recovered`); seine Entitäten sind währenddessen nicht
  verfügbar. Prüfe die Adresse unter **Neu konfigurieren**. Ein Fehler im
  Log bedeutet: Das Gateway antwortet, aber mit einem HTTP-Fehler oder nicht
  mit verwertbaren Daten.
