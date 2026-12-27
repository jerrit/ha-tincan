<p align="center">
  <img src="images/logo.png" alt="Tin Can for Home Assistant" width="160" />
</p>

# Tin Can for Home Assistant

A custom integration for the [Tin Can](https://tincan.kids) kids' phone. It polls the Tin Can cloud (the same API the Tin Can Android app uses) and exposes call history, device status, quiet mode, and contact requests in Home Assistant.

**Author:** Jerrit Pruyn ([@jerrit](https://github.com/jerrit))

> Unofficial. Not affiliated with or endorsed by Tin Can / Far Homes Inc. It relies on an undocumented API, which can change without notice.

## Known Limitations

- **Near-real-time call detection (mileage may vary):** Tin Can's cloud API has no WebSocket, push notification channel, or dedicated "currently ringing" endpoint, and the physical Tin Can device only exposes encrypted SIP over TLS (TCP port `5061`) on the local network without exposing call state.
  - In live testing, Tin Can typically creates the `/cdrs` record within **2–3 seconds** of an incoming call starting (initially marked `missed` until answered), so caller announcements and light-flashing *while the phone is ringing* can work — **mileage may vary** depending on Tin Can server latency and your poll interval.
  - At the default 15-second call-history poll, a new call appears roughly 3–17 seconds after ringing starts. You can lower **Call history poll interval** in **Configure** (down to **2 seconds**) for faster detection, though polling more aggressively increases API request volume and could risk throttling if Tin Can introduces rate limits in the future.
  - For guaranteed millisecond-instant triggers *during* a ring (for example, flashing lights without cloud delay), consider pairing this integration with a local hardware sensor (such as a Zigbee vibration sensor under the phone or an ESPHome sound sensor).
- **No audio, ringtone, or voicemail playback controls:** The Tin Can cloud API does not expose volume, ringtone selection, remote ringing, or voicemail audio files.
- **Telemetry lag:** Device online, Wi-Fi signal (`wifi_rssi`), and SIP status timestamps on Tin Can's backend lag behind real time (often 30–70 minutes).
- **Cloud polling & unofficial API:** At default settings, the integration makes ~6.5 requests/minute (1 call-history poll every 15s + 5 status requests every 2 minutes). Both intervals are adjustable in **Configure**. Because this relies on an undocumented API, future Tin Can app or backend changes could break it.

## Installation

### HACS (custom repository)

1. In HACS, open the menu (three dots) → **Custom repositories**.
2. Add this repository's URL, category **Integration**.
3. Install **Tin Can** and restart Home Assistant.

### Manual

1. Copy `custom_components/tincan` into your Home Assistant `config/custom_components/` directory.
2. Restart Home Assistant.

### Setup

Go to **Settings → Devices & services → Add integration → Tin Can** and sign in with the email and password you use in the Tin Can app. If the account has more than one Tin Can line, you will be asked which one to add. The password is not stored; the integration keeps the refresh token and saves the new one each time it rotates. If the session expires (refresh tokens last about 30 days), Home Assistant asks you to sign in again.

**Configure** on the integration lets you change the poll intervals:

| Option | Default | Minimum |
| --- | --- | --- |
| Call history poll interval | 15 s | 2 s |
| Status poll interval | 120 s | 30 s |

## Entities

| Platform | Entity | Description |
| --- | --- | --- |
| sensor | Last caller | Name of the other party on the most recent call, or their number, or "Unknown". Attributes include number, direction, status, duration and start time. |
| sensor | Last call status | `completed`, `missed` or `voicemail`. |
| sensor | Last call time | Start time of the most recent call. |
| sensor | Last incoming caller | Name/number of the most recent incoming caller, with full call attributes. |
| sensor | Last incoming call status | Status of the most recent incoming call. |
| sensor | Last incoming call time | Start time of the most recent incoming call. |
| sensor | Last outgoing call | Name/number of the most recent outgoing call, with full call attributes. |
| sensor | Last outgoing call status | Status of the most recent outgoing call. |
| sensor | Last outgoing call time | Start time of the most recent outgoing call. |
| sensor | Missed calls today | Missed or voicemail incoming calls since local midnight, counted from the latest page of call history. |
| sensor | Pending contact requests | Number of contacts waiting for approval. The `pending` attribute lists their `contact_id` and name. |
| sensor | Quiet mode until | When quiet mode ends, if the cloud reports it. |
| sensor | Availability | `available` or `unavailable`, from the call-hours schedule. |
| sensor | SIP status | Diagnostic. |
| sensor | Wi-Fi signal | Diagnostic, dBm. |
| sensor | Firmware version | Diagnostic. |
| binary_sensor | Device online | Connectivity. |
| binary_sensor | Quiet mode active | On while do-not-disturb is enabled. |
| binary_sensor | Call hours active | On while the schedule currently allows calls. |
| switch | Quiet mode | Turns do-not-disturb on (until turned off) or off. |
| button | Quiet mode 30 min | Quiet mode for 30 minutes. |
| button | Quiet mode 1 hour | Quiet mode for 1 hour. |
| button | Quiet mode until tomorrow | Quiet mode until midnight in the account time zone, matching the app. |
| button | Refresh now | Refreshes call history and status immediately. |

## Events: `tincan_call`, `tincan_incoming_call`, and `tincan_outgoing_call`

Every new call (or status change) fires both `tincan_call` (all calls) and a direction-specific event (`tincan_incoming_call` or `tincan_outgoing_call`) with the same payload.

Fired when a new call appears in call history after startup, **and again with `update: true`** if an already-seen call changes `status` (for example, when a ringing call initially marked `missed` is answered and transitions to `completed`, or goes to `voicemail`). Calls already in the history when Home Assistant starts are not announced.

| Field | Description |
| --- | --- |
| `call_id` | Unique call id. |
| `subscription_id` | Tin Can line id. |
| `device_id` | Home Assistant device id, for targeting. |
| `direction` | `incoming` or `outgoing`. |
| `call_type` | Raw value: `incoming`, `outgoing` or `missed`. |
| `status` | `completed`, `missed` or `voicemail`. |
| `update` | `false` when the call is first seen; `true` when its `status` changes on a later poll. |
| `previous_status` | Prior `status` when `update` is `true`, otherwise `null`. |
| `caller_name` | Other party's name, if known. |
| `caller_number` | Other party's number. |
| `display_caller` | Name, otherwise number, otherwise "Unknown". |
| `duration` | Seconds. |
| `start_time` | ISO-8601 UTC. |
| `other_party_is_tincan` | Whether the other party is a Tin Can. |
| `missed` | True while `status` is `missed` or `voicemail` on an incoming call. Because Tin Can may mark a ringing call `missed` until someone picks up, check `update` or wait before treating an initial event as a confirmed missed call. |

## Services

| Service | Fields |
| --- | --- |
| `tincan.set_quiet_mode` | `enabled` (required), `duration` (optional), `until` (optional, overrides duration), `config_entry_id` (optional) |
| `tincan.approve_contact` | `contact_id` (required), `config_entry_id` (optional) |
| `tincan.deny_contact` | `contact_id` (required), `config_entry_id` (optional) |
| `tincan.refresh` | `config_entry_id` (optional) |

## Automation: announce incoming calls & updates

Because Tin Can initially writes a ringing call with `status: missed` until someone answers, treat a brand-new incoming event (`update == false`) as an incoming call rather than announcing it as missed immediately:

```yaml
alias: Tin Can - announce calls
mode: queued
triggers:
  - trigger: event
    event_type: tincan_call
conditions:
  - condition: template
    value_template: "{{ trigger.event.data.direction == 'incoming' }}"
actions:
  - action: tts.speak
    target:
      entity_id: tts.home_assistant_cloud
    data:
      media_player_entity_id: media_player.living_room
      message: >-
        {% set d = trigger.event.data %}
        {% if not d.update and d.status == 'missed' and (d.duration or 0) == 0 %}
          Incoming call on the Tin Can from {{ d.display_caller }}.
        {% elif d.status == 'voicemail' %}
          {{ d.display_caller }} left a voicemail on the Tin Can.
        {% elif d.status == 'completed' %}
          The Tin Can call with {{ d.display_caller }} has ended.
        {% else %}
          Tin Can call update from {{ d.display_caller }}.
        {% endif %}
```

If you only want to announce **confirmed missed calls**, trigger on `tincan_call` (`not trigger.event.data.update` and `trigger.event.data.missed`), add a short delay (for example, 45 seconds), and verify `states('sensor.tin_can_last_call_status') == 'missed'` before speaking so answered calls are not announced as missed.

## Notes

- Device telemetry (online, Wi-Fi, SIP, firmware) is reported by the cloud with a delay, sometimes tens of minutes, so it is not real time.
- Quiet mode writes use the same request the app sends: `PATCH /subscription/{id}` with `dnd_enabled` and `dnd_until`. Turning quiet mode on without an end time sends `dnd_until: null`; the app itself always sends an end time, so check the result the first time you use the switch.
- Contact approval uses `POST /subscription/{id}/contact/{contact_id}/approve` (and `/deny`) with an empty JSON body, as the app does.

## Automation: alert on outbound call

```yaml
alias: Tin Can - alert on outbound call
mode: queued
triggers:
  - trigger: event
    event_type: tincan_outgoing_call
conditions:
  - condition: template
    value_template: "{{ not trigger.event.data.update }}"
actions:
  - action: notify.mobile_app_your_phone
    data:
      title: Tin Can Outbound Call
      message: "Tin Can is calling {{ trigger.event.data.display_caller }}."
```

## Automation: flash lights on incoming call

Filter out `update` events so the lights flash once when the call arrives rather than a second time when the call finishes:

```yaml
alias: Tin Can - flash lights on incoming call
mode: single
triggers:
  - trigger: event
    event_type: tincan_call
conditions:
  - condition: template
    value_template: >-
      {{ trigger.event.data.direction == 'incoming'
         and not trigger.event.data.update }}
actions:
  - action: light.turn_on
    target:
      entity_id: light.living_room
    data:
      flash: short
```
