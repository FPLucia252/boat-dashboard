# Boat dashboard app: shared style foundation and style audit

Written Dec 16, 2026, about 10:30 AM ET, from the live app on the Pi (~/boat-dashboard-app/static/index.html and static/weather.css), plus headless screenshots and measured sizes of each tab at iPhone width (390 px) and a wider screen (820 px).

Other work was editing index.html while this was done (Starlink tile heights, refrigeration duty and chart label sizes, Power top-row height, Home card titles, wind arrows). The audit reflects the live file as of 10:22 AM ET. Pages were not restyled.

## 1. The foundation file

- Pi: ~/boat-dashboard-app/static/style-foundation.css
- Box copy: style-foundation.css
- It is **not linked**. index.html does not reference it. Also, the app server only serves a fixed list of files, and this file is not on that list, so even a direct request for it gets "not found". Pages look exactly as before.
- It only defines new names (--sf-...) and opt-in classes that only work inside a wrapper called .sf-scope. No page uses either, and it does not redefine any existing class.

### Common values it adopts (what most pages already use)

| Role | Common value | Where it comes from |
|---|---|---|
| Card corners | 14 px radius | shared card rule and Weather tiles |
| Card padding | 14 px top, 16 px sides, 12 px bottom | shared card rule, used by nearly every card |
| Space between stacked cards | 12 px | shared card bottom margin and page gaps |
| Space between tiles side by side | 8 px (6 px on dense rows) | 8 px is the most common row gap (38 uses) |
| Page title | 24 px, 28 px on wide screens | shared page title |
| Card title (uppercase) | 11.5 px, bold, wide letter spacing | shared card heading, used on all tabs |
| Headline number | 30 px base; 25 px medium; 21 px small | base value style and its medium/small variants |
| Feature headline | 34 px | conditions-card tiles (Home barometer/air temp, Starlink tiles) |
| Hero headline | 46 px | Power solar, Watermaker production |
| Unit beside headline | 15 px (12 px beside feature headlines) | base unit style; Starlink/conditions units |
| Label | 12.5 px muted; 11 px uppercase for key labels | base label; Water Last run and Engines keys |
| Muted secondary line | 13 px (12 px on some pages) | base note style |
| "As of" / timestamp line | 11.5 px faint | base timestamp style |
| Key/value text rows | 14.5 px (13.5 px compact) | base key/value rows |
| Tile alignment | side-by-side tiles stretch to equal height | most tile rows already stretch |

The foundation also offers opt-in helpers for later passes: a card shell, a stacked-card column, side-by-side rows of two or three tiles with equal heights, and the text roles above. None are in use.

## 2. How the styles are organised today

- Almost all styling is inside index.html, in two embedded style blocks. The first is the main block. The second, near the end, was added for design-review variants but now also holds live rules (refrigeration duty text, chart H/L labels, Anchor tile sizes, Home layout, Power top-row height). Later rules override earlier ones, so the same thing is often sized in several places (for example, the refrigeration duty text is set four times, ending at 13 px).
- The Weather tab has its own stylesheet, weather.css, and builds much of its content with inline styles in weather.js.
- index.html has about 63 inline style attributes. Most are positioning for charts and map markers, or layout (flex/grid). A few set padding on "loading" messages. The only inline font size in normal use is on the Anchor map icon, which is sized by script.
- Card heights are mostly set by content. Equal heights come from rows that stretch their tiles. Refrigeration sets a minimum tile height from script so the three tiles match. Power's top row got a fixed minimum height of 86 px at 10:06 AM today.

## 3. Page-by-page audit

Sizes below are measured on the rendered page unless noted. "Standard" means the common values in the table above.

### Home
- Cards: standard shell. Full-width cards stacked 12 px apart.
- Headlines: mixed. Wind readings 28 px (24 px on phones 420 px wide or less). Anchor, Fridge, Water and Tide values 25 px. Barometer and Air temperature 34 px (feature style). The Electrical card reuses the Power top-row tiles: values 16 px and labels 8.5 px on a phone, and those mini tiles are only 28 px tall on Home.
- Labels: 12.5 px mostly, 11.5 px on the small-phone wind row, 11 px on barometer/air temp tile names, 8.5 px on the Electrical mini tiles.
- Secondary lines: 13 px notes.
- Tile rows: Barometer and Air temperature side by side, 8 px gap, equal height (198 px).
- Inline styles: layout only (anchor card header, wind card grid, tide header).
- Deviation: headline sizes range from 16 px to 34 px on one page; Electrical mini tiles differ from the Power page's same tiles in height (28 px vs 86 px).

### Power
- Cards: standard shell, except the four device cards (Quattro, Port Phoenix, Starboard Phoenix, Orion), which use 12 px padding and 12 px titles.
- Top summary row (SOC, House current, House power, Time to empty): compact tiles with values 20 px (16 px on phones 480 px wide or less), labels 10 px (8.5 px on phones), very small padding, and gaps of 3 to 5 px. Since 10:06 AM they have a minimum height of 86 px.
- Headlines elsewhere: Solar 46 px (hero). Start batteries 20 px. Engines and alternators 25 px.
- Device cards: top pair 172 px tall, bottom pair 140 px tall on a phone, because the Quattro card shows more lines. On a wide screen all four are 172 px.
- Labels: card titles 11.5 px; device card titles 12 px.
- Secondary lines: 13 px, with control messages 12 px.
- Inline styles: a few right-aligned labels and "loading" padding.
- Deviation: the compact top row and device cards use smaller labels, tighter padding and narrower gaps than the standard cards; hero 46 px solar number.

### Anchor
- Cards: one large standard card holding the readout tiles, alarm panel and map.
- Readout tiles are inner boxes (10 px corners, 5 to 6 px padding), not cards. Values 24 px on a phone (25 px on wider screens), labels 13 to 13.5 px (the owner asked for larger Anchor tiles on Dec 15, 8:27 PM), units 12 px.
- Alarm panel heading 11 px.
- Secondary lines: 11.5 px notes.
- Layout: two columns, readout stack on the left and alarm on the right, 8 px gap (6 px inside), stretched to equal height. Map full width below.
- Inline styles: map legend swatches and scripted icon sizes.
- Deviation: readout labels are larger than labels elsewhere; tiles are inner boxes with smaller corners.

### Weather
- Separate stylesheet (weather.css) and many inline styles in weather.js.
- Cards are called "tile" but use the standard shell and 11.5 px uppercase titles.
- **Edge alignment differs:** Weather tiles run to the screen edges (full 390 px wide, starting at the left edge), while every other tab insets cards 14 px from each side.
- Headlines: top wind tiles 26 px (23 px on narrow phones); temperature tiles 28 px (inline 32 px overridden by the stylesheet); some inline 30 px and 34 px sizes remain in weather.js, with lighter weights in the source.
- Labels: tile titles 11.5 px; top wind tile labels 10 px.
- Secondary lines: 11.5 to 14 px, set inline in places.
- Spacing: rows use 12 px gaps, while other tabs use 8 px between side-by-side tiles. Temperature tiles use 12 px / 10 px padding.
- Tile alignment: three-across temperature row and two-across rows; Sunset and Pressure side by side at equal height (259 px).
- Weather keeps light/dark only and does not use the red night palette (by design).
- Deviation: full-bleed edges, 12 px tile gaps, inline font sizes, smaller top labels.

### Refrigeration
- Top row: three compact tiles (Fridge 40% width, Freezer and Chest freezer 30% each on a phone), equal height about 214 to 217 px (set by script). Padding 10 px 9 px 9 px, and only 2 px at the sides on phones. Tile names 10.5 px. Gap 8 px, 6 px on phones.
- Headlines: temperatures 28 px, units 13 px.
- Duty text: enlarged at 9:45 AM today to 13 px (12 px under 390 px wide, 11 px under 360, 10.5 px under 330). Low/High line 11 px.
- Chart cards: standard shell, chart titles 11.5 px. H/L labels enlarged at 9:46 AM today to 13 px (letter 14 px).
- Tile alignment: duty blocks bottom-aligned across the three tiles (9:29 AM today).
- Deviation: compact tiles with smaller names and tighter padding; headline 28 px rather than 30 px. Several of these sizes were set on purpose by the owner.

### Water
- Top area: Fresh water and Watermaker stacked on the left, Last run on the right, tops aligned and bottoms stretched. On a phone: Fresh water 165 x 222, Watermaker 165 x 184, Last run 189 x 418.
- Headlines: Fresh water gallons 30 px on a phone (44 px on wide screens). Last run values 25 px with 11 px uppercase keys, the same pattern as Engines. Watermaker production 25 px (46 px hero style while running).
- Secondary lines: 12 to 13 px.
- Controls card below on phones: standard shell.
- Deviation: gallons headline changes a lot between phone and wide screen; otherwise close to standard.

### Engines
- Cards: standard shell. Port and Starboard side by side on wide screens (392 x 486 each), stacked on a phone. Diesel fuel full width below.
- Values are key/value rows: 11 px uppercase keys, 25 px bold values.
- Secondary lines: 12 px due lines.
- Deviation: none significant; it uses the medium 25 px headline size.

### Starlink
- Cards: standard shell, except the Online status card, which has 16 px top padding and a centred 28 px status headline with a 14 px muted line under it.
- Headlines: 34 px feature style on Uptime, Latency, Power, Throughput and Devices connected, with 12 px units.
- Secondary lines: notes are 12 px across the tab (standard is 13 px). Muted lines under the big numbers use the 13 px note style reduced to 12 px.
- Tile rows: Uptime and Latency side by side; Obstructions and Alignment side by side (345 px tall each). 8 px gaps.
- Card heights: on a wide screen the Uptime + Latency pair now stretches to match the Events card beside it (all 192 px, changed at 9:48 AM today). On a phone they stack: Uptime and Latency 156 px, Events 192 px below.
- Inline styles: chart sizes and legend colours.
- Deviation: 34 px headlines (shared with Home's conditions tiles), 12 px secondary lines, status card padding.

### Owners
- Cards: standard shell and 11.5 px titles.
- Device name 26 px where shown (owner view). Notes 13 px. Body text 14 px in the add-device steps.
- Only the guest view was seen in screenshots; owner-only controls were not rendered.
- Deviation: none significant.

### History
- There is no History tab. The History card is on the Power tab and uses the standard card shell and 11.5 px title. Generator runs table text is small table text.

## 4. Summary of the main inconsistencies

1. **Headline sizes vary widely:** 16 px (Power/Home mini tiles), 20 px, 24 px (Anchor, Home wind on phones), 25 px (most detail cards), 26 px (Weather wind), 28 px (Refrigeration, Home wind), 30 px (Water gallons on phone), 34 px (Home conditions tiles, Starlink), 44 to 46 px (heroes).
2. **Labels vary:** 8.5 to 10 px (Power top row, Home Electrical, Weather top tiles, Refrigeration tile names), 11 px uppercase keys (Water, Engines), 11.5 px card titles (standard), 12.5 px labels (standard), 13 to 13.5 px (Anchor readout).
3. **Muted secondary lines:** 13 px standard, 12 px on Starlink, Engines and parts of Water, 11.5 px on Anchor.
4. **Card padding:** standard 14/16/12 px; device cards 12 px; Refrigeration compact tiles 10/9/9 px (2 px sides on phones); Power top tiles 5/1/5/2 px; Anchor inner boxes 5/6 px.
5. **Side-by-side gaps:** 8 px on most tabs, 12 px on Weather, 3 to 6 px on compact rows.
6. **Edge alignment:** Weather tiles run edge to edge; all other tabs inset cards by 14 px.
7. **Card heights:** equal-height rows are handled separately on each tab; Refrigeration uses a script-set minimum height; Power top row uses a fixed 86 px minimum; the same mini tiles on Home stay 28 px tall.
8. **Repeated overrides:** several sizes are set two to four times in different style blocks, so later edits can silently undo earlier ones.

## 5. Suggested next passes (not done)

- Link the foundation (needs a server route or inlining) only when a page is ready to adopt it.
- Move one tab at a time onto the shared values, keeping sizes the owner set on purpose (Anchor larger tiles, Refrigeration duty text, Power top-row height, Starlink tile heights).
- Decide whether Weather should be inset like the other tabs and whether its 12 px tile gaps should become 8 px.

## 6. What could not be verified

- Screenshots were taken in headless Chrome on the box, not on the owner's iPhone. Font rendering may differ slightly.
- The Owners tab was seen in guest view only.
- The Pi was busy (load around 5), and some data requests timed out, so a few screenshots loaded without data. Sizes for Water and Engines come from earlier successful loads in this session.
- Dark mode and the red night palette were not screenshotted; they change colours, not sizes.

