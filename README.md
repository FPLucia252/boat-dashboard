# Boat dashboard

A web dashboard for a boat, designed to run on a Raspberry Pi and read live data from **Signal K**, a **Victron Cerbo GX**, and local sensor loggers. It opens in a phone, tablet, or desktop browser and can be added to an iPhone home screen.

This project was built around one particular sailing catamaran. Several Signal K paths, device instance numbers, vessel dimensions, logger locations, and the display time zone (America/Nassau, Eastern Time) come from that installation and may need to be adapted to another boat.

## Features

- **Home:** overview of power, navigation, weather, and alerts.
- **Power:** house battery, solar charging, inverter/chargers, consumption history, and owner controls for supported Victron equipment.
- **Anchor:** map with the boat's track, estimated anchor position, swing circle, AIS targets and neighboring vessels, plus an anchor alarm.
- **Weather:** forecasts, wind, radar, pressure, tides, and sun and moon information.
- **Polars:** sailing performance against baseline and recorded polar data.
- **Refrigeration:** refrigerator and freezer temperatures and duty cycles.
- **Water:** fresh-water level, usage history, and watermaker operation.
- **Engines:** port and starboard engine information, fuel, start batteries, and generator hours.
- **Maintenance:** owner-only equipment, service intervals, issues, inventory, and spares. See [MAINTENANCE.md](MAINTENANCE.md).
- **Starlink:** internet connection status and connected clients.
- **Music:** Fusion stereo control and playback of YouTube Music, internet radio, and Pandora through the Pi's audio output.
- **Cameras:** owner-only Blink camera images and clips.
- **Reports:** links to reports and an owner logbook.
- **Owners:** device enrollment, PIN access, read-only sharing, and visitor information.

## Hardware and services

- Raspberry Pi running Linux and Python 3.11 or later.
- Signal K server on the Pi at localhost:3000, publishing GPS position, heading, wind, depth, AIS, and other navigation data.
- Victron Cerbo GX on the local network, with Modbus TCP and MQTT for some power functions; Victron data also reaches the app through Signal K.
- Local logger processes that write status and history files under the user's home directory, for example ~/power/, ~/helm-log/, ~/ais-log/, ~/wx/, ~/water/, and ~/genbatt-health/. These separate loggers are **not included** in this repository.
- Optional: refrigeration sensors, a Spectra watermaker, Starlink, a Fusion stereo, Blink cameras, and audio playback software (mpv, yt-dlp, pianobar).
- Optional: Tailscale for remote access and Pushover for alert notifications. Notifications require an external ~/pushover/pushover_send.py module.

The dashboard displays information, but some owner-only controls can command boat equipment. Do not rely on this dashboard as the sole anchor alarm or navigation system.

## Installation

Install the project in ~/boat-dashboard-app if you use the supplied systemd files.

    cp config.example config.json

Edit config.json, then run:

    python3 server.py

Open http://localhost:8088/. JSON data is at /api/data, and /healthz checks that the server responds.

Neighbor tracking and anchor maps use additional Python packages:

    python3 -m pip install numpy pandas scipy matplotlib shapely scikit-image pillow

### Run as a user service

    mkdir -p ~/.config/systemd/user
    cp boat-dashboard-app.service ~/.config/systemd/user/
    systemctl --user daemon-reload
    systemctl --user enable --now boat-dashboard-app.service

The separate boat-dashboard-anchor-alarm.service and boat-dashboard-anchor-alarm-notify.service files are for the anchor alarm. The alarm starts disarmed.

## Configuration

Copy config.example (a JSON file) to config.json. Nonempty environment variables override values in config.json. Restart the service after changing settings.

| Setting | Purpose |
|---|---|
| BOAT_NAME | Name displayed in the dashboard and home-screen app. Default: Boat dashboard. |
| BOAT_APP_PORT | HTTP port. Default: 8088. |
| BOAT_LOCAL_URL | Link shown for access on the boat network. If empty, the current browser address is used. |
| BOAT_TAILSCALE_URL | Optional private Tailscale link shown to owners. |
| BOAT_PUBLIC_URL | Optional read-only sharing link. Include the trailing slash. |
| BOAT_CERBO_HOST | Cerbo GX hostname or IP address. |
| BOAT_STARLINK_HOST | Starlink dish hostname or IP address. |
| BOAT_SSH_TARGET | user@host used by auxiliary tools that read data from the Pi. |
| BOAT_SSH_PROXY_COMMAND | Optional SSH proxy command for those tools. |
| BOAT_DEFAULT_LAT, BOAT_DEFAULT_LON, BOAT_DEFAULT_PLACE | Fallback location when live position is unavailable. Replace the example values with your own. |
| BOAT_BLINK_EMAIL | Blink account email, used by blink_login.py. |
| BOAT_NFL_ID | Optional NoForeignLand boat identifier, used to exclude your own boat from nearby-vessel results. |
| BOAT_NFL_PAYLOAD_KEY | Optional key needed to decode encoded NoForeignLand responses. |

The systemd units also read optional environment variables from ~/boat-dashboard-app/boat.env. BOAT_MAP_WORKDIR sets the working directory for auxiliary map tools (default ~/boat-dashboard-maps).

### Local data

Supply your own files as needed; the data/ directory is ignored by git.

- data/coast.json: {"ways": [[[latitude, longitude], ...]]}
- data/depth.json: {"contour_ft": 5, "contours": [], "soundings": [], "note": ""}
- data/tides.json: local tide predictions, with an events list
- data/generator.json: {"oil": {"last_change_h": 0, "last_change_date": null, "interval_h": 200}}
- data/generator-readings.seed.csv: header time_et,hours,coolant_f,oil_psi,panel_batt_v,note, followed by optional panel readings

The separate Weather tab front end (static/weather.js and static/weather.css) is not included. Supply a Weather module that defines BoatWeather, or adapt static/index.html.

### Credentials

Keep credentials out of git and restrict their file permissions with chmod 600.

- **Signal K controls:** write token in ~/wm-control/sk-token.
- **YouTube Music:** install ytmusicapi; put your own OAuth client (client_id and client_secret) in state/ytmusic_oauth_client.json and the resulting user token in state/ytmusic_auth.json.
- **Blink:** create blink-venv and install blinkpy and aiohttp there. Set BOAT_BLINK_EMAIL, then run blink-venv/bin/python blink_login.py and provide the password on standard input. Complete two-factor authentication with blink_2fa.py if required.
- **Guest Wi-Fi sharing:** optionally place the network name in state/starlink_wifi_ssid.txt and a Wi-Fi QR code in state/starlink_wifi_qr.svg.

## Access

The server listens on port 8088 on all interfaces. Review enroll.py and server.py before exposing it: Tailscale clients in the standard Tailscale address range are treated as owner connections, and some guest views are available without a login. Use a trusted local network or private VPN. Tailscale Funnel visitors receive a restricted read-only view.

## Tests

Run an individual test from the project directory:

    python3 tests/test_anchor_circle.py

The other tests/test_*.py files can be run the same way.

## License

Boat dashboard is released under the [MIT License](LICENSE). Bundled third-party components remain subject to their own licenses.
