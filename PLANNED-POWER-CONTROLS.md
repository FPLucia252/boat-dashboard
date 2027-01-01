# Planned power controls (layout placeholder only)

Dec 15, 2026, 4:15 PM ET, the owner by voice: the Power tab shows "Controls (coming later)" sections of
disabled ghost controls, styled exactly like the watermaker placeholders. Layout only.

Planned controls, **held until the owner explicitly approves them**:
- **Orion DC-DC on/off toggle**, in the Start batteries card next to the Orion DC-DC status line.
- **Quattro mode selector**, in the Inverter and generator card, with four states:
  **On** (inverter + charger), **Charger only**, **Inverter only**, **Off**.
  The owner listed them as "On, Charger, Off, Inverter Charger". Only **On** and **Off** are currently approved modes.
- **Phoenix charger port** and **Phoenix charger starboard** on/off switches (the Phoenix 12/50 chargers),
  in the Inverter and generator card.

The placeholder controls are disabled, have no click handlers, make no fetch calls, and there are no server
routes for them. Nothing is sent to the Orion, the Quattro, the Phoenix chargers, the Cerbo or Signal K.
The code comments are above the placeholder markup in static/index.html (startBattCard and pagePower).
