# TYKUN Devices for Home Assistant

Custom integration (domain `hrv_station`) for TYKUN devices: the **HRV Station** (ESP32-S3 touch station driving a Lifebreath HRV) and, from 1.3.0, the **Energy Monitor** (see below). Shown as *TYKUN Devices* in Home Assistant from 1.3.0; it was named *HRV Station* before, same integration, nothing to redo. Home Assistant finds the station on the LAN, you type the 6-digit code shown on its screen, and the entities appear. No MQTT broker, certificate, HA user or ACL.

- Discovery by mDNS (`_hrvstation._tcp`), or add by IP when mDNS is blocked.
- Local polling every 10 s over the station's HTTP API v1. LAN only.
- Needs station firmware **4.6.0 or later** (API 1) with *Home Assistant link: Direct*.

## Install

1. Home Assistant → **Settings → Marketplace** (HACS on older versions) → add this repository by link: `https://github.com/ggrt21/hrv-station-ha`, type *Integration*.
2. Install **TYKUN Devices** (*HRV Station* before 1.3.0), then **restart Home Assistant** (Settings → System → Restart). The *Discovered* card only appears after a restart.
3. **Settings → Devices & services**: a *Discovered* card shows **HRV Station 81b6c4**. Click **Add**, then type the code shown on the station screen (it expires after 2 minutes).
   Not discovered, or you skipped the restart? **Add integration → TYKUN Devices** and type the station's IP. This works even while a Discovered card for the station is open; the card closes once paired.

If the station says it is already paired, press **Forget Home Assistant** on the station (Settings › Connection › Home Assistant) and start again.

## Entities

| Entity | Type | Notes |
|---|---|---|
| `select.hrv_station_control` | select | Auto / Manual |
| `select.hrv_station_duty` | select | 12 options from the station |
| `select.hrv_station_speed` | select | 1–4, Max |
| `select.hrv_station_boost` | select | Off, 15–60 min |
| `switch.hrv_station_off` | switch | **on = the unit is off** (Manual Off; always off in Auto) |
| `sensor.hrv_station_indoor_temperature` | °C | long-term statistics |
| `sensor.hrv_station_indoor_humidity` | % | long-term statistics |
| `sensor.hrv_station_outdoor_temperature` | °C | unknown when the station has no valid reading |
| `sensor.hrv_station_hrv_state` | text | e.g. `Recirculate`, `speed 2` |
| `sensor.hrv_station_hrv_reason` | text | why the unit runs this way |
| `sensor.hrv_station_running` | enum | `off`, `stopped`, `exchange`, `recirc`, `max`, `defrost` (fw 4.6.3+) — use this in templates. A value newer than the integration shows as `unknown` (one warning in the log) |
| `sensor.hrv_station_peak` | text | `none`, `upcoming`, `eco`, `event`; attribute `events` = peak events stored on the station |
| `sensor.hrv_station_schedule` | text | `off`, `on`, `running`, `overridden` |
| `sensor.hrv_station_boost_left` | min | |
| `sensor.hrv_station_firmware` | diagnostic | |
| `sensor.hrv_station_last_command` | diagnostic | last command and its result |

Select options come from the station, so new options need no integration update. When the station refuses a command (for example *Auto is selected (Manual required)*), Home Assistant shows the station's reason and the entity stays as it was; Last command shows the refusal at once. The station takes one command every 2 s.

Changing the speed or duty while the unit is off turns it back on (same as on the station screen). Home Assistant then shows a notification saying so, in Home Assistant's language (Settings > System > General).

Entities become unavailable after one failed poll and come back on the next good one. If the station is forgotten or paired elsewhere, Home Assistant asks you to re-pair; entities and automations are kept.

## Services

`hrv_station.set_peak` stores a peak event on the station; the station stops the unit during the event and keeps it through reboots and Wi-Fi drops. `hrv_station.cancel_peak` removes the event with that start (does nothing if none). Both return `{"changed": true|false}`.

```yaml
action: hrv_station.set_peak
data:
  start: "{{ states('sensor.pointe_hq_debut') }}"
  end: "{{ states('sensor.pointe_hq_fin') }}"
```

Times need an offset or are taken as Home Assistant's local time. The station refuses (with its reason): Accept peak events off, clock not set, end not after start, longer than 12 h, already over, more than 7 days ahead, peak list full (4 events). Peak writes are limited to 5 in a row, then one every 12 s.

## Energy monitor (1.3.0+)

The same integration also handles the **Energy Monitor**: an ESP32 + PZEM-004T on one breaker, with a small LCD. It announces the same mDNS service with TXT `kind=energy` and pairs the same way (code on its LCD). Install 1.3.0 or later **before** putting a monitor on the network: older versions don't know `kind` and would offer it as an HRV Station.

| Entity | Unit | Notes |
|---|---|---|
| `sensor.energy_monitor_voltage` | V | |
| `sensor.energy_monitor_current` | A | |
| `sensor.energy_monitor_power` | W | |
| `sensor.energy_monitor_energy` | kWh | `total_increasing`: pick it in Settings → Dashboards → Energy |
| `sensor.energy_monitor_frequency` | Hz | |
| `sensor.energy_monitor_power_factor` | — | 0–1 |
| `sensor.energy_monitor_wifi_signal` | dBm | diagnostic |
| `sensor.energy_monitor_firmware` | | diagnostic |

The six measurements are unavailable while the monitor reports its meter as not answering (`pzem_ok` false). A second monitor gets `_2` ids. The monitor has no commands and no peak events: `set_peak` / `cancel_peak` only look at HRV Stations, so adding a monitor does not make `config_entry_id` required. A device with a kind this version does not know is refused ("update the integration").

Device API: `GET /api/v1/info` (with `"kind":"energy"`), pairing as the station, `GET /api/v1/state` → `pzem_ok`, `voltage`, `current`, `power`, `energy_wh`, `frequency`, `pf`, `rssi`, `fw`.

## Coming from the MQTT version

1. On the station, set *Home Assistant link* to **Direct**. It removes its MQTT discovery entries.
2. In Home Assistant, delete the old MQTT device *HRV Station* if it is still listed, **before** adding this integration — otherwise the new entities get `_2` ids.
3. Install and pair as above. Entity ids are the same as the MQTT version, so dashboards, template helpers and history keep working. Check the device's area.
4. Replace `mqtt.publish` to `hrvstation/<id>/peak/set` with `hrv_station.set_peak` / `cancel_peak`. Automations that cleared retained peak messages are no longer needed.

## Security

The API is plain HTTP on the LAN. The token proves the request comes from the paired Home Assistant and controls only this station. **Never port-forward the station.** The token is stored in the config entry and is redacted from diagnostics; it is never logged.

## Development

```bash
pip install -r requirements_test.txt
pytest
```

Tests run against an in-memory fake of the station API (`tests/fake_station.py`).

## Licence

Apache-2.0. See [LICENSE](LICENSE).
