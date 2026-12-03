# BeamNG.Earth — Master Innovation & Performance Plan

**Branch:** `play/all-features` (audited at HEAD `7d2ac29c`)  
**Scope:** Architectural & product discovery synthesis across Weather/Audio/Signage, Traffic AI/Events, Career/Economy/POIs, Cockpit HUD/TSR/Telemetry, and Zero-Stutter Engine/IPC Performance.

---

## Baseline Reality Check: Already Shipped vs. Live Broken Seams

### Already Shipped on `play/all-features` (Do Not Re-Propose)
- **Weather & Sky:** Live Open-Meteo clouds/fog/temperature/ground wind/rain & snow particles (`server/weather.py:37-253`, `mod/beamng_earth/lua/ge/extensions/beamngEarth/weather.lua:311-760`), seasonal foliage/aerial tinting (`mod/beamng_earth/lua/ge/extensions/beamngEarth/seasonlook.lua:12-168`).
- **Audio & Radio:** Forest wind, river/sea ribbons, pooled tunnel/underpass/garage `SFXSpace` reverb (`mod/beamng_earth/lua/ge/extensions/beamngEarth/ambience.lua:1-582`), US/AU rumble strips (`mod/beamng_earth/lua/ge/extensions/beamngEarth/rumble.lua:1-125`), live regional internet radio (`mod/beamng_earth/lua/ge/extensions/beamngEarth/locationRadio.lua:1-487`).
- **German Autobahn Static Signs:** Rust/Python RWBA `Z 448`/`449`/`450`/`332`/`333`/Gabelungswegweiser gantries (`server/deautobahn.py:1-619`, `native/earthfast/src/deautobahn/`), Vienna speed signs, Tempo zones (`server/dezones.py`), and minor-road DE roadworks/speed cameras (`server/de_street_enhancer/roadworks.py:1-409`, `mod/beamng_earth/lua/ge/extensions/beamngEarth/speedCameras.lua:1-553`).
- **Transport Modes & 3D Gas/EV Stations:** 4-mode job loop (`taxi`/`bus`/`logistics`/`parcel`) with fragile/hazmat integrity & basic liquid-only career refuel (`mod/beamng_earth/lua/ge/extensions/beamngEarth/transportModes.lua:1-3812`, `server/transport_modes.py:1-3728`), 3D gas/EV sites (`mod/beamng_earth/lua/ge/extensions/beamngEarth/gasstations.lua:1-371`, `server/evchargers.py:1-400`).
- **Navigation, Dashboard Hook & Fast-Lane Streaming:** 3-design `BeamNGEarthNav` SVG HUD (`mod/beamng_earth/lua/ge/extensions/beamngEarth/turnByTurn.lua:1-1260`), bare satellite-only in-car WebView hook (`mod/beamng_earth/lua/ge/extensions/beamngEarth/dashboard.lua:1-623`), Autobahn Pass 1 (`f607a8ca`) & Traffic Pass 2 (`0dc06736`).

### 6 Live Broken Seams Discovered (Fix on Day 1)
1. **Broken Autobahn `///` (`Zeichen 282`) in HUD & Statusbar:** `mod/beamng_earth/lua/ge/extensions/beamngEarth/turnByTurn.lua:1101-1103` calls nonexistent `ng.roadProfileAt(px, py)` (real export: `speedProfileAt` at `navgraph.lua:825`), making `speedLimitUnlimited` permanently `false`. `statusbar.lua:51` `'Autobahn ∞'` is likewise unreachable via `api.lua:149-168`.
2. **Unwired Fines & Rank-Demoting Fuel Bug:** `speedCameras.lua:104-184` calls `deductFine`/`hasActiveJob`/`applyScorePenalty`/`isEmergencyRun` on `transportModes.lua`, none of which exist; `transportModes.lua:2129` subtracts fuel from `totalEarnings`, which can demote `driverRank`; `bus/regional` & `bus/long` are hidden in `mod/beamng_earth/ui/ui-vue/mods/beamngEarth/earthTransportStore.js:20-23`.
3. **Rain/Snow & Wind Inside Tunnels:** `weather.lua:570-580` & `weather.lua:715-732` ignore `ambience.inTunnel()`, so rain falls and outdoor gusts push cars inside enclosed tunnels; `msg.thunder` (`server/weather.py:133`) is also ignored.
4. **Dead Autobahn Overtaking & Invisible Player:** `overtake.lua:56-82` suppresses 100% of passing/Rechtsfahrgebot on highways/`>=90 km/h`, and `overtake.lua:246-247` omits the human-driven player vehicle from AI awareness.
5. **Dropped `destination:ref:to` & OSRM Lanes:** `server/deautobahn.py:152-153` pipes `link_destination_ref_to` into Rust `native/earthfast/src/deautobahn/content.rs`, which never reads it; `server/routing.py:178-186` sends OSRM `step.lanes`, which `turnByTurn.lua:538-549` drops.
6. **`trees.lua:1851` Unboxed Collision Bug & `road_pool.pause_low` Deadlock:** `trees.lua:1851` calls unboxed `roads.requestCollision()` before its boxed loop (bypassing `NEED` collision deferral), and `server/earthd.py:10751-10755` starves `navgraph` + `plan_cell` indefinitely at `>28 m/s`.

---

## 1. Top 10 "Revolutionary" Game-Changer Features
*(Ranked by Player Impact × Technical Feasibility)*

### #1. Live Weather-Driven Tire Grip, Wet Asphalt Sheen, Bridge Black Ice & Aquaplaning
- **Impact:** Turns live Open-Meteo rain/snow/freezing weather from visual cosmetics into genuine driving physics—wet braking distances, progressive aquaplaning at Autobahn speeds, glossy headlight-reflecting wet asphalt, and frosty `Talbrücken` freezing before approach roads.
- **Architecture:**
  - Extend `server/weather.py:42,102-147` with `&past_hours=3&forecast_hours=1` (`snow_depth`, `freezing_level_height`, `precipitation`) to compute `wetness0` (3h decayed road-wetness memory), `snowCover`, and `freezeRisk` (same single HTTP GET).
  - Add `weatherPhysics.lua`: integrate smoothed `{ wetness, puddleDepth, snowPack, iceFactor, bridgeIce }`. Mutate active BeamNG groundmodels (`ASPHALT_OLD`, `ASPHALT`, `COBBLESTONE`, `DIRT`, `GRASS`) **in-place** via `be:getGroundModelByID` / `be:setGroundModel` (max 0.5 Hz, **zero `be:reloadCollision()` hitches**). Clone a dedicated `ASPHALT_BRIDGE` groundType on `bne_bridge_asphalt` (`mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/tunnel.materials.json:632`) that ices at `<= 2.0 °C` vs `<= 0.0 °C` on ground roads, while keeping `ASPHALT_TUNNEL` dry and hiding precip/wind inside `ambience.inTunnel()`.
  - Modulate PBR `roughnessFactor` (`0.85 -> 0.16`), `clearCoatFactor` (`0 -> 0.85`), `dynamicCubemap`, and albedo darkening on the fixed road materials quantized to **5 wetness steps** (max 1 reload / 15 s, cleanly restored in `M.restore()`).
  - Above `80 km/h` in heavy rain (`puddleDepth > 0.25`, outside tunnels), apply deterministic spatial-noise puddle yaw-pull & hydrodynamic slip via lightweight VE hook; trigger lightning sky-flashes + speed-of-sound delayed thunder from `msg.thunder`.
- **Files:** `server/weather.py`, new `mod/beamng_earth/lua/ge/extensions/beamngEarth/weatherPhysics.lua`, `weather.lua`, `ambience.lua`, `tunnel.materials.json`, `settings.lua`, `core.lua`.
- **Dependencies:** None (feeds #2, #3, and #5).

### #2. Native In-Cockpit Infotainment / Virtual Cockpit Projection + Auto-Cockpit HUD Mode
- **Impact:** Virtually every modern BeamNG car already has an interior `@screen_gps` or digital gauge cluster hooked by `dashboard.lua:155-166` with zero JBeam edits—today it only shows raw satellite tiles. Upgrading it into a live automotive head-unit (route ribbon, turn-by-turn card, OSRM turn lanes, German TSR signs, hazard pins, trip range, night dimming) lets cockpit players drive with **zero screen-space UI clutter**.
- **Architecture:**
  - Extend `dashboard.lua:421-441` with a diff-gated `setRoute` channel (resent only on route change / 50 m shift) and `setOverlay` channel (`<= 4 Hz` on diff) carrying `{ nav, tsr, trip, isNight }`, plus `M.hasActiveScreenForPlayer()`.
  - Upgrade `mod/beamng_earth/vehicles/common/beamng_earth_dashboard.js:1-377` to render the royal-blue GPS route ribbon over `drawRoads()`, a bezel-safe top-left turn/lane card (Autobahn blue on exits), top-right vector-Canvas German TSR stack, bottom trip/range strip, and automatic dark-mode palette at night.
  - Add `hudMode` (`always` / `auto_cockpit` / `minimal_tsr`) in `turnByTurn.lua` & `EarthNav.vue`: in `auto_cockpit`, switching to `'driver'` camera inside a car with an active screen auto-hides the screen-space `BeamNGEarthNav` app (while keeping it visible in classic cars with no screen).
- **Files:** `dashboard.lua`, `vehicles/common/beamng_earth_dashboard.js`, `turnByTurn.lua`, `hudapps.lua`, `ui/modules/apps/BeamNGEarthNav/app.js`, `ui/ui-vue/mods/beamngEarth/EarthNav.vue`, `earthNavStore.js`, `core.lua`.
- **Dependencies:** Best paired with #3 (TSR) and #4 (Unified Trip Computer).

### #3. Full German Traffic-Sign Recognition (`Verkehrszeichenerkennung`), Predictive Curve Advisory & Blitzer Warnings
- **Impact:** Surfaces rich semantic road data *already computed by the server*—unlimited Autobahn `Zeichen 282`, overtaking bans (`Z 276`), Tempo zones (`Z 274.1`), `Ortsschild` town gates (`Z 310/311` auto-50/100), weather-adjusted sharp-curve advisory speeds, OSRM turn lanes, and directional `Blitzer`/roadwork/Stau alerts—into both `BeamNGEarthNav` and the in-cockpit screen.
- **Architecture:**
  - Fix `turnByTurn.lua:1102` (`roadProfileAt` -> `speedProfileAt`) & `statusbar.lua:51`. Pack a 6-bit TSR flag slot `e[14]` in `server/navgraph.py:822-839` from already-joined `osm_overtaking*`, `osm_zone_maxspeed`, `osm_priority_road` (`server/railtags.py:337-348`) + `inTown`. Emit compact `townSignGates` alongside `townsigns`.
  - Add pure-Lua `tsr.lua` (4 Hz): reconciles StVO priority (`activeRoadworks` / `VMS` > `Z 282` > `Zone` > `Ortsschild` > `posted`), walks `120–450 m` forward along the active route/navgraph computing 3-point circumradius $R_{\min}$ & weather-scaled advisory speed $v_{\text{adv}} = \sqrt{a_{\text{lat}}(\text{weather}) \cdot R_{\min}}$, previews upcoming limit drops (`↓ 80 in 220 m`), and queries directional `upcomingAlert()` on `speedCameras.lua` and `speedtraps.lua` (heading alignment `dot >= 0.70`, zero opposite-carriageway false alerts).
  - Decouple OSM `highway=speed_camera` extraction from DE-only gating so Blitzer alerts work globally; preserve OSRM `s.lanes` in `turnByTurn.lua` and render vector SVG signs, lane arrows, minimap pins, and distinct WebAudio radar/Stau chimes in `BeamNGEarthNav/app.js`.
- **Files:** `server/navgraph.py`, `server/osmtags.py`, `server/roads.py`, `server/de_street_enhancer/speed_cameras.py`, new `mod/.../tsr.lua`, `navgraph.lua`, `townsigns.lua`, `speedCameras.lua`, `speedtraps.lua`, `turnByTurn.lua`, `hudapps.lua`, `BeamNGEarthNav/app.js`.
- **Dependencies:** Weather state from #1 (optional fallback to dry `a_lat`).

### #4. Unified Vehicle Telemetry Bus: Live Trip Computer, Persistent Fleet State, Mechanical Wear & One-Click Route Detours
- **Impact:** Replaces fragmented fuel polling across `finder.lua` and `transportModes.lua` with a single 1 Hz Vehicle-Lua telemetry engine powering **live `L/100km` & `kWh/100km` range**, **persistent per-vehicle fuel/EV/odometer/tire/brake/engine wear across restarts**, **real OSM `shop=car_repair` workshops**, and **non-destructive one-click fuel/EV/workshop detours along your active route**.
- **Architecture:**
  - Create unified `vehicleTelemetry.lua` (combines `tripComputer` + `vehicleState`, 1 Hz moving / 0.25 Hz idle): one `queueLuaCommand` probe reads all `energyStorage` tanks/batteries (`gasoline`/`diesel`/`electricEnergy`), `wheels` slip & brake temperatures, `damageTracker`, `electrics.values` (`wheelspeed`, `watertemp`, `oiltemp`, `lightbar` for #8), and persists per-`model:configHash` snapshots to `/settings/beamngEarth_vehicles.json`.
  - Compute EWMA consumption (`L/100km` or `kWh/100km`, switching to `L/h` / `kW` at idle), `estRangeKm`, Trip A/B, and route deficit (`estRangeKm < remainingKm * 1.15`).
  - Add `gps.insertWaypoint(lat, lon, name)` in `gps.lua:307` (using existing OSRM `via` support in `server/routing.py:19-37`) + corridor-detour scoring in `server/stationindex.py` so low-range triggers a one-click **`+ Aral (+1.2 km) [Add Stop]`** pill in `BeamNGEarthNav` without wiping the destination.
  - Unify career refuel/EV charging (150–350 kW HPC vs 22 kW AC) with physical 3D bays from `gasstations.lua` (`M.nearby()`), add country/fuel-type/Autobahn-Rasthof pricing via offline `server/countrybounds.py`, and index OSM/Overture `shop=car_repair` / `tire_shop` workshops for paid body/tire/brake/oil servicing (plus `Workshops` map layer).
- **Files:** new `mod/.../vehicleTelemetry.lua`, `gps.lua`, `gasstations.lua`, `finder.lua`, `transportModes.lua`, `core.lua`, `server/stationindex.py`, `server/osmfuel.py`, `server/transport_modes.py`, `server/earthd.py`, `EarthMap.vue`, `mapstations.js`, `EarthTransport.vue`, `BeamNGEarthNav/app.js`.
- **Dependencies:** Feeds #2 (cockpit trip strip), #8 (player siren detection), and #9 (career operating costs).

### #5. Dynamic Autobahn Events: Active `Baustellen` (Lane Closures, Stepped Funnels, Yellow Markings) & `Stauende` Flashers
- **Impact:** Breaks the predictability of empty high-speed cruising with authentic German motorway work zones (`120 -> 100 -> 80 -> 60` funnels, narrowed lanes with yellow temporary markings, flashing arrow trailers, and AI traffic smoothly funneling around barriers) plus automatic tail-end traffic-jam hazard flashers (`Stauende`).
- **Architecture:**
  - Create `autobahnEvents.lua`: discovers straight `>=900 m`, `>=2`-lane motorway segments (seeded by OSM `construction` hints or spaced every 8–15 km, always `>=600 m` ahead).
  - Hook `autobahnEvents.applyGraphOverrides(nodes)` inside `navgraph.lua:335` (`toNodes`, **zero extra `map.reset` calls**): steps upstream edge `speedLimit`/`posted` (`120->100->80->60`), tapers `inRadius->outRadius` over 120 m, reduces `lanesOut` by 1 and shifts node `(x,y)` laterally across the 500 m work zone so AI traffic obeys naturally without hitting barriers.
  - Spawn pooled `TSStatic` work-zone props (`bne_de_barrier.dae`, Vienna `Z 274`/`Z 123` signs, new non-colliding `bne_de_leitbake.dae` cones & blinking `bne_de_warnanhaenger.dae` arrow trailer) plus temporary yellow `DecalRoad` lane strips (`overObjects='true'`, `line_yellow`) and register enforcement corridors into `speedCameras.lua`.
  - Add `Stauende` detection inside the existing 4 Hz `updateTrafficDirector` loop (`navgraph.lua:2964-3412`): when highway traffic drops `<30 km/h` or hard-brakes (`>3.5 m/s²`), the rearmost queued car flashes `electrics.set_warn_signal(1)` and passes the baton rearward as new cars join, while exposing `navgraph.stauAhead()` to `tsr.lua` & `deVms.lua`.
- **Files:** new `mod/.../autobahnEvents.lua`, `navgraph.lua`, `speedCameras.lua`, `core.lua`, 2 lightweight `.dae` assets under `mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/de_roadworks/`.
- **Dependencies:** Perf #1 (3-tier `road_pool` so Autobahn navgraph never stalls); feeds #3 (HUD alerts), #6 (VMS), and #7 (zipper merge).

### #6. Complete Sign-Only German Autobahn Navigation: Live Dynamic LED VMS (`SBA`), Rest Areas, `Z 453` & Yellow Trunk Gantries
- **Impact:** Closes every remaining gap in `deautobahn` so you can turn off the GPS and drive Munich -> Frankfurt purely by authentic overhead signs, while introducing **live weather- & traffic-reactive overhead LED `Streckenbeeinflussungsanlagen` (VMS)** glowing through rain, fog, and night.
- **Architecture:**
  - **Live LED VMS (`server/devms.py` + `deVms.lua`):** Emit static portal gantries + recessed black housings into tile `autobahn` CDAEs on `>=3`-lane German motorways, tunnel approaches, `Kreuz` approaches, and OSM `maxspeed=signals` ways (spaced 1.5–2.5 km). Drive ONLY the nearest 6–8 gantries within 800 m using a small pooled panel swap across **12–16 shared global emissive Materials** (`bne_vms_120`/`100`/`80`/`60`/`end`, green `↓`, red `X`, merge arrows, `Nebel`/`bei Nässe`/`Glätte`/`Stau`/`Baustelle`) driven every 2 s by live `weatherPhysics`, `navgraph.stauAhead`, and `autobahnEvents`—and feed the active VMS limit into `tsr.lua` & `speedCameras.lua`.
  - **Close 5 static `deautobahn` gaps:** (1) Replace `Junction::Rest -> None` in `native/earthfast/src/deautobahn/content.rs:84-92,221` with `Z 314`/`365`/`448.1` Raststätte/Autohof advance boards (+ 4 VzKat atlas pictograms: fuel, restaurant, WC, parking); (2) add post-junction `Zeichen 453` Entfernungstafel distance boards using `places_*.json.gz`; (3) wire already-piped `link_destination_ref_to` (`zur A 9` dashed sub-plate); (4) add `Scheme::Yellow` for divided German `highway=trunk` ("Gelbe Autobahnen") + blue `Z 440` feeder inserts in `dirsigns.py`; (5) add subtle night retroreflectivity (`8–14 nits` via `nightlights.lua`) on overhead gantry white faces and enable German `Z 330.1`/`330.2`/`327` in `roadsigns.py` by default.
- **Files:** `native/earthfast/src/deautobahn/{mod,content,stations,layout,mesh}.rs`, new `server/devms.py`, `server/deautobahn.py`, `server/signstream.py`, `server/dirsigns.py`, `tools/build_de_autobahn_atlas.py`, `de_autobahn.materials.json`, new `mod/.../deVms.lua`, `nightlights.lua`, `roads.lua`.
- **Dependencies:** #1 (weather triggers), #5 (`Baustelle`/`Stau` triggers), Rust kernel `VERSION` bump.

### #7. Smart Autobahn Rechtsfahrgebot, Left-Lane Yield, Rural 2-Lane Overtaking & Zipper Merging (`Reißverschlussverfahren`)
- **Impact:** Replaces passive "train-on-rails" highway/rural traffic with authentic European lane discipline: slower Autobahn cars check mirrors and pull right for a 220 km/h approaching player, rural cars overtake slow trucks with oncoming sightline checks & turn signals, and ramp/work-zone traffic executes true alternating zipper merges.
- **Architecture:**
  - **Curvature- & Slip-Gated `overtake.lua`:** Replace the blanket `shouldSuppressLaneChange` kill-switch (`overtake.lua:56-82`) with geometric straightness (`roadTangentAt` `dot >= 0.992`), speed-scaled smooth transitions (`shiftDist = max(55, v * 4.2)` -> `<0.10 g` lateral), one-shot maneuver lock (`inManeuverUntil`), and closing-speed-scaled `CLEAR_BACK_M`. Add the **human player vehicle** into `overtake.lua`'s vehicle snapshot so left-lane AI immediately yields right when the player closes (`TTC < 6.5 s`).
  - **Rural 2-Lane Passing:** On 2-way `trunk`/`primary`/`secondary` roads behind `<0.72 * limit` vehicles, walk `>=260 m` of navgraph forward to verify straightness (`<18°`), grade (`<6%`), no junction/bridge/tunnel, and `>7.5 s` oncoming TTC; execute left-blinker pass with temporary `speeding.lua` boost and live 0.5 s abort re-check.
  - **Zipper Merge (`zipperMerge.lua`):** Emit compact `merges` descriptors from ramp topology in `server/navgraph.py:550-561` + dynamic `Baustelle` tapers (#5). At 4 Hz, resolve `(mainOuter, merging)` conflicts via courtesy left-lane shift (if inner lane clear) or 2.5 s alternating speed yield + blinker, coordinated through a shared `navgraph.hasExternalControl(id)` hook in `speeding.lua:146-155` and `overtake.lua`'s `busyFn`.
- **Files:** `server/navgraph.py`, `overtake.lua`, `navgraph.lua`, `speeding.lua`, new `mod/.../zipperMerge.lua`.
- **Dependencies:** Optional synergy with #5 (`Baustelle` tapers).

### #8. Emergency Responders (`Einsatzfahrzeuge`) & Live `Rettungsgasse` Corridor Formation
- **Impact:** When an ambulance, fire truck, or Polizei car approaches with sirens wailing—*or when the player flips on their own vehicle's sirens*—multi-lane Autobahn traffic automatically parts left and right in a StVO § 11 Abs. 2 `Rettungsgasse` corridor.
- **Architecture:**
  - Split `'ambulance'`/`'fire'` out of `EXCLUDED_KEYWORDS` (`navgraph.lua:1414`) into `EMERGENCY_KEYWORDS` (quota `0` in normal commuter pools; spawned/promoted only on active `Stau`/`Baustelle` or timed emergency dispatch, exempt from behind-player recycling while active).
  - Create `emergencyCorridor.lua` (4 Hz): triggers whenever any AI responder OR the player (`electrics.values.lightbar >= 2` from #4) is on a `lanesOut >= 2` carriageway. For every same-direction AI car within `[-20 m, +280 m]`, issues a **one-shot latched** `ai.driveInLane("off") + ai.laneChange(nil, pullDist, ±0.48*w) + blinker + yieldSpeed`: leftmost lane pulls left, all other lanes pull right (mirrored for LHT). Releases cleanly once responder passes (`along < -30 m`).
  - Register `emergencyCorridor.isYielding(id)` in `speeding.lua` & `overtake.lua` so yielding cars never fight the corridor.
- **Files:** new `mod/.../emergencyCorridor.lua`, `navgraph.lua`, `speeding.lua`, `overtake.lua`, `core.lua`.
- **Dependencies:** #4 (player `lightbar` telemetry), #7 (shared `busyFn`/`hasExternalControl` hooks).

### #9. Multi-Tier Career Economy, Previewable Contract Board, Chained Backhauls & World/Gemeinde Exploration Tracker
- **Impact:** Transforms standalone transport jobs into a persistent continent-spanning driving career with real operating economics (net profit after fuel, tires, repairs, and Blitzer fines), chained city-to-city backhauls, and a live Fog-of-War / visited-Gemeinden exploration layer on `EarthMap.vue`.
- **Architecture:**
  - Upgrade `/settings/beamngEarth_transport_career.json` to `v2`: split spendable `balance` from lifetime `totalEarnings`, wire `speedCameras.lua` fine/score hooks, expose `bus/regional` & `bus/long`, add per-mode reputation (`taxi`/`bus`/`logistics`/`parcel`), unlockable licenses (`City`, `Regional/Coach`, `Autobahn Express & ADR Hazmat`, plus a Sandbox Unlock toggle), and rank pay multipliers (+0% to +25%).
  - Add `transport_offers_request` in `server/transport_modes.py` returning 3–5 previewable contract cards (origin -> destination, km, cargo/sensitivity badge, gross payout vs. estimated fuel cost) plus **Chained Backhaul Offers** at delivery drop-offs with escalating +15% -> +35% chain bonuses and zero deadhead teleporting.
  - Add server-side `server/exploration.py` backed by a lightweight stdlib `sqlite3` DB in BeamNG `user_dir` (survives cache clears, `<1 ms` spatial bbox queries, zero LuaJIT JSON stall): records driven `z16` (~400 m) cells on ground, discovers countries/regions/towns via `server/placenames.py` + bundled Germany Destatis Gemeinden (`server/data/de_gemeinden.json.gz` via `server/townentry.py:988-1040`), fires subtle discovery bonuses, and renders a toggleable **"Explored"** canvas overlay on `EarthMap.vue:37,1395-1425`.
- **Files:** `transportModes.lua`, `speedCameras.lua`, `earthTransportStore.js`, `EarthTransport.vue`, `EarthMap.vue`, `core.lua`, `settings.lua`, `server/transport_modes.py`, new `server/exploration.py`, `server/earthd.py`.
- **Dependencies:** #4 (fuel/wear/repair operating costs).

### #10. Tactile Acoustic World: Bridge Expansion-Joint Double-Thumps, Tunnel Radio Static, Wet Tire Spray & Speed-Scaled Rumble Strips
- **Impact:** Delivers instant, unmistakable physical presence at 200+ km/h using geometry *already streamed to the client*—wheelbase-timed `ba-dum` bridge abutment/joint thumps, mountain-tunnel FM radio fade/static, overpass aerodynamic pass-by whooshes, wet tire spray & cabin rain patter, and German Autobahn `Rüttelstreifen`.
- **Architecture:**
  - Create `bridgeAudio.lua`: reuses `deck_spans` polylines & `abut` bitmasks already received by `deckguard.lua` (extended optionally in `server/deckspans.py:110-196` with bridge `kind` from `bridgetypes.py` & multi-span pier `joints`). Crossing a joint at `v > 4 m/s` fires a speed-scaled front-axle thump from a 4-emitter pool + rear-axle thump delayed by `wheelbase / v`, plus subtle steel-truss deck hum on `kind == 1` bridges.
  - Hook `ambience.inTunnel()` into `locationRadio.lua` to ramp `signalQuality` (`1 -> 0` over 35 m inside long tunnels) with static overlay in the radio HUD.
  - Add overpass (`Level_Under_Bridge_A`) high-speed air-reflection whoosh, wetness×speed tire spray loop + interior-cam rain-on-roof patter in `ambience.lua`, and upgrade `rumble.lua:46-56` with continuous speed-scaled pitch/volume (`setVolumePitchCT`) + German Autobahn outer edge lines in `server/navgraph.py`.
- **Files:** new `mod/.../bridgeAudio.lua`, `ambience.lua`, `locationRadio.lua`, `rumble.lua`, `deckguard.lua`, `server/deckspans.py`, `server/navgraph.py`, tiny CC0 `.wav` assets in `mod/beamng_earth/levels/beamng_earth/art/sound/`.
- **Dependencies:** #1 (wetness for tire spray; tunnel rain/wind fix).

---

## 2. Top 6 High-Impact Performance & Zero-Stutter Upgrades
*(Ranked by Stutter/Latency Reduction × Risk Profile)*

### Perf #1. Fix `road_pool.pause_low` Autobahn Deadlock with 3-Tier Priority Lanes
- **Root Cause:** At `>28 m/s`, `server/earthd.py:10751-10755` calls `road_pool.pause_low` whenever `roads_busy` is true—which is ~100% of the time at 250 km/h (1 new 256 m tile every 3.7 s). Because `server/pools.py:501-505` freezes ALL `submit_low` work, `build_navgraph()` (`earthd.py:2418-2420`) and `warm_roads()` `plan_cell` (`earthd.py:4281`) **starve indefinitely**—freezing minimap roads, speed limits, traffic spawning, and upcoming road grading. Also removes hot-loop `inspect.signature()` calls at `earthd.py:10758` & `server/roads.py:12970`.
- **Fix:** Upgrade `RespawningPool` to 3 priority tiers: **Tier 0** (`deck_first`, forward `fast_lane`, immediate `plan_cell`), **Tier 1** (`navgraph`, 1.5–4 km `plan_cell`, guardrail veg — never hard-paused; guaranteed 1 worker or `2.5 s` aging promotion), **Tier 2** (deferred scenery upgrades, distant props — paused cleanly during bursts).
- **Estimated Gain:** Eliminates **>30 s Autobahn navgraph/minimap/traffic freezes** (restoring **<1.5 s** updates); cuts cold highway terrain-block wait times by **2–6 s**.
- **Files:** `server/pools.py`, `server/earthd.py`, `server/roads.py`.

### Perf #2. Fix `trees.lua:1851` Unboxed Dirty Bug, Coalesce/Isolate `be:reloadCollision()` & Fix Governor Ramp-Down Starvation
- **Root Cause:**
  1. `trees.lua:1851` calls unboxed `roads.requestCollision()` before its boxed loop, defeating `onlyColliderDirt` deferral (`roads.lua:2849`) and triggering unnecessary 20–165 ms global collision rebuilds (`terrainpatch.lua:152,184` does the same).
  2. `M.AHEAD_LEAD_S = 0` (`roads.lua:197`) + unbatched bridge arrivals cause rapid-fire global reloads un-isolated from `trees`/`farfield` frames.
  3. On every 250 km/h terrain hop (every 3.7–5.5 s), `governor.lua:48,478-493` ramps `b` down at `0.1 ms/frame` from `6.0 ms` -> **60 frames (1–2 s) of streaming starvation** before a ~11 ms `.ter` swap runs.
- **Fix:** Pass bounding boxes exclusively in `trees.lua:1851` & `terrainpatch.lua:152`; drain up to 2–3 ready upcoming `deck`/`tunnel`/`walkcol` entries in `walkQ` immediately before firing `be:reloadCollision()` + re-enable `AHEAD_LEAD_S = 14`; isolate `be:reloadCollision()` via `gov:requestQuietSpike()` (suppressing `trees`/`farfield` that frame so the dt median filter rejects it); scale `RAMP_DOWN_HEAVY = max(0.1, b / 6)` for `.ter` swaps (60 frames -> 6–8 frames).
- **Estimated Gain:** **40–60% fewer `be:reloadCollision()` stalls** (saving 1–3 s/min of physics-thread freezes); **+35–45% streaming budget reclaimed** during 250 km/h terrain hops.
- **Files:** `mod/.../trees.lua`, `terrainpatch.lua`, `roads.lua`, `governor.lua`, `core.lua`.

### Perf #3. Sliding-Window 0–4 km Route-Predictive Pre-Streaming & Direct `route_xy` Injection
- **Root Cause:** `server/earthd.py:8182-8246` (`route_download`) runs 5 sequential loops across the entire `20 km` route (stalling `plan_cell` behind 20 km of imagery downloads, never advancing with car progress, and never pre-building road/bridge geotiles). Whenever `reach.Tree` drops out (`server/roads.py:12585-12596`), `geo_wanted`, `warm_roads`, `download_ahead`, and `navgraph` fall back to straight-line tangents off-curve. Meanwhile `deckguard.lua:52` caps `LOOK_MAX_M = 900 m`, shorter than the `1046 m` stopping+lead distance at 252 km/h.
- **Fix:** Send `routeS = gps.progressS()` in `pose` (`core.lua:2034`) + `route_sync` for non-OSRM routes. Convert `route_download` into a **500 m slice-interleaved sliding window `[routeS, routeS + 4000 m]`**: per slice nearest-first, run `(1) DEM+roads -> (2) plan_cell+roadsurf -> (3) fast_lane prebuild_geo for bridge/highway tiles -> (4) imagery`. Inject `route_xy` directly into `roads.geo_wanted()`, `warm_roads()`, `reach.cells_wanted()`, `deckspans.py`, and `navgraph` center lookahead (`min(1200 m, v*15s)` along route), and raise `deckguard` `LOOK_MAX_M` to `1400 m`.
- **Estimated Gain:** **4–12 s faster bridge & road arrival** on curved routes at 250+ km/h; eliminates **>80% of `deckguard` hard holds** and off-curve wasted tile builds.
- **Files:** `server/routeahead.py`, `server/earthd.py`, `server/roads.py`, `server/reach.py`, `server/deckspans.py`, `mod/.../core.lua`, `gps.lua`, `deckguard.lua`, `turnByTurn.lua`.

### Perf #4. Eliminate Unbudgeted City Spikes (`b3dmr` Pacing, Chunked `navgraph` & Additive `fast_lane` Delta Upgrades)
- **Root Cause:**
  1. `roads.lua:770-789,1354-1365` spawns every 3DMR landmark synchronously inside the network handler (calling `readFile` + `loadJsonMaterialsFile` + `createObject` per object, bypassing `governor` -> **50–300 ms city freezes**).
  2. `navgraph.lua:409,546,3911` synchronously reads & `jsonDecode`s 2–6 MB files (**10–40 ms**), rewrites `M.RULES_FILE` on every apply, and runs `map.reset` (~40 ms) without spike isolation.
  3. `roads.lua:1312` drops and recreates live roads/bridges/guardrails when `fast_sent` tiles upgrade to full scenery (`dropTile` -> road blink + duplicate collision reload).
- **Fix:** Route `data.b3dmr` through `walkQ` under `governor` with server-versioned `b3dmrMatRev`; cache `M.RULES_FILE` writes and skip highway `map.reset` when car+traffic stay inside corridor + isolate via `requestQuietSpike`; add additive `merge = true` (`roads_scenery`) upgrades in `blockworker.py` & `roads.lua` that keep live road/deck/guardrail meshes untouched.
- **Estimated Gain:** Eliminates **50–300 ms** 3DMR landmark freezes; cuts `navgraph` stalls from **10–40 ms -> <2 ms/frame** and highway `map.reset` count by **50–70%**; cuts `fast_lane` upgrade server CPU & Lua churn by **40–50%** with zero road blink.
- **Files:** `mod/.../roads.lua`, `governor.lua`, `navgraph.lua`, `server/roads.py`, `server/blockworker.py`, `server/navgraph.py`, `server/earthd.py`.

### Perf #5. Compact Binary IPC Framing (`0x01`) Directly Into LuaJIT FFI Buffers
- **Root Cause:** Inline `veg_tile`, `props`/`guardrails`, `deck_spans`, and `navgraph` payloads reach ~1 MB of nested JSON arrays (`net.lua:37-39,75-81`), allocating **4–8 MB of transient Lua tables per tile** only for `trees.lua:942-951` to immediately repack them into `ffi.new('double[?]')`—driving `gcpace.lua` toward 116–310 ms full-GC cliffs.
- **Fix:** Add backward-compatible binary magic byte `0x01` (negotiated via `hello.binProto = 1`) in `server/protocol.py` & `framing.lua`: `[0x01][uint8 type][uint32 hdrLen][hdrJson][packed int32/float32 LE blob]`. Workers serialize contiguous numpy bytes directly; Lua unpacks fixed-point `int32` (mm/cm) or `ffi.copy` straight into pre-allocated FFI buffers with **zero** intermediate Lua tables. Enable optional `orjson` fast path on remaining Python JSON frames.
- **Estimated Gain:** **3.5–5× smaller IPC wire payloads**; **60–80% less Lua transient GC churn** in dense cities/forests; dense tile decode drops from **4–8 ms -> <0.6 ms**.
- **Files:** `server/protocol.py`, `server/blockworker.py`, `server/navgraph.py`, `server/deckspans.py`, `mod/.../framing.lua`, `net.lua`, `trees.lua`, `roads.lua`, `navgraph.lua`.

### Perf #6. Eliminate Per-Frame `O(N)` Lua Scans, Closure Churn & CEF Minimap Serialization Hitches
- **Root Cause:**
  1. `trees.lua:1661-1666,1789-1830` scans up to **5,500+ tiles** on *every* frame when any guardrail tile is present.
  2. `roads.lua:2734-2765,3034-3210` runs multiple `O(N)` `walkQ` scans (`urgentWalk` + `O(N*k)` `nextWalk` + `table.remove` + `hasDueForward`) and re-allocates `surfaceKeys` per frame.
  3. `minimaproads.lua:194-225` allocates & sorts 2,500 segments (`~100 KB` CEF JSON push) and `turnByTurn.lua:989-1023` pushes fresh pose tables at 60 Hz; `collisionfoci.lua:91-148` allocates 2 anonymous closures per vehicle every 0.5 s; `core.lua:2962-3287` runs 8+ `require()` lookups per frame.
- **Fix:** Maintain a tiny dedicated `barrierTileList` (`O(5-20)` tiles) in `trees.lua`; single-pass `walkQ` selection with `table.clear` scratch tables & `O(1)` swap-remove; zero-closure `pcall(o.getJBeamFilename, o)` with per-ID cache in `collisionfoci.lua`; hoist `core.lua` module refs; reuse buffers in `minimaproads.lua`, throttle `BeamNGEarthNavPose` to 30 Hz (delta-gated), and reduce highway minimap `maxSegs` to ~600–800 major segments. *(Stretch: probe-gated `TSStatic` object pooling in `farfield.lua` & `roads.lua` for another 20–40% spawn/delete reduction after verifying Torque3D `shapeName` reuse safety.)*
- **Estimated Gain:** **1.5–4.0 ms/frame steady-state Lua CPU saved**; **15–30 MB/min lower GC allocation rate**; removes **5–15 ms CEF minimap hitches**.
- **Files:** `mod/.../trees.lua`, `roads.lua`, `core.lua`, `collisionfoci.lua`, `minimaproads.lua`, `turnByTurn.lua`.

---

## 3. Recommended 3-Phase Execution Roadmap

### Phase A — Foundation, Zero-Stutter High-Speed Core & Day-1 Bug Fixes (~1.5–2 weeks)
*Goal: Make 250+ km/h Autobahn & dense-city driving butter-smooth and repair all 6 verified broken seams before layering new systems.*

#### Agent A1 — Backend Streaming & Route Corridor (`server/`)
- [x] **Perf #1:** Upgrade `RespawningPool` in `server/pools.py` to 3 priority tiers (Tier 0 immediate, Tier 1 `navgraph`/1.5–4 km `plan_cell`/guardrail veg with 2.5 s aging guarantee, Tier 2 deferred scenery), and remove hot-loop `inspect.signature()` calls in `server/earthd.py:10758` & `server/roads.py:12970`.
- [x] **Perf #3 (Server):** Convert `route_download()` (`server/routeahead.py`, `server/earthd.py:8115-8247`) into a 500 m slice-interleaved sliding window `[routeS, routeS + 4000 m]` and inject `route_xy` directly into `roads.geo_wanted()`, `warm_roads()`, `reach.cells_wanted()`, `deckspans.py`, and `navgraph` lookahead (`min(1200 m, v*15s)`).
- [x] **Perf #4 (Server):** Emit additive `roads_scenery` (`merge = true`) delta upgrades in `server/roads.py` / `server/blockworker.py` and `b3dmrMatRev` versioning.

#### Agent A2 — Lua Frame-Time & Collision Polish (`mod/.../trees.lua`, `roads.lua`, `governor.lua`, `terrainpatch.lua`, `collisionfoci.lua`, `deckguard.lua`)
- [x] **Perf #2:** Fix unboxed `roads.requestCollision()` in `trees.lua:1851` & `terrainpatch.lua:152,184`; coalesce ready `deck`/`tunnel`/`walkcol` items before `be:reloadCollision()` + set `AHEAD_LEAD_S = 14`; add `gov:requestQuietSpike()` and scale `RAMP_DOWN_HEAVY` (`60 -> 6–8` frames) for `.ter` swaps.
- [x] **Perf #3 (Client):** Send `routeS = gps.progressS()` in `pose` (`core.lua:2034`) + `route_sync` for non-OSRM routes, and raise `deckguard.lua:52` `LOOK_MAX_M` to `1400 m`.
- [x] **Perf #4 (Client):** Route `data.b3dmr` through `walkQ` under `governor` and support additive `roads_scenery` (`merge = true`) in `roads.lua` without dropping live road/bridge/guardrail meshes.
- [x] **Perf #6:** Add `barrierTileList` in `trees.lua`, single-pass `walkQ` + `O(1)` swap-remove in `roads.lua`, zero-closure `collisionfoci.lua`, hoisted `core.lua` refs, and buffer-reused / throttled `minimaproads.lua` + `turnByTurn.lua` pose pushes.

#### Agent A3 — Quick-Win Environment Fixes & Acoustic Polish (`weather.lua`, `ambience.lua`, `locationRadio.lua`, `rumble.lua`, `bridgeAudio.lua`)
- [x] **Tunnel & Thunder Fix:** Suppress `bngEarthRain`/`bngEarthSnow` particles and `setGroundWind` inside `ambience.inTunnel()`; implement `msg.thunder` lightning flashes + speed-of-sound delayed thunder.
- [x] **Feature #10 (Acoustics):** Build `bridgeAudio.lua` (wheelbase-timed `ba-dum` abutment/expansion-joint thumps + steel-truss hum from `deck_spans`), tunnel FM radio signal fade/static in `locationRadio.lua`, overpass `Level_Under_Bridge_A` pass-by whoosh in `ambience.lua`, and speed-scaled `rumble.lua` + DE Autobahn outer edge `Rüttelstreifen` in `server/navgraph.py`.

#### Agent A4 — HUD & Career Seam Repairs (`turnByTurn.lua`, `statusbar.lua`, `transportModes.lua`, `speedCameras.lua`, `earthTransportStore.js`)
- [x] Fix `turnByTurn.lua:1102` (`ng.roadProfileAt` -> `ng.speedProfileAt`) and `statusbar.lua:51` (`Autobahn ∞` via `unlimited` flag).
- [x] Preserve OSRM `step.lanes` in `turnByTurn.lua:538-549`.
- [x] Wire `speedCameras.lua` <-> `transportModes.lua` (`deductFine`, `hasActiveJob`, `getActiveJob`, `applyScorePenalty`, `isEmergencyRun`), split `balance` from `totalEarnings`, and expose `bus/regional` + `bus/long` in `earthTransportStore.js`.

---

### Phase B — Living Physics, Native Cockpit HUD, TSR & Next-Gen Traffic AI (~2–3 weeks)
*Goal: Transform the moment-to-moment driving feel—grip physics, cockpit instrumentation, and intelligent European traffic.*

> **Status (`feat/phase-b-immersion-systems`):** B1 live wet/snow/ice grip, >90 km/h aquaplaning and bridge black ice (`Brückenglätte`); B2 German TSR (`Autobahn ∞`, town 50, roadworks, camera distance, overspeed +10 km/h) and Trip A/B with range and `L/100 km`/`kWh/100 km`; B3 `Rettungsgasse`, `Reißverschlussverfahren` and strict `Rechtsfahrgebot` with truck uphill restraint. **Deferred to a later pass:** 5-step PBR wet sheen, wet tyre spray/cabin patter audio, virtual-cockpit projection, 6-bit `e[14]` TSR server flags, OSRM turn-lane bar, route-detour core, responder promotion, `autobahnEvents.lua` cone/flasher props.

#### Agent B1 — Live Weather Physics & Wet Sheen (`server/weather.py`, `weatherPhysics.lua`, `weather.lua`, `tunnel.materials.json`)
- [x] **Feature #1:** Extend `server/weather.py` with `past_hours=3` (`wetness0`, `snowCover`, `freezeRisk`); build `weatherPhysics.lua` for in-place `be:setGroundModel` dry/wet/snow/ice grip blending, `ASPHALT_BRIDGE` black-ice differential (`<= 2.0 °C`), 5-step PBR wet road sheen, >80 km/h puddle aquaplaning, and wet tire spray + cabin rain-patter audio.

#### Agent B2 — Unified Telemetry, TSR & Native Cockpit Infotainment (`tsr.lua`, `vehicleTelemetry.lua`, `dashboard.lua`, `beamng_earth_dashboard.js`, `BeamNGEarthNav/app.js`, `gps.lua`, `navgraph.py`)
- [x] **Feature #3 (TSR):** Pack 6-bit TSR flags `e[14]` in `server/navgraph.py` + `townSignGates`; decouple global OSM `highway=speed_camera`; build `tsr.lua` (StVO priority stack, weather-scaled sharp-curve advisory, `Ortsschild`, directional Blitzer/Stau alerts + WebAudio chimes + OSRM turn-lane bar).
- [x] **Feature #4 (Telemetry & Detour Core):** Build 1 Hz unified ICE/EV `vehicleTelemetry.lua` (range, `L/100km`/`kWh/100km`, Trip A/B, route deficit detection) + `gps.insertWaypoint()` one-click along-route station detour.
- [ ] **Feature #2 (Virtual Cockpit):** Add `setRoute` & diff-gated `setOverlay` channels in `dashboard.lua`; render GPS route ribbon, turn/lane card, German TSR stack, trip/range strip, and night palette in `beamng_earth_dashboard.js`; add `auto_cockpit` & `minimal_tsr` HUD modes in `turnByTurn.lua` / `EarthNav.vue`.

#### Agent B3 — Next-Gen Traffic AI, Autobahn Events & Emergency Ecosystem (`overtake.lua`, `speeding.lua`, `navgraph.lua`, `autobahnEvents.lua`, `zipperMerge.lua`, `emergencyCorridor.lua`)
- [x] **Feature #5 (Autobahn Events):** Build `autobahnEvents.lua` (`Baustelle` navgraph lane-shift/funnel overrides inside `navgraph.toNodes`, pooled cones/barriers/blinking arrow trailer, yellow `DecalRoad` lane strips) + `Stauende` tail-end hazard flasher baton in `updateTrafficDirector`.
- [x] **Feature #7 (Smart AI & Zipper Merge):** Replace `overtake.lua:56-82` blanket suppression with curvature/speed-scaled lane changes, include player vehicle in `overtake.lua` for left-lane mirror yield, add rural 2-lane sightline overtaking, and build `zipperMerge.lua` (`Reißverschlussverfahren` at `navgraph.py` ramp merges & `Baustelle` tapers).
- [x] **Feature #8 (Emergency & `Rettungsgasse`):** Separate `EMERGENCY_KEYWORDS` in `navgraph.lua`, spawn/promote responders on incidents, and build `emergencyCorridor.lua` (one-shot latched StVO § 11 Abs. 2 `Rettungsgasse` parting for AI responders & player sirens).

---

### Phase C — Sign-Only German Autobahn Crown Jewel, Deep Career & Binary IPC (~2–3 weeks)
*Goal: Deliver full long-term progression, sign-only Autobahn immersion, and next-gen IPC memory efficiency.*

#### Agent C1 — German Autobahn VMS & Sign-Only Completion (`native/earthfast/src/deautobahn/`, `server/devms.py`, `deVms.lua`, `nightlights.lua`)
- [ ] **Feature #6 (Live VMS):** Build `server/devms.py` + `deVms.lua` with static portal gantries in `deautobahn` CDAEs and pooled 12–16 shared emissive LED Materials driven live by `weatherPhysics`, `Stauende`, and `Baustelle`, wired into `tsr.lua` & `speedCameras.lua`.
- [ ] **Feature #6 (Static Gaps):** Implement `Junction::Rest` Raststätte/Autohof advance boards (+ 4 VzKat pictograms), post-junction `Zeichen 453` Entfernungstafel, `link_destination_ref_to` (`zur A 9`) plates, yellow `highway=trunk` gantries + `Z 440` feeders, subtle night retroreflectivity, and default DE `Z 330.1`/`330.2`/`327`.

#### Agent C2 — Persistent Career Economy, Fleet Wear, OSM Workshops & Exploration (`server/exploration.py`, `server/stationindex.py`, `server/transport_modes.py`, `transportModes.lua`, `EarthTransport.vue`, `EarthMap.vue`)
- [ ] **Feature #4 (Fleet & Workshops):** Persist per-vehicle fuel/EV/odometer/tire/brake/engine wear in `/settings/beamngEarth_vehicles.json`; unify physical 3D pump & EV HPC charging in `gasstations.lua`/`transportModes.lua`; add regional/fuel-type/`Rasthof` pricing via `countrybounds.py`; index & activate `shop=car_repair` workshops + `Workshops` map layer.
- [ ] **Feature #9 (Career & Exploration):** Upgrade career ledger to `v2` (mode reputation, licenses, rank bonuses, sandbox unlock); add `transport_offers_request` Contract Board & Chained Backhaul contracts; build SQLite-backed `server/exploration.py` (`z16` driven cells + countries/regions/DE Gemeinden) & **"Explored"** canvas overlay on `EarthMap.vue`.

#### Agent C3 — Binary IPC Framing (`server/protocol.py`, `blockworker.py`, `framing.lua`, `net.lua`, `trees.lua`)
- [ ] **Perf #5:** Implement capability-negotiated `0x01` binary IPC framing unpacking `veg_tile`, `props`/`guardrails`, `deck_spans`, and `navgraph` directly into LuaJIT FFI buffers without intermediate Lua tables + optional `orjson` fast path on Python JSON frames (plus probe-gated `TSStatic` pooling in `farfield.lua`/`roads.lua`).
