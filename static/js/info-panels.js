/* Boat dashboard app - js/info-panels.js: Circled-i info panels and main data polling / startup.
   Split from static/index.html (second optimization pass, Dec 22, 2026). Classic script, same global scope as the other js/ modules; load order matters. */
'use strict';
  /* ---------- circled-i info panels ----------
     Explanations moved off the main cards. Edit the text here. Each item: [bold name, text].
     The Weather tab's text comes from static/weather.js: window.weatherInfo (PassageBot-owned). */
  var INFO = {
    polars: { title: 'Polars', items: [
      ['Baseline', 'The baseline is the official example catamaran factory polar PDF (100%), predicted for a 9,250 kg lightship boat and including the 77 m\u00b2 asymmetric downwind up to 16 kt, plus the 88% cruising copy of it that PredictWind uses for routing. The plot draws the 88% baseline dashed; on a wide screen the factory polar is dotted. The table colors each cell against the 88% baseline.'],
      ['BOAT DASHBOARD recorded', 'The solid lines and the bold table numbers are the median speed through the water BOAT DASHBOARD actually sailed in each cell (true wind angle in 10\u00b0 steps by true wind speed in 2 kt steps), from Signal K minutes with both engines off and steady wind, speed and heading. Recorded so far: Nov 8\u201319, 2026. Those speeds were logged before the paddlewheel was recalibrated on Nov 19 (about 2:10 PM ET), when its readings dropped to 0.748 of what it had been showing, so they are multiplied by 0.748 and labeled adjusted until fresh sailing logs replace them.'],
      ['Solid and thin', 'A filled dot or plain cell is solid data: 15 or more sail-only minutes. A hollow dot or dashed cell is thin: 5 to 14 minutes. Cells with fewer than 5 minutes show only the baseline, in grey. The amber wedge marks the upwind angles with no recorded data yet.'],
      ['Paddlewheel', 'Boat speed comes from the calibrated paddlewheel (speed through the water), so currents do not skew the recorded polar. The Nov 8\u201319 speeds were recorded before the Nov 19 recalibration, so they are rescaled by 0.748 until fresh sailing logs replace them.'],
      ['Best VMG', 'Diamonds mark the best upwind and downwind VMG angles for each wind speed, worked out from the 88% baseline until BOAT DASHBOARD has upwind data of its own. The Targets card lists them with the beam and run speeds.'],
      ['Live boat dot', 'When the boat is underway with the engines off, a red dot shows the current true wind angle and boat speed on the plot, with the 88% baseline target and the percent of polar. At anchor or motoring there is no dot.'],
      ['Points of sail', 'Each point of sail shows BOAT DASHBOARD against the 88% baseline (minute-weighted over cells with data), the sail-only minutes logged and whether that range is solid, thin or still needs data. Next time you sail suggests the angles and wind speeds that would fill the most empty cells.']
    ] },
    home: { title: 'Home', items: [
      ['Modes', 'Home changes with the boat mode: at anchor, underway or dock. Tap the mode pill at the top to show a different mode.'],
      ['Wind', 'True wind is the 10 minute average from the boat instruments, with the gust and the direction it blows from. The buttons choose how many hours of wind history the charts show. The true wind direction chart has direction in °T along the bottom, and the height of each bar is the minutes the wind blew from that direction.'],
      ['Anchor light', 'Anchor light is the state the automatic anchor light last commanded through its relay (On from sunset to sunrise). There is no feedback from the lamp itself, so it shows what was sent, not whether the lamp is lit. Next gives the next sunset or sunrise change. It turns rust if it is after sunset and at anchor but commanded off, or if no relay command has been sent for over 5 minutes.'],
      ['Anchor', 'Distance from the refined anchor to the bow roller, corrected for where the GPS antenna sits. The pill says whether the boat is inside the 98% swing since the anchor was set.'],
      ['Battery', 'Charge is the battery state of charge in %. Current is positive when charging and negative when discharging.'],
      ['Tide', 'Tide predictions for Example anchorage B, local. Tide heights on this card are under the keel, allowing 4.5 ft draft. The ft MLLW height beside each next high or low is the NOAA prediction (datum MLLW, feet above Mean Lower Low Water) for Example region, station TEC4623, the station the local tide model is based on.'],
      ['Depth', 'Depth under the keel. Water depth is the depth under the keel plus the 4.5 ft draft.'],
      ['Stale data', 'An amber "stale" note means that reading is more than 10 minutes old; the note gives the time it was last received.']
    ] },
    power: { title: 'Power', items: [
      ['Charge and current', 'Charge is the battery state of charge. Current is the net battery current: positive when charging, negative when discharging.'],
      ['Charge projection', 'The note picks the last sunset before the battery is projected to fall below 25%. The projection uses the last three days of usage and forecast solar, adjusted for boat heading. If the battery would drop below 25% before the next sunset, it says to charge now or this evening. The dashed line on the chart projects the charge from now to 7 AM tomorrow with the same calculation, hour by hour, so it shows the daytime solar rise; the boat report uses it too. If that forecast projection is unavailable, the older typical-days method is used instead.'],
      ['Day and night', 'Both show the average current draw in amps, with the amp-hour total beside it. Day is 7 AM to 10 PM: the typical true load over that whole window on recent similar days, solar MPPT battery-side amps plus the DC output amps of the Quattro and Phoenix chargers minus the battery amps (battery amps positive when charging), (no generator charge, no watermaker run, heavy days over 1.5 times usual left out), divided by 15 hours. Night is 10 PM to 7 AM on recent quiet nights, divided by 9 hours.'],
      ['Load breakdown', 'Tap Day or Night for the usual details, plus a breakdown of battery use since the last generator charge ended. Day shows 7 AM to 10 PM; Night shows 10 PM to 7 AM. The slices run from the largest share to the smallest, with Everything else last. The per-load values are estimates. Refrigeration uses compressor run time. Starlink uses dish power. Watermaker uses running time. Inverter cooking and oven use come from Quattro output while inverting, plus inverter loss. Everything else is the measured total minus the categories above. The electric water heater is used on generator power, not from the battery, and a short line appears only when that use is detected on the last generator run.'],
      ['Charge chart', 'The solid line is the charge over the last 3 days. The dashed line is the projection from now to 7 AM tomorrow, using the same calculation as the next-charge note: the last three days of usage for each hour of the day, minus forecast solar adjusted for boat heading. If that forecast projection is unavailable, it falls back to the older method: typical use from this time of day to 10 PM on recent similar days, then typical quiet-night use from 10 PM to 7 AM. Shaded bands are night. The chart spans 4 days, ending at 7 AM tomorrow.'],
      ['Solar', 'Peak is the highest 5-minute solar power (solar amps times battery volts) in the selected range, shown beside its kWh total. Solar power now, and solar production for the chosen range. Today runs from midnight to now. Yesterday is the previous day, midnight to midnight. Last 3 days is the previous 3 full days, not counting today. Last 7 days and Last 30 days are the previous 7 and 30 full days, not counting today. Today and Yesterday are drawn as 15 minute averages, Last 3 days as hourly averages, and Last 7 days and Last 30 days as daily energy.'],
      ['Start batteries', 'Start battery voltages come from the Bluetooth battery monitors (Smart Battery Sense). Those sensors measure voltage only, and no start battery current is logged, so the charge % marked "est." is estimated from the voltage on a 12 V AGM rest-voltage table, interpolated between steps: 11.58 V 0%, 11.70 V 10%, 11.82 V 20%, 11.94 V 30%, 12.06 V 40%, 12.18 V 50%, 12.30 V 60%, 12.42 V 70%, 12.54 V 80%, 12.66 V 90% (Lifeline AGM Technical Manual), and 12.80 V or more 100% (East Penn/Deka AGM chart; the generator battery is an East Penn 8A24M). It reads high for a few hours after charging (surface charge). Above 13.0 V the voltage is not a resting voltage, so no % is shown. Port and Starboard show Charging above 13.0 V while the Orion DC-DC is On, and, above 13.0 V while the Orion is Off, the est. % (100%, since the table tops out at 100% from 12.80 V) with Resting, surface charge under it (Charging if the Orion state is unknown). The generator start battery shows Charging above 13.0 V while the generator is running, and, above 13.0 V when it is not running, the est. % (100%) with Resting, surface charge under it. At 13.0 V or below each shows the est. %. Port and Starboard are held up by the Orion DC-DC; the generator start battery is charged only by the generator.'],
      ['Generator', 'Shown in full only while the generator is running. The run timer starts at the first generator start battery reading of 13.3 V or more after an off period. Charge now is the battery charge, with the 95.5% stop. Projected to 95.5% uses the current generator charge current and the 1,200 Ah bank. Generator charge is the battery current minus the solar current. Below it are the generator AC voltage, current, frequency and input limit, the Quattro charge state and both Phoenix charger currents. When the generator is off, one line shows the next scheduled charge: the generator every 3 days, in the evening.'],
      ['Time to empty / Time to full', 'Based on a 1,200 Ah battery bank and the live battery current, smoothed over the last few readings. Time to empty: SOC × 1,200 Ah ÷ discharge current, down to 0%. While the bank is charging (positive current) it shows Time to full: (100 − SOC) × 1,200 Ah ÷ charge current, up to 100%. If the live current is missing, the Day tile\'s average draw is used. Shows -- when the current is under about 0.5 A.'],
      ['Devices', 'Four cards at the top, one per device, each with its control button (owners only; the button shows the live state and is teal while active) and its status. Quattro: the Quattro mode (On, Off, Charger only or Inverter only) with the charge stage the Quattros report, the AC output amps and watts of both Quattros together, and the DC charge current while they charge. Generator running is in this card too. Port Phoenix and Starboard Phoenix: On or Off and the charge stage each reports; output amps and watts (amps times its output volts) show only while it makes more than 1 A. The Phoenix chargers report only while they have AC power, so they read Offline when the generator is off. Orion: the Orion XS On or Off and its charge stage, output amps and watts while it makes more than 1 A, and its input voltage.'],
    ] },
    anchor: { title: 'Anchor', items: [
      ['Distance and bearing', 'Distance from the refined anchor to the bow roller, corrected for the GPS antenna position, and the bearing from the boat to the anchor in degrees true (the anchor-to-boat bearing turned 180 degrees).'],
      ['SOG', 'Speed over ground from the Garmin.'],
      ['Swing rings', 'The dashed inner ring is the 95% swing and the solid ring the 98% swing: the bow roller distance from the anchor that 95% and 98% of the positions stayed within, since the anchor was set.'],
      ['Swing circle', 'The dashed teal circle is chain reach around the same anchor as the alarm, the rode line and the drag sector. A new automatic pin is kept only when every bow fix since this anchoring began lies inside that reach. If a fit fails, the previous pin stays.'],
      ['Track', 'On the map, a thin continuous rust line traces the boat positions since the anchor was set, updating live, and a thin dark line runs from the anchor to Boat dashboard. Boat dashboard is the rust triangle, the same shape and size as the AIS boats, pointing along its heading.'],
      ['Zoom', 'The default zoom fits the swing. Zooming out goes far enough to show the neighbouring AIS boats, at least 0.5 nm from the anchor.'],
      ['AIS boats', 'Nearby AIS boats within 0.5 nm of the anchor, shown at their latest position. Names show only when zoomed in. A moving boat (over 2 kn, and not marked anchored or moored) gets a thin gray trail of its last 30 minutes. Tap a boat, or use AIS list, for its speed, range, bearing, nav status and last-seen age.'],
      ['Chart and Traffic', 'Both views show AIS boats from the boat\'s own AIS receiver, with the same icons, trails, anchor and stale markers, tap panels and AIS list. Chart adds the nautical chart overlay; Traffic shows the plain map. The choice is remembered.'],
      ['Depth', 'Depth under the keel. Water depth is the depth under the keel plus the 4.5 ft draft. Scope = rode ÷ (water depth at the boat + 4 ft bow roller height), shown as X.X:1. If a rode was entered for this anchoring, that guess is used only until there is enough swing. After that, rode is estimated from the 95th percentile of the bow-roller distance to the same anchor used for From anchor, using only this anchoring\'s track, plus the vertical drop. A single GPS spike does not set it. The estimate is capped at 250 ft (150 ft chain + 100 ft rope). An estimated Scope is marked with ~. Scope shows -- if there is no estimate yet, no starting rode, or the depth is missing.'],
      ['Anchor alarm', 'The alarm trips after the boat has been outside the alarm radius for 30 seconds. It sends a GPS lost alert when the position fix is more than 2 minutes old, and re-arms after 60 seconds back inside the radius.'],
      ['Anchor dots', 'Each anchor position is a filled dot in that boat\'s color with a white ring: rust for Boat dashboard, and each neighbor\'s own color. A neighbor\'s dot sits at the centre of her dashed swing circle.'],
      ['Chart and Satellite', 'Chart | Satellite, at the top right of the map, switches the map background between the street/chart map and Esri satellite imagery; sea marks stay on top of both. The choice is remembered.'],
      ['Alarm anchor', 'Owners can drag the anchor dot on the map to move the alarm anchor; it asks before saving. Set anchor places it at a chosen distance from the bow roller, upwind by default.'],
      ['Auto refine', 'A fresh drop starts in Manual position on the pin you set. Auto refine turns on by itself once Boat dashboard has swung through a wide enough arc (60°) and the fit is within ±15 ft, and only if the fit stays near the manual pin, the measured reach is within the rode aboard, and the alarm is not watching a possible drag. The pin comes from a heading-ray fit, a swing-circle fit, or both when they agree. If the two fits disagree, the circle is kept when it is confident, because yaw can pull the heading-ray crossing toward the bow. A captain rode guess does not block a good fit. The line under the toggle shows the wait or why it is held. Tap Manual position at any time to keep the manual pin. A new anchorage starts over in Manual position.' + ((typeof AM !== 'undefined' && AM && AM.status_text) ? ' Now: ' + AM.status_text + '.' : '')],
      ['GPS quality', 'GPS tier and accuracy come from the Garmin HDOP: under 1 Excellent, 1 to under 2 Good, 2 to 5 Fair, over 5 Poor. ±ft is HDOP × about 5 m (16 ft), an estimate, the same basis as the accuracy halo on the map. The fix method comes from the Garmin too, for example a DGNSS fix when differentially corrected. Shows GPS -- if the GPS data is missing or more than 120 s old.'],
    ] },
    fridge: { title: 'Refrigeration', items: [
      ['Expected line & thresholds', 'Dashed chart lines show expected fridge/freezer temperature for the current cabin air temperature and recorded thermostat setting. Duty badge thresholds: green = normal, amber = +15% above usual, red = +30% above usual (check for frost).'],
      ['Temperatures', 'Fridge, freezer and chest freezer temperatures, with the recorded fridge thermostat step and freezer dial. The setting is not sensed: it is what was last tapped in to match the unit.'],
      ['C and T Jumpered', 'Shown on the Fridge tile in place of the thermostat graphic while the fridge compressor is jumpered. Both factory thermostat wires are unplugged and compressor terminals C and T on the Secop 101N0212 controller are jumpered, so the fridge runs continuously at 100% duty (stock 3,000 RPM). While jumpered, the Fridge tile shows only this badge. Tap the badge to open the fridge setting and pick the thermostat step again once the jumper is removed; the thermostat graphic and duty cycle then come back.'],
      ['Duty cycle', 'Duty cycle is the most current reading: the share of time the compressor ran in the most recent window, about the last 3 hours for the Fridge and Freezer, and the last 3 temperature cycles for the Chest Freezer. Expected, and the status under it such as Normal or Trending up, compare that reading with the 24-hour baseline. Nothing here switches any equipment.'],
      ['Expected duty', 'The second line, for example "Expected 43%", is the duty cycle this unit should need right now at its current setting. The cabin temperature is factored in behind the scenes: a hotter cabin means a higher expected duty. It is learned only from clean, settled hours after the most recent recorded defrost at the current setting. The first 12 h after a setting change, defrosts, outages and obvious anomalies (such as a door left open) are left out, so frosted-up days from before a defrost are never used as the target. The chest freezer has no recorded dial or defrost, so it learns from its last 14 days.'],
      ['Learning', 'After a defrost or a setting change, the unit needs 12 h to settle and then 18 clean hours before its status is judged. From 8 clean hours the tile shows a provisional value, for example "Expected ~34% · learning". Before that it says, for example, "Expected: building at Dial 2". While learning there is no status, and an older setting or pre-defrost days are never used instead.'],
      ['Status', 'Judged only on settled hours since the last recorded defrost. Normal: within the expected range. Trending up: over several days the duty is 8% or more above expected (the last two days, or the 3-day average), or the box runs 1°F or more warmer than expected. Check for frost: the duty is 15% or more above expected over three days and today, plus a second sign. On the fridge, the compressor runs 30% or more longer than its clean baseline and the fridge is not colder than expected. On the freezers, the box is 1°F or more warmer than expected on both of the last two days.'],
      ['Charts', 'Fridge, freezer and chest freezer temperatures over the chosen time scale: 6 h, 12 h, 24 h, 48 h or 7 days (24 h by default). Each shows its High and Low.'],
      ['Expected line', 'The thin dashed line is the expected box temperature for the setting in force at each moment. It is learned from the same clean post-defrost hours and follows the cabin temperature, smoothed over 8 h for the fridge and 3 h for the freezer. It always rises and falls with the cabin at a physical rate and is never flat. A colder setting never shows a warmer expected line than a warmer setting. A setting that is still learning has no dashed line, or a provisional one, and the chart says so.'],
      ['Refrigeration health', 'All three units in one list. Each row shows the status badge (Normal, Trending up, Check for frost, or Learning while a new baseline builds), one sentence explaining why, the days since the last recorded defrost, and a 14-day sparkline of daily duty vs expected (the dotted line is expected). Tap a unit to open Daily duty vs expected, a line chart of the actual daily duty % (solid line) against the expected duty % (dashed line) over 14 or 30 days. The shaded band around expected is normal (±10%), amber dots mean the day ran more than 10% above expected and red dots 30% or more above, the hollow dot is today so far, and dashed vertical lines mark defrosts and setting changes. Below the chart: box temperature vs expected, the median compressor on-cycle and the cooling rate, compared with the baseline period.']
    ] },
    water: { title: 'Water', items: [
      ['Auto Fill', '⚠️ Auto Fill only makes water if the thru-hull valve is set to the watermaker. If it is closed or set to the head, the water maker will stall. Auto Fill is an owner-only toggle that stays on until it is turned off. While it is ON, the app starts a Fill Tank run shortly before each scheduled flush comes due (the flush time minus the estimated run hours minus 30 minutes), so the run takes the place of the flush. Between flushes it does nothing else. It holds, and the normal flush happens, if the scheduler has a run planned before that flush, the battery is under 25%, the Spectra is not idle, a reading is stale, or the tank is nearly full. It uses the same Spectra Auto Run start and tank full + 75 min stop as Fill Tank, with no confirm tap to start; turning it on asks for a confirm tap.'],
      ['Feed pressure', 'Feed pressure is the pressure before the boost pump.'],
      ['Water quality', 'Product water quality in ppm: lower is better.'],
      ['Made this run', 'Gallons made this run: the tank level now minus the tank level at the start.'],
      ['Stop', 'Stop is for owner phones and works only while the Spectra is running. It asks for a confirm tap before it sends the Spectra stop.'],
      ['Fill Tank', 'Fill Tank is for owner phones. It takes the gallons to full (139.3 gal), divides by the production rate (the live Spectra rate, or the last run\u2019s average when idle), adds 75 minutes, and rounds up to whole Auto Run hours. After a confirm tap it sends that Spectra Auto Run. It will not start if the tank is already full or a reading is missing. The whole hours are only an upper limit: Boat dashboard\u2019s watermaker controller stops the run 75 minutes after the tank first reads full (tank full + 75 min), the same rule as every other run.'],
      ['Days left at current usage', 'Days left is the current gallons divided by the fresh water tracker\u2019s 7-day average use' + (DATA && DATA.fresh_water && DATA.fresh_water.use_gpd ? ' (' + Number(DATA.fresh_water.use_gpd).toFixed(1) + ' gal/day, as of ' + (DATA.fresh_water.use_as_of || '?') + ')' : '') + ', rounded down to whole days.'],
      ['Solar run timing and early-run rule', 'The morning boat report sizes each watermaker run to fill the tank (140 gal at the configured rate plus the 75-minute post-full top-off) and checks actual solar history, forecast cloud cover and sunlight, and forecast wind direction (expected boat heading at anchor against sun azimuth, using Boat dashboard’s mast-shading curve: sun on the bow cuts output ~35–55%, while sun astern or on the quarters adds ~7–12%) to recommend the start time with the most solar capture (starting at least 30 minutes before the Spectra flush deadline). Whenever a flush is due within 1 to 3 days, it also compares solar per running hour across today and the remaining days up to the flush day and recommends running early today if the tank has room (77% or below, or at least 22 gal of room) and today beats later days by at least 15% per hour or 200 Wh.']
    ] },
    starlink: { title: 'Starlink', items: [
      ['Charts & connected devices', 'Uptime points show the share of time connected per 5-minute span. Power and throughput charts show 5-minute averages (line) and 5-minute peaks (bars). Connected devices are logged read-only every minute from the Starlink router; makers come from MAC vendor prefixes (private-address iPhones/iPads show "Apple").'],
      ['Source', 'Everything on this page comes from the Pi\'s read-only Starlink dish logger. Status is read every 15 seconds, the 1-second history and the event log every 3 minutes, and the obstruction map every 30 minutes.'],
      ['Uptime', 'Share of pings to Starlink that got through in the last 24 hours (100% minus the average ping drop rate). Dish up is the time since the dish last booted.'],
      ['Latency', 'Ping delay from the dish to the Starlink point of presence, in milliseconds.'],
      ['Events', 'Entries in the dish event log in the last 24 hours: short outages (obstructed, no pings, no downlink) and packet-loss events. The Starlink app may count these differently.'],
      ['Obstructions', 'The dish\'s sky map. Blue is clear sky, rust is obstructed. Sky obstructed is the share of the mapped sky that is blocked.'],
      ['Alignment', 'How the dish is pointed: tilt from level, and the elevation and azimuth of its boresight.'],
      ['Power', 'Power drawn by the dish, in watts, from the 1-second history.'],
      ['Throughput', 'Current download and upload rate through the dish, in megabits per second.']
    ] },
    engines: { title: 'Engines', items: [
      ['Coolant baseline', 'Normal operating coolant temperature baseline is 183°F. When an engine is off (0 RPM) or coolant data is stale, temperature shows "--" and the Warm badge is hidden.'],
      ['Not connected yet', 'Fuel burn is not connected to a data source yet and shows "--" until engine sensors are added. RPM and temperature come from the engine data the Pi logs while an engine runs, so they show "--" while the engines are off.'],
      ['RPM', 'Engine speed in RPM. It shows "--" while the engine is off.'],
      ['Hours', 'Engine hours show one decimal place. While an engine runs, the hours are live and marked "live". While it is off, the hours are the last known value, with the date of that last run.'],
      ['Next oil change', 'Counts down from the hours at the last oil change; interval 250 h (placeholder). It turns amber under 25 h left and shows OVERDUE in red at 0 or below. Until the hours at the last oil change are set, it shows "-- h left".'],
      ['Temperature', 'Engine coolant temperature in °F. The status reads Cool below 160 °F, Warm from 160 to 200 °F, and Hot (in red) above 200 °F; it reads "--" when there is no reading.'],
      ['Baseline', 'Baseline 183 °F is the provisional engine coolant baseline from November 2026, about 183 °F at 2,000 RPM.'],
      ['Charge', 'Charge is the live alternator output for each engine, in amps: the port alternator for the port engine and the starboard alternator for the starboard engine.'],
      ['Status', 'The status at the top of each card is the engine status the boat reports.'],
      ['Generator hours', 'The generator has no live hour connection. Hours start from the latest panel photo, then add generator runtime since that reading. When runtime has been added the hours are marked estimated and name the reading date. A newer photo resets the baseline. A photo taken while the generator is running counts only runtime after the photo. A photo taken at shutdown ignores a few leftover minutes around the stop.'],
      ['Generator oil, coolant, pressure', 'Next oil change counts down from the last generator oil change in the generator config (200 h interval). Coolant temperature and oil pressure are the latest panel-photo readings, shown with their dates even while the generator is off.'],
      ['Generator start battery', 'Start battery is the live generator start-battery voltage only. Past readings opens the photo history.']
    ] },
    maintenance: { title: 'Maintenance', items: [
      ['Due', 'Upcoming service is counted from live port engine, starboard engine and generator hours, or from the calendar, whichever comes first. Engine oil and generator oil use the same baselines as the Engines tab.'],
      ['Hours', 'Port and starboard hours come from the Engines tab hour file. Generator hours start from the latest panel reading, then add runtime since that reading.'],
      ['Done', 'Mark as done records the date and hours, resets the schedule, and can keep notes, a photo, parts used and a cost. One save can cover both engines, each with its own hours. Completing an engine or generator oil change also updates the Engines tab countdown.'],
      ['Predicted date', 'When recent hour use is known, a predicted month is shown for hour-based jobs. Calendar-only jobs show the calendar date.'],
      ['Issues', 'Open issues keep notes and photos. Marking one fixed moves it into service history.'],
      ['Spares', 'Counts stay unknown when they were never recorded. The shopping list compares upcoming jobs and recorded targets with stock on hand, and shows when a count was last recorded.'],
      ['Gear', 'Each equipment page shows model, serial number when recorded, location, linked part numbers, a manual link, and that item’s history.'],
      ['History', 'Service history can be exported as a PDF. Full data export downloads the maintenance records as JSON. Costs are totaled by system and year when a cost was entered.'],
      ['Haul-out', 'The haul-out list can be shared with a yard as text or as a PDF.'],
      ['Access', 'Maintenance is owner-only, including photos, invoices and exports. Guests and the public link cannot open it.']
    ] },
    reports: { title: 'Reports', items: [
      ['What this page links to', 'The most current morning or evening boat report (PDF on Google Drive), the live conditions card, the passages (passage Pages, voyage logs and The Cut Navigator for example islands and example islands cuts), and the boat studies (solar, generator charging, electrical, watermaker, refrigeration, sailing performance, weather and boat systems). Tap any link to open it in a new tab.'],
      ['Latest boat report', 'After each morning or evening boat report is saved to Google Drive, its link here is updated to that report, so the top card always opens the most current one.'],
      ['Access', 'Some linked Google Drive files and Pages are private to the owner’s account, so they may ask you to sign in.'],
      ['Copy and Delete', 'Anyone can tap Copy beside a link (or on the current boat report) to copy its address. Owners also see Delete, which removes a link from this page after a confirmation. That only removes the link here; the file in Google Drive or Grok Bot is not deleted.'],
      ['Logbook', 'Owners can type a short note. The app stamps position, wind, barometer, depth under the keel, port and starboard engine hours, and generator hours when those readings exist. A missing reading is left blank. You can backdate an entry; the stamp then comes from recorded history. After a passage, genuine engine alarms can be kept as a log entry or dismissed. Preheat and shutdown indicators are ignored.']
    ] },
    polars: { title: 'Polars', items: [
      ['Targets & speed table', 'Rows are true wind angle (TWA) and columns are true wind speed (TWS, kt). Beam and run compare BOAT DASHBOARD against the 88% baseline; VMG angles use the 88% baseline until BOAT DASHBOARD has upwind sailing data. The live boat dot appears on the polar diagram when sailing (hidden while motoring).'],
    ] },
    music: { title: 'Music', items: [
      ['Stereo & Boat Player', 'Controls the Fusion MS-RA210 over NMEA 2000 (Signal K entertainment paths), plus the Pi Boat Player wired into Aux In for YouTube Music, Internet Radio, and Pandora.'],
    ] },
    owner: { title: 'Owners', items: [
      ['This device', 'Shows whether this device has owner or guest access right now, and why: over Tailscale, an enrolled owner device with the PIN entered, an enrolled owner device that still needs the PIN, an enrolled guest device, or not enrolled.'],
      ['Owner PIN', 'An owner device on the boat Wi-Fi unlocks owner access by entering the PIN. The unlock lasts 30 days. The first PIN is set from a Tailscale connection.'],
      ['Enrolled devices', 'Only owner sessions see the list: each enrolled device, its tier, when it was enrolled and last seen. Active now means it was seen in the last 5 minutes. Owners can switch a device between guest and owner, or revoke it, which removes its access. A device newly enrolled always starts as a guest.'],
      ['Enroll a new device', 'Makes a one-time link and QR code. It works once and expires after 30 minutes. Open it on the new device while it is on the boat Wi-Fi; the name is typed on that device\u2019s enroll page.'],
      ['Share read-only app', 'Shows the public read-only link. Tap Copy link to copy it, or let a guest scan the Read-only app QR code. Typing a friend or boat name in Tagged share link adds a tag to the link, and visits from that tagged link show the tag in Public visitors. The Guest Starlink Wi-Fi QR code lets guests join the boat Wi-Fi by scanning it with their phone camera.'],
      ['Public visitors', 'Counts visits to the public read-only link only. Owner, boat Wi-Fi and private Tailscale visits are not counted. One visit is one device using the app without a break of more than 30 minutes. Link previews and bots are listed but not counted in the totals. Locations are approximate, based on the visitor internet address. Kept for 90 days.'],
      ['Add another device', 'Steps to add a phone or tablet, such as the iPhone, and how to put the app on the Home Screen. In Safari, tap Share, then Add to Home Screen. In Chrome, tap the three-dot menu, then Add to Home Screen (or Install app).'],
      ['Alert limits', 'Owners can change the fridge, freezer, chest freezer, battery, fresh water and falling-barometer limits. Defaults match the current alerts. Reset puts every limit back. The falling barometer notice uses a 3 hour drop, shown in inHg. It stays quiet while underway, because reef watch already watches the barometer then. Log only records a trip without sending.']
    ] }
  };
  function infoFor(tab) {
    if (tab === 'weather') {
      var w = window.weatherInfo;
      if (typeof w === 'function') { try { w = w(); } catch (e) { w = null; } }
      if (w && w.items && w.items.length) return { title: w.title || 'Weather', items: w.items };
      if (Array.isArray(w) && w.length) return { title: 'Weather', items: w };
      return { title: 'Weather', items: [['Weather', 'Weather info is not available yet.']] };
    }
    if (tab === 'starlink') {
      /* obstruction map time moved here from the Obstructions tile. */
      var base = INFO.starlink, items = base.items.slice();
      var mt = (typeof SL !== 'undefined' && SL && SL.obsmap && SL.obsmap.et) ? SL.obsmap.et : null;
      items.push(['Obstruction map', mt ? 'Last updated ' + mt + '.' : 'Update time is not available right now.']);
      return { title: base.title, items: items };
    }
    return INFO[tab] || { title: tab, items: [] };
  }
  function infoBtn(tab) {
    return '<button type="button" class="infobtn" data-info="' + tab + '" aria-label="About this page">i</button>';
  }
  function placeInfoButtons() {
    var map = { cameras: 'page-cameras', home: 'page-home', power: 'page-power', anchor: 'page-anchor', weather: 'page-weather', fridge: 'page-fridge', water: 'page-water', history: 'page-history', owner: 'page-owner', engines: 'page-engines', maintenance: 'page-maintenance', starlink: 'page-starlink', music: 'page-music', reports: 'page-reports', polars: 'page-polars' };
    Object.keys(map).forEach(function (tab) {
      var pg = document.getElementById(map[tab]);
      if (!pg) return;
      var host = pg.querySelector('.ptitle');
      if (!host) {
        host = pg.querySelector(':scope > .infohead');
        if (!host) { host = document.createElement('div'); host.className = 'infohead'; pg.insertBefore(host, pg.firstChild); }
      }
      if (!host.querySelector('.infobtn')) { host.classList.add('hasinfo'); host.insertAdjacentHTML('beforeend', infoBtn(tab)); }
    });
  }
  function closeInfo() { var w = document.getElementById('infowrap'); if (w) w.remove(); }
  function openInfo(tab) {
    closeInfo();
    var inf = infoFor(tab);
    var w = document.createElement('div');
    w.id = 'infowrap'; w.className = 'infowrap';
    w.innerHTML = '<div class="infosheet" role="dialog" aria-modal="true" aria-label="About ' + esc(inf.title) + '">' +
      '<div class="infohd"><span class="infobtn static" aria-hidden="true">i</span><h2>' + esc(inf.title) + '</h2><button type="button" class="infoclose" aria-label="Close">✕</button></div>' +
      inf.items.map(function (it) {
        var txt = it[1];
        if (tab === 'power' && it[0] === 'Day and night') {  // basis counts from the server, not hard-coded
          var dnI = (typeof PWR !== 'undefined' && PWR && PWR.day_night) || {}, nd = (dnI.day || {}).n, nn = (dnI.night || {}).n;
          txt += ' Day is from ' + (num(nd) ? nd : '--') + ' similar days; night is from ' + (num(nn) ? nn : '--') + ' quiet nights.';
        }
        return '<p class="infoitem"><b>' + esc(it[0]) + '</b> ' + esc(txt) + '</p>'; }).join('') +
      '</div>';
    w.addEventListener('click', function (e) { if (e.target === w || (e.target.closest && e.target.closest('.infoclose'))) closeInfo(); });
    document.body.appendChild(w);
  }
  document.addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('.infobtn[data-info]') : null;
    if (!b) return;
    e.preventDefault(); e.stopPropagation();
    openInfo(b.dataset.info);
  });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeInfo(); });

  // AT-218 (the owner approved Dec 16, 2026): draw only the tab being shown; a tab is redrawn from the latest data when it is opened.
  function renderVisiblePage() {
    if (!DATA) return;
    var pg = currentPage();
    if (pg === 'starlink' || pg === 'owner' || pg === 'music' || pg === 'cameras' || pg === 'reports' || pg === 'polars' || pg === 'maintenance') return;  // drawn by slRender / renderOwner / muRender / camRender / rpRender / mtRender
    var d = DATA.data || {}, j = DATA, m = activeMode();
      if (pg === 'home') $('home').innerHTML = attentionTap(attention(d)) + '<div id="homemini"></div>' + (m.mode === 'underway' ? homeGpsStrip() + homeUnderway(d) : (m.mode === 'dock' ? homeGpsStrip() + homeDock(d) : homeAnchor(d))) + '<div id="grokuse"></div>';  // mini player moved to top of Home, below the attention/alerts row
      if (pg === 'home') { grokPlace(); miniPlace(); }
      if (pg === 'power') $('power').innerHTML = pagePower(d, j);
      if (pg === 'power') gsFitAll();
      // Keep the live Leaflet map across data refreshes so its zoom/center stay and a pinch is not cut off (Dec 15, 2026).
      var keepMapEl = null;
      if (pg === 'anchor') {
      if (AL_MAP) {
        var oldMapEl = document.getElementById('almap');
        if (oldMapEl && AL_VIEW === 'map') { keepMapEl = oldMapEl; oldMapEl.parentNode.removeChild(oldMapEl); }
        else { AL_MAP.remove(); AL_MAP = null; }
      }
      $('anchorp').innerHTML = pageAnchor(d, j);
      if (keepMapEl) {
        var newMapEl = document.getElementById('almap');
        if (newMapEl && AL_VIEW === 'map') { newMapEl.parentNode.replaceChild(keepMapEl, newMapEl); AL_MAP.invalidateSize({ pan: false }); updateLeaflet(); }
        else { AL_MAP.remove(); AL_MAP = null; }
      }
      }
      if (pg === 'weather') renderWeather(d, j);
      if (pg === 'fridge') $('fridgep').innerHTML = pageFridge(d, j);
      // Fridge, Freezer and Chest Freezer tiles: same size (match the tallest), content unchanged.
      if (pg === 'fridge') (function () { var ts = Array.prototype.slice.call(document.querySelectorAll('#fridgep .card.frunit')); ts.forEach(function (c) { c.style.minHeight = ''; });
        var mh = 0; ts.forEach(function (c) { mh = Math.max(mh, c.getBoundingClientRect().height); });
        if (mh) ts.forEach(function (c) { c.style.minHeight = Math.round(mh) + 'px'; }); })();
      if (pg === 'water') $('waterp').innerHTML = pageWater(d);
      if (pg === 'engines') $('enginesp').innerHTML = pageEngines(d);
    if (pg !== 'anchor' && AL_MAP && !document.getElementById('almap')) { AL_MAP.remove(); AL_MAP = null; }
  }
  window.__boatRedraw = function () { if (DATA) render(DATA); };  // AT-219: barometer pill redraws the chart
  function render(j) {
    DATA = j;
    var d = j.data || {};
    placeInfoButtons();
    UPDATED_ET = String(j.generated_et || ''); $('updated').textContent = 'Updated ' + updatedText();  // countdown appended by footTick()
    var m = activeMode();
    var pill = $('modepill');
    pill.className = 'modepill ' + m.mode;
    $('modetext').innerHTML = esc(MODE_LABEL[m.mode] || m.mode) + (m.override !== 'auto' ? ' <span class="ovr">manual</span>' : '');
    Array.prototype.forEach.call($('modesheet').querySelectorAll('button'), function (b) {
      b.classList.toggle('sel', b.dataset.mode === m.override);
      b.querySelector('.tick').textContent = b.dataset.mode === m.override ? '✓' : (b.dataset.mode === 'auto' ? 'now: ' + (MODE_LABEL[m.detected] || '') : '');
    });
    renderVisiblePage();
    $('banner').style.display = 'none';
    if (AL_VIEW === 'map' && currentPage() === 'anchor' && !AL_MAP) initLeaflet();
    else if (AL_VIEW === 'map' && AL_MAP) AL_MAP.invalidateSize({ pan: false });
    if (AL_PENDING) showPending();
    if (typeof solApplySel === 'function') solApplySel();
  }

  var lastOk = null;
  // Footer countdown: the main /api/data load is driven by this countdown so the number is true.
  var LOAD_MS = 60000, NEXT_LOAD = Date.now() + LOAD_MS, LOADING = false, UPDATED_ET = '';
  // Header line: wide screens spell out the day and month; the iPhone keeps "Tue Dec 15".
  function updatedText() {
    var t = UPDATED_ET.replace(/:\d\d(?=\s*[AP]M)/, '').replace(/\s*ET$/, '');
    if (window.innerWidth < 600) return t;
    var D = { Sun: 'Sunday', Mon: 'Monday', Tue: 'Tuesday', Wed: 'Wednesday', Thu: 'Thursday', Fri: 'Friday', Sat: 'Saturday' },
        M = { Jan: 'January', Feb: 'February', Mar: 'March', Apr: 'April', May: 'May', Jun: 'June', Jul: 'July', Aug: 'August', Sep: 'September', Oct: 'October', Nov: 'November', Dec: 'December' };
    return t.replace(/^(\w{3}) (\w{3}) (\d+)/, function (m, d, mo, n) { return (D[d] || d) + ', ' + (M[mo] || mo) + ' ' + n; });
  }
  function footTick() {
    var u = document.getElementById('updated');
    if (u && UPDATED_ET) u.textContent = 'Updated ' + updatedText() + ' · ' + (LOADING ? 'refreshing…' : 'refreshes in ' + Math.max(0, Math.ceil((NEXT_LOAD - Date.now()) / 1000)));
    if (!LOADING && Date.now() >= NEXT_LOAD && !document.hidden) load();
  }
  function load() {
    LOADING = true; footTick();
    fetch('/api/data', { cache: 'no-store' }).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    }).then(function (j) { lastOk = Date.now(); render(j); })
      .catch(function () {
        var b = $('banner');
        b.style.display = 'block';
        b.textContent = 'Cannot reach the boat computer' + (lastOk ? ' (last update ' + Math.round((Date.now() - lastOk) / 60000) + ' min ago)' : '') + '. Showing the last values received.';
      }).then(function () { LOADING = false; NEXT_LOAD = Date.now() + LOAD_MS; footTick(); });
  }
//# sourceURL=/js/info-panels.js
