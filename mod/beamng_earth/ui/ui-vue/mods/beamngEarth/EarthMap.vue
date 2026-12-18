<template>
  <div
    class="earth-map"
    :class="[{ embedded }, 'theme-' + resolvedTheme, 'style-' + mapSettings.style]"
    @keydown.esc.stop="onEscape"
    tabindex="-1"
    ref="rootEl"
    v-bng-on-ui-nav:action_2,context="onNavDeclared"
  >
    <!-- Map canvas: GPU-transformed stage (tiles, vector/3D buildings, overlays, interactive pins) -->
    <div
      class="map-view"
      ref="viewEl"
      @pointerdown="onDown"
      @wheel.prevent="onWheel"
      @dblclick.prevent="onDblClick"
      @contextmenu.prevent="onContext"
    >
      <div class="map-stage" ref="stageEl">
      <template v-for="L in tileLayers" :key="L.id">
        <img
          v-for="t in L.fallback"
          :key="L.id + t.key"
          class="map-tile"
          :class="!L.overlay ? styleCfg.tileClass : 'tile-labels-' + resolvedTheme"
          :src="t.src"
          :style="{ left: t.left + 'px', top: t.top + 'px', width: t.size + (L.overlay ? 0 : 1) + 'px', height: t.size + (L.overlay ? 0 : 1) + 'px' }"
          draggable="false"
        />
        <img
          v-for="t in L.tiles"
          :key="L.id + ':' + t.key"
          class="map-tile"
          :class="!L.overlay ? styleCfg.tileClass : 'tile-labels-' + resolvedTheme"
          :src="t.src"
          :style="{ left: t.left + 'px', top: t.top + 'px', width: t.size + (L.overlay ? 0 : 1) + 'px', height: t.size + (L.overlay ? 0 : 1) + 'px' }"
          draggable="false"
          @load="onTileLoad"
          @error="onTileError($event, t)"
        />
      </template>

      <!-- Crisp HiDPI Vector Map (z >= 14.0) + 2D/3D Building Footprints (with overscan padding for zero-redraw GPU panning) -->
      <canvas v-show="vectorVisible" ref="vectorEl" class="vector-canvas"
              :style="{ left: -vecPad + 'px', top: -vecPad + 'px', width: vecW + 'px', height: vecH + 'px' }" />
      <canvas v-show="buildings3dVisible" ref="buildingsEl" class="buildings-canvas"
              :style="{ left: -vecPad + 'px', top: -vecPad + 'px', width: vecW + 'px', height: vecH + 'px' }" />
      <canvas v-show="debugOn" ref="debugEl" class="debug-canvas" :width="w" :height="h" />
      <canvas v-show="cacheOn" ref="cacheEl" class="cache-canvas" :width="w" :height="h" />

      <!-- Pre-cached areas & selection box -->
      <div v-for="a in areaRects" :key="'ar' + a.id" class="area-rect" :class="a.cls"
           :style="{ left: a.x + 'px', top: a.y + 'px', width: a.w + 'px', height: a.h + 'px' }">
        <span class="area-rect-label">{{ a.name }}</span>
      </div>
      <div v-if="selectRect" class="area-rect selecting"
           :style="{ left: selectRect.x + 'px', top: selectRect.y + 'px', width: selectRect.w + 'px', height: selectRect.h + 'px' }" />
      <div v-if="selecting" class="pad-hint" :class="{ 'below-gps': !!state.gps }">{{ selectHint }}</div>

      <!-- Controller crosshair -->
      <div v-if="padMode" class="pad-cross" />
      <div v-if="padMode && !selecting" class="pad-hint" :class="{ 'below-gps': !!state.gps }">
        Right stick: move &middot; LT / RT: zoom &middot; A: {{ state.gps ? "clear GPS" : "set GPS here" }}
        &middot; X: teleport &middot; Y: {{ state.gps && state.gps.autodrive ? "stop autodrive" : "autodrive" }} &middot; B: back
      </div>

      <!-- Vector SVG overlay: borders, highways, German A/B shields, anti-aliased route + chevrons, optional grid -->
      <svg class="map-grid" :width="w" :height="h">
        <g v-if="layersOn" :transform="lineTransform">
          <polyline v-for="(p, i) in stateLines" :key="'s' + i" class="layer-state" :points="p" />
          <polyline v-for="(p, i) in borderLines" :key="'b' + i" class="layer-border" :points="p" />
        </g>
        <g v-if="hwShown" :transform="lineTransform" :class="{ 'hw-far': hwFar }">
          <polyline v-for="(p, i) in usRouteLines" :key="'u' + i" class="hw-us" :points="p" />
          <polyline v-for="(p, i) in interstateLines" :key="'ic' + i" class="hw-i-casing" :points="p" />
          <polyline v-for="(p, i) in interstateLines" :key="'i' + i" class="hw-i" :points="p" />
        </g>
        <polyline v-for="r in areaRoutes" :key="'rt' + r.id" class="area-route" :class="r.cls" :points="r.points"
                  :style="{ strokeWidth: r.px + 'px' }" />
        <polyline v-if="transportPolyline" class="transport-line" :points="transportPolyline" />

        <!-- High-contrast anti-aliased route polyline: traveled vs remaining + directional chevrons -->
        <polyline v-if="routeDone" class="route-done-casing" :points="routeDone" />
        <polyline v-if="routeDone" class="route-done" :points="routeDone" />
        <polyline v-if="routeAhead" class="route-line-shadow" :points="routeAhead" />
        <polyline v-if="routeAhead" class="route-line-casing" :points="routeAhead" />
        <polyline v-if="routeAhead" class="route-line" :points="routeAhead" />
        <g v-if="mapSettings.routeChevrons && routeChevronList.length" class="route-chevrons">
          <g v-for="(ch, i) in routeChevronList" :key="'ch' + i"
             :transform="`translate(${ch.x},${ch.y}) rotate(${ch.angleDeg})`">
            <path d="M -3,-3 L 2,0 L -3,3" class="route-chevron" />
          </g>
        </g>

        <!-- US highway shields -->
        <g v-for="s in hwShields" :key="s.key" :transform="s.transform" class="hw-shield">
          <path :d="s.body" :class="s.kind === 'I' ? 'shield-i' : 'shield-us'" />
          <path v-if="s.top" :d="s.top" class="shield-i-top" />
          <text :y="s.kind === 'I' ? 6.5 : 3.5" class="shield-num" :class="[s.kind === 'I' ? 'num-i' : 'num-us', { small: s.small }]">{{ s.name }}</text>
        </g>

        <!-- German Autobahn (A) & Bundesstraße (B) highway shields -->
        <g v-for="ds in deShieldMarkers" :key="ds.key" :transform="`translate(${ds.sx.toFixed(1)},${ds.sy.toFixed(1)})`" class="de-shield">
          <path v-if="ds.kind === 'A'" d="M -13,-6 L 0,-9 L 13,-6 L 13,6 L 0,9 L -13,6 Z" class="shield-de-a" />
          <rect v-else x="-13" y="-8" width="26" height="16" rx="3" class="shield-de-b" />
          <text y="3.5" class="shield-de-num" :class="ds.kind === 'A' ? 'num-a' : 'num-b'">{{ ds.label }}</text>
        </g>

        <!-- Optional Lat/Lon Telemetry Grid (default OFF) -->
        <g v-if="mapSettings.telemetryGrid">
          <g v-for="g in grid" :key="g.key">
            <line :x1="g.x1" :y1="g.y1" :x2="g.x2" :y2="g.y2" :class="g.cls" />
            <text v-if="g.label" :x="g.lx" :y="g.ly" class="grid-label">{{ g.label }}</text>
          </g>
        </g>

        <template v-if="layersOn">
          <text v-for="l in countryLabels" :key="'c' + l.name" :x="l.x" :y="l.y" class="layer-country">{{ l.name }}</text>
          <g v-for="l in placeLabels" :key="'p' + l.name + l.x.toFixed(0)">
            <circle :cx="l.x" :cy="l.y" :r="l.rank ? 3 : 2" class="layer-dot" />
            <text :x="l.x + 6" :y="l.y - 3" class="layer-place" :class="{ capital: l.rank }">{{ l.name }}</text>
          </g>
        </template>
      </svg>

      <!-- Saved places pins -->
      <div
        v-for="p in placeMarkers"
        :key="'p' + p.id"
        class="marker place"
        :style="{ left: p.sx + 'px', top: p.sy + 'px' }"
        @pointerdown.stop
        @mousedown.stop
        @click.stop="openPlaceCard({ lat: p.lat, lon: p.lon, name: p.name, kind: 'place', savedId: p.id })"
      >
        <div class="pin-saved">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="poi.POI_ICONS.place" /></svg>
        </div>
        <div v-if="panelOpen || view.z >= 13" class="marker-label">{{ p.name }}</div>
      </div>

      <!-- Interactive clustered / decluttered POI pins (Fuel w/ brand colors, EV, Supermarkets, Transit, Speed Cameras, Landmarks) -->
      <div
        v-for="m in poiMarkers"
        :key="m.id || ('poi_' + m.kind + '_' + m.lat + '_' + m.lon)"
        class="marker poi-pin"
        :class="[m.kind, { cluster: m.cluster }]"
        :style="{ left: m.sx + 'px', top: m.sy + 'px', '--pin-color': m.color }"
        :title="m.name || m.badge"
        @pointerdown.stop
        @mousedown.stop
        @click.stop="onPoiClick(m)"
      >
        <div v-if="m.cluster" class="poi-cluster">{{ m.count }}</div>
        <template v-else>
          <div class="poi-dot">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="m.icon" /></svg>
          </div>
          <div v-if="m.showLabel" class="marker-label">{{ m.name || m.badge }}</div>
        </template>
      </div>

      <!-- Transport job stops -->
      <div
        v-for="ts in transportMarkers"
        :key="'tm' + ts.index"
        class="marker transport-stop"
        :class="{ done: ts.done, current: ts.current }"
        :style="{ left: ts.sx + 'px', top: ts.sy + 'px' }"
        :title="ts.name + (ts.address ? ' · ' + ts.address : '')"
        @pointerdown.stop
        @mousedown.stop
        @click.stop="focusTransportStop(ts)"
      >
        <div class="tm-pin">{{ ts.index }}</div>
        <div v-if="ts.current || view.z >= 13" class="marker-label">{{ ts.name }}</div>
      </div>

      <!-- Power plants -->
      <div
        v-for="m in plantMarkers"
        :key="'pl' + m.id"
        class="marker station plant"
        :class="{ closed: m.closed }"
        :style="{ left: m.sx + 'px', top: m.sy + 'px' }"
        :title="mp.title(m)"
        @pointerdown.stop
        @mousedown.stop
        @click.stop="openPlaceCard({ lat: m.lat, lon: m.lon, name: m.name || 'Power plant', kind: 'landmark', badge: m.fuel || 'Power' })"
      >
        <div class="station-icon">{{ mp.ICON[m.fuel] }}</div>
        <div v-if="m.showLabel" class="marker-label">{{ m.name }}</div>
      </div>

      <!-- Live air traffic -->
      <div
        v-for="a in airMarkers"
        :key="'a' + a.h"
        class="marker aircraft"
        :class="{ ground: a.g }"
        :style="{ left: a.sx + 'px', top: a.sy + 'px' }"
        :title="a.title"
        @pointerdown.stop
        @mousedown.stop
        @click.stop="openPlaceCard({ lat: a.lat, lon: a.lon, name: a.label, kind: 'landmark', badge: 'Aircraft' })"
      >
        <svg class="aircraft-icon" viewBox="-12 -12 24 24" :style="{ transform: 'rotate(' + a.rot + 'deg)' }"><path :d="ma.PLANE" /></svg>
        <div v-if="a.showLabel" class="marker-label">{{ a.label }}</div>
      </div>

      <!-- Route origin pulse -->
      <div v-if="routeOriginScreen" class="marker route-origin" :style="{ left: routeOriginScreen.x + 'px', top: routeOriginScreen.y + 'px' }">
        <div class="origin-dot"></div>
      </div>

      <!-- Pulsing GPS destination marker -->
      <div v-if="gpsScreen" class="marker gps" :style="{ left: gpsScreen.x + 'px', top: gpsScreen.y + 'px' }">
        <div class="dest-pulse"></div>
        <div class="flag"></div>
      </div>

      <!-- Selected place pin -->
      <div v-if="selectedPlaceScreen" class="marker selected-pin" :style="{ left: selectedPlaceScreen.x + 'px', top: selectedPlaceScreen.y + 'px' }">
        <div class="selected-ring"></div>
        <div class="selected-dot"></div>
      </div>

      <!-- Waypoint stops -->
      <div v-for="m in stopMarkers" :key="'st' + m.n" class="marker stop" :style="{ left: m.sx + 'px', top: m.sy + 'px' }"
           :title="m.name">
        <div class="stop-pin">{{ m.n }}</div>
      </div>

      <!-- Search preview pin -->
      <div v-if="searchPreview" class="marker search-preview" :class="{ outside: searchPreview.offscreen }"
           :style="{ left: searchPreview.x + 'px', top: searchPreview.y + 'px' }">
        <div class="preview-pin"><svg viewBox="0 0 24 24" aria-hidden="true"><path :d="sm.icon(searchPreview.result.kind)" /></svg></div>
        <div class="preview-name">{{ searchPreview.offscreen ? 'Outside view · ' : '' }}{{ searchPreview.result.name }}</div>
      </div>

      <!-- Pending target -->
      <div v-if="target" class="marker target" :style="{ left: targetScreen.x + 'px', top: targetScreen.y + 'px' }">
        <div class="cross"></div>
      </div>

      <!-- Other BeamMP players -->
      <div v-for="o in otherMarkers" :key="'o' + o.pid" class="marker other" :class="{ followed: follow === o.pid }"
           :style="{ left: o.sx + 'px', top: o.sy + 'px' }">
        <div class="arrow" :style="{ transform: 'rotate(' + (o.h || 0) + 'deg)' }" :class="{ noheading: o.h == null }"></div>
        <span class="marker-label" :title="follow === o.pid ? 'Stop following' : 'Follow on the map'" @pointerdown.stop @mousedown.stop @click.stop="followPlayer(o)" @dblclick.stop>{{ o.name }}</span>
      </div>

      <!-- Player vehicle marker (BeamNG Signal Orange #FF6600) -->
      <div v-if="playerScreen" class="marker player" :style="{ left: playerScreen.x + 'px', top: playerScreen.y + 'px' }">
        <div class="player-pulse"></div>
        <div class="arrow" :style="{ transform: 'rotate(' + (state.player.heading || 0) + 'deg)' }" :class="{ noheading: state.player.heading == null }"></div>
      </div>
      </div>

      <!-- Fixed HUD overlays inside map-view (not transformed with map-stage) -->
      <div v-if="selecting" class="pad-hint" :class="{ 'below-gps': !!state.gps }">{{ selectHint }}</div>
      <div v-if="padMode" class="pad-cross" />
      <div v-if="padMode && !selecting" class="pad-hint" :class="{ 'below-gps': !!state.gps }">
        Right stick: move &middot; LT / RT: zoom &middot; A: {{ state.gps ? "clear GPS" : "set GPS here" }}
        &middot; X: teleport &middot; Y: {{ state.gps && state.gps.autodrive ? "stop autodrive" : "autodrive" }} &middot; B: back
      </div>
    </div>

    <!-- ================================================================ -->
    <!-- TOP-LEFT FLOATING STACK: Search & Command Pill + TBT Nav Card    -->
    <!-- ================================================================ -->
    <div class="top-left-stack" @mousedown.stop>
      <div class="search" @focusin="searchFocused = true; searchPicked = false" @focusout="searchFocusOut">
        <div class="search-field glass-pill">
          <svg class="search-glyph" viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="11" cy="11" r="7" /><path d="m20 20-3.8-3.8" />
          </svg>
          <input
            ref="searchEl"
            v-model="query"
            class="search-input"
            role="combobox"
            aria-autocomplete="list"
            aria-label="Search places, streets, coordinates or brands"
            aria-controls="earth-search-results"
            :aria-expanded="!!(searching || results.length || searchMsg)"
            :aria-activedescendant="resultIndex >= 0 ? 'earth-result-' + resultIndex : undefined"
            placeholder="Search cities, streets, lat/lon, or POIs…"
            @focus="typing(true)"
            @blur="typing(false)"
            @keydown.enter.stop.prevent="onSearch"
            @keydown.down.stop.prevent="moveResult(1)"
            @keydown.up.stop.prevent="moveResult(-1)"
            @keydown.esc.stop.prevent="clearSearch"
          />
          <button v-if="query" class="search-clear" aria-label="Clear search" title="Clear search" @click="clearSearch">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12" /></svg>
          </button>
          <button v-else class="search-action-icon" title="Route to nearest fuel / EV station" @click="nearestStation">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="poi.POI_ICONS.fuel" /></svg>
          </button>
        </div>

        <div v-if="searchPanelVisible" class="search-panel glass-card">
          <div v-if="searchToolsVisible" class="search-tools" aria-label="Quick categories">
            <button v-for="c in sm.QUICK" :key="c.kind" class="category-chip" :class="{ on: query === c.query }"
                    :title="'Find ' + c.label.toLowerCase()"
                    @click="searchCategory(c)">
              <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="c.path" /></svg>{{ c.label }}
            </button>
            <button class="category-chip" :aria-expanded="categoriesOpen" aria-controls="earth-categories"
                    @click="categoriesOpen = !categoriesOpen">{{ categoriesOpen ? 'Less' : 'More…' }}</button>
          </div>
          <div v-if="searchToolsVisible && categoriesOpen" id="earth-categories" class="category-picker" aria-label="More categories">
            <button v-for="c in sm.CATEGORIES.filter(c => !sm.QUICK.includes(c))" :key="c.kind" class="category-chip"
                    @click="searchCategory(c)"><svg viewBox="0 0 24 24" aria-hidden="true"><path :d="c.path" /></svg>{{ c.label }}</button>
          </div>
          <div v-if="searchToolsVisible && !query && !searching" class="search-hint">Cities, streets, lat/lon, saved places &amp; local POIs</div>
          <div v-if="searching || searchMsg" class="search-status" role="status" aria-live="polite">
            <span v-if="searching" class="search-spinner" aria-hidden="true"></span>
            <span>{{ searching ? (searchWide ? 'Searching wider…' : 'Searching places…') : searchMsg }}</span>
          </div>
          <div v-if="results.length" id="earth-search-results" ref="resultsEl" class="search-results" role="listbox" aria-label="Search results" :aria-busy="searching">
            <button v-for="(r, i) in displayResults" :id="'earth-result-' + i" :key="i" type="button"
                    class="search-result" role="option" :aria-selected="i === resultIndex" :class="{ active: i === resultIndex }" :data-result-index="i"
                    @click="pickResult(r)" @mouseenter="previewResult(i)" @mouseleave="leaveResult"
                    @focus="selectResult(i)" @blur="leaveResult"
                    @keydown.enter.stop.prevent="pickResult(r)" @keydown.down.stop.prevent="moveResult(1)" @keydown.up.stop.prevent="moveResult(-1)">
              <svg class="result-icon" viewBox="0 0 24 24" aria-hidden="true"><path :d="r.icon" /></svg>
              <span class="result-copy">
                <span class="result-heading">
                  <span class="result-name">{{ r.saved ? '★ ' : '' }}{{ r.name }}</span>
                  <span class="result-kind">{{ r.groupLabel }}</span>
                  <span v-if="state.gps" class="result-stop" role="button" title="Add as waypoint"
                        @click.stop="pickResult(r, true)">+ Stop</span>
                </span>
                <span class="result-meta num">{{ r.meta }}</span>
                <span v-if="r.description" class="result-description">{{ r.description }}</span>
              </span>
            </button>
          </div>
          <button v-if="moreFor && !searching" class="search-more" @click="liveSearch(true)">Search wider: categories &amp; addresses</button>
          <div v-if="searchToolsVisible && results.length" class="search-hint">↑ ↓ choose · Enter / A sets GPS, then X teleports</div>
          <div class="search-credit">© OpenStreetMap contributors · Wikipedia · Wikidata</div>
        </div>
      </div>

      <!-- Turn-by-Turn Navigation Banner (shown when GPS route is active) -->
      <div v-if="state.gps" class="tbt-card glass-card">
        <div class="tbt-banner" :class="{ 'is-exit': !!(navLive && navLive.isHighwayExit) }">
          <div class="tbt-arrow-box">
            <svg viewBox="0 0 24 24" aria-hidden="true" v-html="maneuverSvgPath(tbtManeuver)"></svg>
          </div>
          <div class="tbt-copy">
            <div class="tbt-dist-row">
              <span class="tbt-dist num">{{ tbtTurnDist }}</span>
              <span v-if="navLive && navLive.isHighwayExit" class="tbt-exit-pill">EXIT</span>
              <span v-else-if="navLive && navLive.exitNum" class="tbt-exit-pill">EXIT {{ navLive.exitNum }}</span>
            </div>
            <div class="tbt-street">{{ tbtStreetTitle }}</div>
          </div>
          <button class="tbt-end-btn" title="End Route" @click="clearGps">End</button>
        </div>

        <div class="tbt-meta-bar num">
          <span v-if="state.gps.planning && !routePts.length" class="tbt-status">Calculating route…</span>
          <template v-else>
            <span v-if="state.gps.eta != null" class="tbt-eta">{{ fmtDur(state.gps.eta) }}</span>
            <span v-if="state.gps.remaining != null" class="tbt-rem">{{ fmtDist(state.gps.remaining) }}</span>
            <span v-if="state.gps.eta != null" class="tbt-arr">ETA {{ fmtArrivalClock(state.gps.eta) }}</span>
          </template>
          <span v-if="state.gps.routeError && !routePts.length" class="tbt-warn" :title="state.gps.routeError">Direct line</span>
          <span v-else-if="state.gps.avoidHighways && state.gps.avoided === false && routePts.length" class="tbt-warn">Motorway only</span>
        </div>

        <div v-if="state.gps.routeDownload && state.gps.routeDownload.active" class="tbt-dl-row num">
          <span class="gps-download-bar"><span class="gps-download-fill" :style="{ width: (state.gps.routeDownload.total ? (100 * state.gps.routeDownload.done / state.gps.routeDownload.total) : 0) + '%' }"></span></span>
          <span>Corridor {{ state.gps.routeDownload.done }} / {{ state.gps.routeDownload.total }}</span>
        </div>

        <div class="tbt-actions">
          <button class="pill-btn" :class="{ active: state.gps.autodrive }" @click="setAutodrive(!state.gps.autodrive)"
                  title="Vehicle drives itself along the route">
            {{ state.gps.autodrive ? "Autodrive On" : "Autodrive" }}
          </button>
          <button class="pill-btn" :class="{ active: state.gps.avoidHighways }" @click="toggleAvoidHighways()">Avoid Hwy</button>
          <button class="pill-btn" @click="showOnMap(state.gps)">Show</button>
          <button v-if="routePts.length >= 2" class="pill-btn" @click="askRoute(routeHalf)">Pre-cache</button>
          <button class="pill-btn" :disabled="!!state.cannotGo" @click="teleportNow(state.gps.lat, state.gps.lon, state.gps.name)">Teleport</button>
        </div>

        <!-- Waypoints list -->
        <div v-if="stops.length" class="gps-stops">
          <div v-for="(s, i) in stops" :key="'gs' + i" class="gps-stop">
            <span class="stop-num">{{ i + 1 }}</span>
            <span class="stop-name" :title="fmtLatLon(s.lat, s.lon)">{{ s.name || fmtLatLon(s.lat, s.lon) }}</span>
            <span v-if="stopRows && stopRows[i].dist != null" class="gps-dist num">{{ fmtDist(stopRows[i].dist) }}</span>
            <button class="icon-mini" :disabled="i === 0" title="Earlier" @click="moveStopAt(i, -1)">▲</button>
            <button class="icon-mini" :disabled="i === stops.length - 1" title="Later" @click="moveStopAt(i, 1)">▼</button>
            <button class="icon-mini" title="Remove stop" @click="removeStopAt(i)">✕</button>
          </div>
          <div class="gps-stop">
            <span class="stop-num dest">●</span>
            <span class="stop-name">{{ state.gps.name || fmtLatLon(state.gps.lat, state.gps.lon) }}</span>
            <button class="pill-btn tiny" @click="clearStops">Clear stops</button>
          </div>
        </div>

        <!-- Compact elevation profile sparkline -->
        <div v-if="elevStats" class="elev-box" title="Elevation along route">
          <div class="elev-title num">
            <span>Elevation</span>
            <span class="elev-climb">↗ {{ fmtHeight(elevStats.up) }} &nbsp;↘ {{ fmtHeight(elevStats.down) }}</span>
          </div>
          <div class="elev-profile">
            <svg :width="ELEV_W" :height="ELEV_H" class="elev-svg">
              <polygon :points="elevStats.area" class="elev-area" />
              <polyline :points="elevStats.line" class="elev-line" />
              <line v-for="(x, i) in elevStats.ticks" :key="'et' + i" :x1="x" y1="0" :x2="x" :y2="ELEV_H" class="elev-stop" />
              <line :x1="elevStats.markerX" y1="0" :x2="elevStats.markerX" :y2="ELEV_H" class="elev-marker" />
            </svg>
            <div class="elev-minmax num"><span>{{ fmtHeight(elevStats.maxE) }}</span><span>{{ fmtHeight(elevStats.minE) }}</span></div>
          </div>
        </div>
      </div>
    </div>

    <!-- ================================================================ -->
    <!-- TOP-RIGHT FLOATING UTILITY BAR (Compact frosted pills)           -->
    <!-- ================================================================ -->
    <div class="top-right-bar" @mousedown.stop>
      <div v-if="weatherBadge || playerSpeedText" class="telemetry-pill glass-pill num">
        <span v-if="playerSpeedText" class="tel-speed">{{ playerSpeedText }}</span>
        <span v-if="playerSpeedText && weatherBadge" class="tel-sep">·</span>
        <span v-if="weatherBadge && weatherBadge.temp != null">{{ weatherBadge.temp }}</span>
        <span v-if="weatherBadge && weatherBadge.localTime" class="tel-time">{{ weatherBadge.localTime }}</span>
      </div>

      <button class="util-pill glass-pill" :class="{ on: panelOpen }" @click="togglePanel('places')" title="Saved & Recent Places">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="poi.POI_ICONS.place" /></svg>
        <span>Places</span>
      </button>

      <div class="layers-wrap">
        <button class="util-pill glass-pill" :class="{ on: jobsPanel || !!activeTransport }"
                @click="togglePanel('jobs')" title="Transport Jobs: Taxi, Bus, Logistics">
          <span>Jobs<template v-if="activeTransport"> {{ activeTransport.stopIndex }}/{{ activeTransport.stopCount }}</template></span>
        </button>
        <div v-if="jobsPanel" class="popover-panel jobs-panel glass-card" :style="{ maxHeight: `calc(${h}px - 90px - 6.5vh)` }"
             @mousedown.stop @wheel.stop @dblclick.stop>
          <EarthTransport compact external-poll @focus-stop="focusTransportStop" />
        </div>
      </div>

      <div class="layers-wrap">
        <button class="util-pill glass-pill" :class="{ on: radioPanel || radioPlaying }"
                @click="togglePanel('radio')" title="Location-aware Car Radio">
          <span>Radio<template v-if="radioPlaying"> ●</template></span>
        </button>
        <div v-if="radioPanel" class="popover-panel jobs-panel glass-card" :style="{ maxHeight: `calc(${h}px - 90px - 6.5vh)` }"
             @mousedown.stop @wheel.stop @dblclick.stop>
          <EarthRadio compact external-poll />
        </div>
      </div>

      <div v-if="state.others" class="layers-wrap">
        <button class="util-pill glass-pill" :class="{ on: playersPanel || typeof follow === 'string' }"
                @click="togglePanel('players')" :title="followedPlayer ? 'Following ' + followedPlayer.name : 'BeamMP Players'">
          <span v-if="followedPlayer" class="following">{{ followedPlayer.name }}</span>
          <template v-else>Players ({{ otherList.length }})</template>
        </button>
        <div v-if="playersPanel" class="popover-panel players-panel glass-card" :style="{ maxHeight: `calc(${h}px - 90px - 6.5vh)` }"
             @mousedown.stop @wheel.stop @dblclick.stop>
          <div class="players-head">
            <span class="panel-sub">BeamMP Players</span>
            <button class="pill-btn tiny" :disabled="!otherList.length" @click="showAllPlayers">Show all</button>
          </div>
          <div v-for="p in playerRows" :key="p.pid" class="panel-item">
            <div class="item-text" @click="followPlayer(p)" title="Follow on map">
              <div class="item-name">{{ p.name }}</div>
              <div class="item-sub num">{{ p.dist == null ? "" : fmtDist(p.dist) + " away" }}</div>
            </div>
            <div class="item-btns">
              <button class="pill-btn tiny" :class="{ active: follow === p.pid }" @click="followPlayer(p)">{{ follow === p.pid ? "Following" : "Follow" }}</button>
              <button class="pill-btn tiny" @click="gpsToPlayer(p)">Route</button>
            </div>
          </div>
          <div v-if="!otherList.length" class="panel-empty">No other players on the map yet.</div>
        </div>
      </div>

      <button class="util-pill glass-pill" :class="{ on: selecting }" @click="toggleSelect"
              title="Pre-cache area (or Shift + drag)">
        <span>Cache</span>
      </button>

      <button v-if="!embedded" class="util-pill glass-pill" @click="open3d" title="Open 3D Globe Map">
        <span>3D</span>
      </button>

      <button v-if="!embedded" class="util-pill glass-pill close-pill" @click="close" title="Close Map (Esc / M)">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12" /></svg>
      </button>
    </div>

    <!-- ================================================================ -->
    <!-- APPLE-MAPS-STYLE PLACE CARD (Bottom-Left)                        -->
    <!-- ================================================================ -->
    <div v-if="selectedPlace" class="place-card glass-card" @mousedown.stop @wheel.stop>
      <div class="place-card-head">
        <div class="place-badge" :style="{ background: selectedPlaceMeta.color }">{{ selectedPlace.badge || selectedPlaceMeta.label }}</div>
        <button class="icon-close" aria-label="Close place card" @click="selectedPlace = null">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12" /></svg>
        </button>
      </div>
      <div class="place-title">{{ selectedPlace.name || fmtLatLon(selectedPlace.lat, selectedPlace.lon) }}</div>
      <div class="place-meta num">
        <span>{{ fmtLatLon(selectedPlace.lat, selectedPlace.lon) }}</span>
        <span v-if="selectedPlaceDist != null">· {{ fmtDist(selectedPlaceDist) }}</span>
        <span v-if="selectedPlace.elev != null">· {{ fmtHeight(selectedPlace.elev) }}</span>
      </div>
      <div class="place-actions">
        <button class="cta-primary" @click="navigateSelectedPlace">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 11 21 3l-8 18-2.5-7.5L3 11Z" /></svg>
          Navigate Here
        </button>
        <button v-if="state.gps" class="cta-secondary" @click="addStopSelectedPlace">+ Waypoint</button>
        <button class="cta-secondary" :disabled="!!state.cannotGo" @click="teleportSelectedPlace">Teleport</button>
        <button class="cta-icon" :title="selectedPlace.savedId ? 'Saved' : 'Save Place'" @click="saveSelectedPlace">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z" /></svg>
        </button>
        <button class="cta-icon" title="Copy coordinates" @click="copySelectedPlace">
          <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2" /><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" /></svg>
        </button>
      </div>
    </div>

    <!-- ================================================================ -->
    <!-- BOTTOM-RIGHT COMPACT CONTROL DOCK + SETTINGS POPOVER             -->
    <!-- ================================================================ -->
    <div class="control-dock-wrap" @mousedown.stop @wheel.stop @dblclick.stop>
      <!-- Categorized Map & Navigation Settings Popover -->
      <div v-if="layersPanel" class="settings-popover glass-card">
        <div class="settings-header">
          <span>Map &amp; Navigation</span>
          <button class="icon-close" @click="layersPanel = false">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12" /></svg>
          </button>
        </div>

        <div class="settings-section">
          <div class="section-label">Appearance</div>
          <div class="seg-group" role="radiogroup" aria-label="Theme">
            <button v-for="t in THEME_OPTS" :key="t.id" class="seg-btn" :class="{ active: mapSettings.theme === t.id }"
                    @click="updateMapSetting('theme', t.id)">{{ t.label }}</button>
          </div>
          <div class="seg-group" role="radiogroup" aria-label="Map Style" style="margin-top:6px;">
            <button v-for="s in STYLE_OPTS" :key="s.id" class="seg-btn" :class="{ active: mapSettings.style === s.id }"
                    @click="updateMapSetting('style', s.id)">{{ s.label }}</button>
          </div>
        </div>

        <div class="settings-section">
          <div class="section-label">Map Details</div>
          <label class="toggle-row">
            <span>3D Buildings <em class="row-hint">(z ≥ 15.5)</em></span>
            <input type="checkbox" :checked="mapSettings.buildings3d" @change="updateMapSetting('buildings3d', $event.target.checked)" />
          </label>
          <label class="toggle-row">
            <span>POI Pins <em class="row-hint">(Fuel, EV, Shops, Transit)</em></span>
            <input type="checkbox" :checked="mapSettings.poiPins" @change="updateMapSetting('poiPins', $event.target.checked)" />
          </label>
          <label class="toggle-row">
            <span>Speed Cameras</span>
            <input type="checkbox" :checked="mapSettings.speedCameras" @change="updateMapSetting('speedCameras', $event.target.checked)" />
          </label>
          <label class="toggle-row">
            <span>Lat/Lon Telemetry Grid</span>
            <input type="checkbox" :checked="mapSettings.telemetryGrid" @change="updateMapSetting('telemetryGrid', $event.target.checked)" />
          </label>
          <label class="toggle-row">
            <span>Route Chevrons</span>
            <input type="checkbox" :checked="mapSettings.routeChevrons" @change="updateMapSetting('routeChevrons', $event.target.checked)" />
          </label>
        </div>

        <div class="settings-section">
          <div class="section-label">Navigation</div>
          <label class="toggle-row">
            <span>Auto-Zoom with Speed</span>
            <input type="checkbox" :checked="mapSettings.autoZoom" @change="updateMapSetting('autoZoom', $event.target.checked)" />
          </label>
          <label class="toggle-row">
            <span>Audio Chimes</span>
            <input type="checkbox" :checked="mapSettings.chimeEnabled" @change="updateMapSetting('chimeEnabled', $event.target.checked)" />
          </label>
          <div class="toggle-row">
            <span>Units</span>
            <div class="seg-group compact">
              <button class="seg-btn" :class="{ active: mapSettings.units === 'metric' }" @click="updateMapSetting('units', 'metric')">km/h</button>
              <button class="seg-btn" :class="{ active: mapSettings.units === 'imperial' }" @click="updateMapSetting('units', 'imperial')">mph</button>
            </div>
          </div>
        </div>

        <div class="settings-section">
          <div class="section-label">Cache Overlay</div>
          <div class="seg-group" role="radiogroup" aria-label="Cache Overlay">
            <button v-for="c in CACHE_LAYER_OPTS" :key="c.id" class="seg-btn" :class="{ active: cacheLayer === c.id }"
                    @click="setCacheLayer(c.id)">{{ c.label }}</button>
          </div>
        </div>

        <div class="settings-section">
          <button class="section-disclosure" @click="moreOverlaysOpen = !moreOverlaysOpen">
            <span>More Overlays</span>
            <span>{{ moreOverlaysOpen ? "▾" : "▸" }}</span>
          </button>
          <div v-if="moreOverlaysOpen" class="disclosure-body">
            <label class="toggle-row"><span>Borders &amp; Places</span><input type="checkbox" v-model="layersOn" /></label>
            <label class="toggle-row"><span>US Highways</span><input type="checkbox" v-model="highwaysOn" /></label>
            <label class="toggle-row"><span>Power Plants</span><input type="checkbox" v-model="plantsOn" /></label>
            <label v-if="airFeature" class="toggle-row"><span>Live Aircraft</span><input type="checkbox" v-model="airOn" /></label>
            <template v-if="debugAvail">
              <label class="toggle-row"><span>Cliff Debug</span><input type="checkbox" v-model="debugOn" /></label>
              <BngSelect v-if="debugOn" class="cache-select" :value="debugMode" :options="debugOptions"
                         :config="cacheSelectConfig" @valueChanged="v => (debugMode = v)" />
            </template>
          </div>
        </div>
      </div>

      <!-- Compact Control Dock -->
      <div class="control-dock glass-card">
        <button class="dock-btn" @click="zoomBy(1)" title="Zoom in">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
        </button>
        <div class="dock-div"></div>
        <button class="dock-btn" @click="zoomBy(-1)" title="Zoom out">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14" /></svg>
        </button>
        <div class="dock-div"></div>
        <button class="dock-btn compass-btn" @click="resetNorth" :title="'North-up compass (' + Math.round(compassBearing) + '°)'">
          <svg viewBox="0 0 24 24" aria-hidden="true" :style="{ transform: 'rotate(' + (-compassBearing) + 'deg)' }">
            <polygon points="12,3 15,12 12,10.5 9,12" class="compass-n" />
            <polygon points="12,21 15,12 12,13.5 9,12" class="compass-s" />
          </svg>
        </button>
        <div class="dock-div"></div>
        <button class="dock-btn" :class="{ active: follow === true }" @click="centreOnMe"
                :title="follow === true ? 'Following vehicle' : 'Follow vehicle'">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2v3m0 14v3M2 12h3m14 0h3M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8Z" /></svg>
        </button>
        <div class="dock-div"></div>
        <button class="dock-btn" :class="{ active: layersPanel }" @click="togglePanel('layers')" title="Layers &amp; Map Settings">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m12 3 9 4.5-9 4.5-9-4.5L12 3Zm0 9 9 4.5-9 4.5-9-4.5" /></svg>
        </button>
      </div>
    </div>

    <!-- Saved & Recent Places Slide-Over Drawer (Right) -->
    <div v-if="panelOpen" class="places-drawer glass-card" @mousedown.stop @wheel.stop @dblclick.stop>
      <div class="settings-header">
        <span>Saved &amp; Recent Places</span>
        <button class="icon-close" @click="panelOpen = false">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12" /></svg>
        </button>
      </div>
      <div class="panel-body">
        <div v-if="state.cannotGo" class="panel-msg warn">Go is off: {{ state.cannotGo }}</div>
        <div v-if="placesMsg" class="panel-msg" :class="{ warn: placesMsgError }">{{ placesMsg }}</div>

        <div class="panel-sub">Save current position</div>
        <div class="panel-row">
          <input v-model="newName" class="panel-input" @focus="typing(true)" @blur="typing(false)" placeholder="Place name (optional)" maxlength="60"
                 @keydown.enter.stop.prevent="saveHere" @keydown.esc.stop.prevent="newName = ''" />
          <button class="pill-btn primary" :disabled="!state.player" @click="saveHere">Save</button>
        </div>

        <div class="panel-sub">Go to coordinates</div>
        <div class="panel-row">
          <input v-model="coordText" class="panel-input num" @focus="typing(true)" @blur="typing(false)" placeholder="51.5136, 7.4653 or link" maxlength="400"
                 @keydown.enter.stop.prevent="goText" @keydown.esc.stop.prevent="coordText = ''" />
          <button class="pill-btn primary" :disabled="!!state.cannotGo || !coordText.trim()" @click="goText">Go</button>
          <button class="pill-btn" :disabled="!coordText.trim()" @click="saveText">Save</button>
        </div>

        <div class="panel-sub">Saved places</div>
        <div v-for="p in placeList" :key="'s' + p.id" class="panel-item">
          <div v-if="renamingId === p.id" class="panel-row">
            <input v-model="renameText" class="panel-input" @focus="typing(true)" @blur="typing(false)" maxlength="60"
                   @keydown.enter.stop.prevent="commitRename(p)" @keydown.esc.stop.prevent="renamingId = null" />
            <button class="pill-btn primary tiny" @click="commitRename(p)">OK</button>
            <button class="pill-btn tiny" @click="renamingId = null">Cancel</button>
          </div>
          <template v-else>
            <div class="item-text" @click="focusSavedPlace(p)" title="Show on map" @mouseenter="hoverPreload(p)" @mouseleave="hoverEnd">
              <div class="item-name">{{ p.name }}</div>
              <div class="item-sub num">{{ p.text }}</div>
            </div>
            <div class="item-btns">
              <button class="pill-btn primary tiny" :disabled="!!state.cannotGo" @click="goPlace(p)">Go</button>
              <button class="pill-btn tiny" @click="startRename(p)">Edit</button>
              <button class="pill-btn tiny" :class="{ danger: confirmDeleteId === p.id }" @click="deletePlace(p)">
                {{ confirmDeleteId === p.id ? "Confirm" : "Del" }}
              </button>
            </div>
          </template>
        </div>
        <div v-if="!placeList.length" class="panel-empty">No saved places yet.</div>

        <div class="panel-sub">Pre-cached areas</div>
        <div v-for="a in areaList" :key="'a' + a.id" class="panel-item area-item">
          <div class="item-text" @click="showArea(a)" title="Show on map">
            <div class="item-name">{{ a.name }}<span v-if="a.route" class="layer-hint"> (route)</span><span v-if="a.mode === 'world'" class="layer-hint"> (world)</span></div>
            <div class="item-sub num">{{ areaStateText(a) }}</div>
            <div class="area-bar"><span class="area-bar-fill" :class="a.state" :style="{ width: areaPct(a) + '%' }"></span></div>
          </div>
          <div class="item-btns">
            <button v-if="a.state !== 'done' && areas.fast !== a.id" class="pill-btn tiny" @click="areaCmd(a, 'fast')">Fast</button>
            <button v-if="a.state !== 'done'" class="pill-btn tiny" @click="areaCmd(a, a.state === 'paused' ? 'resume' : 'pause')">
              {{ a.state === "paused" ? "Resume" : "Pause" }}</button>
            <button class="pill-btn tiny" :class="{ danger: confirmAreaId === a.id }" @click="deleteArea(a)">
              {{ confirmAreaId === a.id ? "Confirm" : "Del" }}</button>
          </div>
        </div>
        <div v-if="!areaList.length" class="panel-empty">Nothing pre-cached yet.</div>
        <div v-if="areaMsg" class="panel-msg" :class="{ warn: areaMsgError }">{{ areaMsg }}</div>

        <div class="panel-sub">Recent places</div>
        <div v-for="r in recentList" :key="'r' + r.index + '_' + r.lat" class="panel-item">
          <div class="item-text" @click="focusSavedPlace(r)" title="Show on map" @mouseenter="hoverPreload(r)" @mouseleave="hoverEnd">
            <div class="item-name">{{ r.name || r.text }}</div>
            <div class="item-sub num">{{ recentDetail(r) }}</div>
          </div>
          <div class="item-btns">
            <button class="pill-btn primary tiny" :disabled="!!state.cannotGo" @click="goRecent(r)">Go</button>
            <button class="pill-btn tiny" @click="saveRecent(r)">Save</button>
          </div>
        </div>
        <div v-if="!recentList.length" class="panel-empty">No recent places yet.</div>
      </div>
    </div>

    <!-- Fast pre-cache banner -->
    <div v-if="fastArea" class="fast-banner glass-card" @mousedown.stop @wheel.stop>
      <span>Fast pre-cache: <b>{{ fastArea.name }}</b> &middot; {{ areaStateText(fastArea) }}</span>
      <div class="area-bar"><span class="area-bar-fill running" :style="{ width: areaPct(fastArea) + '%' }"></span></div>
      <button class="pill-btn tiny" @click="areaCmd(fastArea, 'slow')">Stop fast</button>
    </div>

    <!-- Cache / Debug legends -->
    <div v-if="cacheOn" class="cache-legend glass-card" @mousedown.stop @wheel.stop>
      <div class="cache-legend-title">Cache: {{ mm.CACHE_MODE_NAMES[cacheMode] }}</div>
      <div v-for="c in cacheLegendRows" :key="c.id" class="cache-legend-row">
        <span class="cache-swatch" :style="{ background: c.css }"></span>{{ c.name }}<span v-if="c.note" class="layer-hint">&nbsp;{{ c.note }}</span>
      </div>
      <div v-if="cacheMsg" class="cache-legend-hint">{{ cacheMsg }}</div>
    </div>

    <div v-if="debugOn" class="debug-legend glass-card" :class="{ 'beside-panel': panelOpen }" @mousedown.stop @wheel.stop aria-live="polite">
      <div class="cache-legend-title">Debug: {{ debugTitle }}</div>
      <div v-for="item in debugData?.legend || []" :key="item.id" class="cache-legend-row">
        <span class="cache-swatch" :style="{ background: item.color }"></span>{{ item.label }}
      </div>
      <div v-if="debugMessage" class="debug-note">{{ debugMessage }}</div>
    </div>

    <!-- Status notices & toast -->
    <div v-if="notice" class="map-notice glass-card">{{ notice }}</div>
    <div v-if="toast" class="map-toast glass-pill">{{ toast }}</div>

    <!-- Right-click context menu -->
    <div v-if="ctx" class="ctx-menu glass-card" :style="{ left: ctx.x + 'px', top: ctx.y + 'px' }" @mousedown.stop @contextmenu.prevent>
      <div class="ctx-where num">{{ fmtLatLon(ctx.lat, ctx.lon) }}</div>
      <div class="ctx-item primary-item" @click="ctxGps">Navigate Here</div>
      <div v-if="state.gps" class="ctx-item" @click="ctxStop">Add Waypoint</div>
      <div class="ctx-item" :class="{ disabled: !!state.cannotGo }" @click="ctxTeleport">Teleport Here</div>
      <div class="ctx-item" @click="ctxNearest">Nearest Station</div>
      <div class="ctx-item" @click="ctxSave">Save Place</div>
      <div class="ctx-item" @click="ctxCopy">Copy Coordinates</div>
      <div v-if="state.gps" class="ctx-item danger-item" @click="clearGps">End Route</div>
    </div>

    <!-- Teleport confirmation -->
    <div v-if="target && (!target.quick || teleportMsg)" class="confirm glass-card" @mousedown.stop>
      <div class="confirm-title">Teleport here?</div>
      <div class="confirm-where num">{{ target.name ? target.name + " · " : "" }}{{ fmtLatLon(target.lat, target.lon) }}</div>
      <div v-if="state.cannotGo" class="confirm-warn">{{ state.cannotGo }}</div>
      <div v-if="teleportMsg" class="confirm-warn">{{ teleportMsg }}</div>
      <div class="confirm-btns">
        <button class="cta-primary" :disabled="!!state.cannotGo || busy" @click="teleport">Teleport</button>
        <button class="cta-secondary" @click="setGps(target.lat, target.lon, target.name); target = null">Navigate</button>
        <button class="cta-secondary" @click="target = null; teleportMsg = ''">Cancel</button>
      </div>
    </div>

    <!-- Pre-cache area confirm -->
    <div v-if="areaAsk" class="confirm area-confirm glass-card" @mousedown.stop @wheel.stop>
      <div class="confirm-title">{{ areaAsk.route ? "Pre-cache along this route?" : "Pre-cache this area?" }}</div>
      <div v-if="areaAsk.route" class="panel-row route-width">
        <span class="layer-hint">Width each side:</span>
        <button v-for="o in ROUTE_WIDTHS" :key="o.m" class="pill-btn tiny" :class="{ active: areaAsk.half === o.m }"
                :disabled="areaAsk.busy" @click="askRoute(o.m)">{{ metricUnits ? o.km : o.mi }}</button>
      </div>
      <div v-if="!areaAsk.plan" class="confirm-where">Estimating download…</div>
      <template v-else-if="areaAsk.plan.ok">
        <div class="confirm-where num"><template v-if="areaAsk.plan.km != null">{{ fmtDist(areaAsk.plan.km * 1000) }} ·
          </template>{{ fmtArea(areaAsk.plan.km2) }} · {{ fmtBytes(areaAsk.plan.downloadBytes) }} · {{ fmtEta(areaAsk.plan) }}</div>
        <div v-for="hst in areaHosts" :key="hst[0]" class="area-host num">{{ hst[0] }}: {{ hst[1].toLocaleString() }} req</div>
        <div v-if="areaAsk.plan.excluded && areaAsk.plan.excluded.length" class="confirm-warn">Not included: {{ areaAsk.plan.excluded.join(", ") }}</div>
        <div class="panel-row area-name-row">
          <input v-model="areaName" class="panel-input" @focus="typing(true)" @blur="typing(false)" placeholder="Name (optional)"
                 maxlength="60" @keydown.enter.stop.prevent="confirmArea" @keydown.esc.stop.prevent="cancelSelect" @mousedown.stop />
        </div>
      </template>
      <label class="toggle-row area-world">
        <span>Build world ahead</span>
        <input type="checkbox" :checked="areaWorld" :disabled="areaAsk.busy" @change="setAreaWorld($event.target.checked)" />
      </label>
      <label class="toggle-row area-world">
        <span>Fast mode (pause game)</span>
        <input type="checkbox" v-model="areaFast" :disabled="areaAsk.busy" />
      </label>
      <div v-if="areaAsk.error" class="confirm-warn">{{ areaAsk.error }}</div>
      <div class="confirm-btns">
        <button class="cta-primary" :disabled="!areaAsk.plan || !areaAsk.plan.ok || areaAsk.busy" @click="confirmArea">Pre-cache</button>
        <button class="cta-secondary" @click="cancelSelect">Cancel</button>
      </div>
    </div>

    <!-- Subtle bottom-left cursor telemetry & attribution -->
    <div v-if="cursorText || attributionText" class="map-bottom" :class="{ 'beside-panel': panelOpen, 'above-card': !!selectedPlace }">
      <span v-if="cursorText" class="cursor-pos num">{{ cursorText }}</span>
      <span v-if="attributionText" class="attribution" :class="{ full: creditsFull }" :title="attributionText"
            @click.stop="creditsFull = !creditsFull" @mousedown.stop>{{ attributionText }}</span>
    </div>
  </div>
</template>

<script setup>
import { ref, shallowRef, computed, watch, onMounted, onUnmounted, nextTick } from "vue"
import { useEvents } from "@/services/events"
import { vBngOnUiNav } from "@/common/directives"
import { paintDebugFeatures } from "./debugoverlay.js"
import * as mm from "./mapmath.js"
import * as ms from "./mapstations.js"
import * as mp from "./mapplants.js"
import * as ma from "./mapaircraft.js"
import * as sm from "./mapsearch.js"
import * as st from "./mapstops.js"
import * as mt from "./maptheme.js"
import * as mv from "./mapvector.js"
import * as mb from "./mapbuildings.js"
import * as poi from "./mappois.js"
import layerData from "./maplayers.js"
import { BngSelect } from "@/common/components/base"
import EarthTransport from "./EarthTransport.vue"
import { applyTransportState } from "./earthTransportStore.js"
import EarthRadio from "./EarthRadio.vue"
import { applyRadioState } from "./earthRadioStore.js"

const props = defineProps({ embedded: { type: Boolean, default: false } })
const embedded = props.embedded

const rootEl = ref(null), viewEl = ref(null), stageEl = ref(null), searchEl = ref(null), vectorEl = ref(null), buildingsEl = ref(null)
const w = ref(1280), h = ref(720)
const dpr = computed(() => Math.min(mv.SETTLE_MAX_DPR, typeof window !== "undefined" ? (window.devicePixelRatio || 1) : 1))
const vecPad = computed(() => mv.overscanPad(w.value, h.value))
const vecW = computed(() => w.value + vecPad.value * 2)
const vecH = computed(() => h.value + vecPad.value * 2)
const view = ref({ lat: 20, lon: 0, z: 3 })
const follow = ref(true)
const state = ref({ places: [], recent: [], loading: true })
const target = ref(null)
const teleportMsg = ref("")
const busy = ref(false)
const query = ref("")
const results = ref([])
const searchMsg = ref("")
const cursor = ref(null)
const tileErrors = ref(0), tileLoads = ref(0)
const seenPlayer = ref(false)
const selectedPlace = ref(null)
const moreOverlaysOpen = ref(false)
let pollTimer = null, resizeObs = null
let drag = null

const THEME_OPTS = [{ id: "light", label: "Light" }, { id: "dark", label: "Dark" }, { id: "auto", label: "Auto" }]
const STYLE_OPTS = [{ id: "standard", label: "Standard" }, { id: "hybrid", label: "Hybrid" }, { id: "terrain", label: "Terrain" }]
const CACHE_LAYER_OPTS = [{ id: "off", label: "Off" }, { id: "world", label: "World Built" }, { id: "elevation", label: "Elevation" }]

function engineLua(script, cb) {
  if (!window.bngApi || !window.bngApi.engineLua) return
  window.bngApi.engineLua(script, cb)
}

function stored(key, def) { try { const v = localStorage.getItem(key); return v === null ? def : v } catch (e) { return def } }
function store(key, v) { try { localStorage.setItem(key, v) } catch (e) { /* storage blocked */ } }

// ---- Persisted Map & Navigation Settings (synced with localStorage + turnByTurn.lua) --------
const mapSettings = ref(mt.loadMapSettings(typeof localStorage !== "undefined" ? localStorage : null))
let syncedRemotePrefs = false

function updateMapSetting(key, val) {
  const next = mt.saveMapSettings(typeof localStorage !== "undefined" ? localStorage : null, { ...mapSettings.value, [key]: val })
  mapSettings.value = next
  const luaKeyMap = { theme: "mapTheme", style: "mapStyle" }
  if (key === "chimeEnabled") {
    engineLua(`if beamngEarth_settings and beamngEarth_settings.uiNavSetChime then beamngEarth_settings.uiNavSetChime(${val ? "true" : "false"}) end`)
  } else if (key === "units") {
    engineLua(`if beamngEarth_settings and beamngEarth_settings.uiNavSetUnits then beamngEarth_settings.uiNavSetUnits(${JSON.stringify(String(val))}) end`)
  } else {
    const lk = luaKeyMap[key] || key
    const lit = typeof val === "boolean" ? (val ? "true" : "false") : JSON.stringify(String(val))
    engineLua(`if beamngEarth_settings and beamngEarth_settings.uiNavSetMapPref then beamngEarth_settings.uiNavSetMapPref(${JSON.stringify(lk)}, ${lit}) end`)
  }
}

const navLive = computed(() => state.value.nav || null)
const resolvedTheme = computed(() => mt.resolveTheme(mapSettings.value.theme, state.value.weather, !!(navLive.value && navLive.value.isNight)))
const styleCfg = computed(() => mt.mapStyleConfig(mapSettings.value.style, resolvedTheme.value))
const activeLayers = computed(() => (styleCfg.value.useLabels ? [styleCfg.value.tileBase, "labels"] : [styleCfg.value.tileBase]))
const compassBearing = computed(() => (state.value.player && Number.isFinite(Number(state.value.player.heading))) ? Number(state.value.player.heading) : 0)

function fmtDist(m) { return mt.formatDistance(m, mapSettings.value.units) }
function fmtMiles(m) { return fmtDist(m) }
function fmtHeight(m) {
  return mapSettings.value.units !== "imperial" ? `${Math.round(m)} m` : `${Math.round(m * 3.28084)} ft`
}
const playerSpeedText = computed(() => {
  const p = state.value.player
  if (!p || p.speed == null) return ""
  const kph = Number(p.speed) * 3.6
  return Number.isFinite(kph) ? mt.formatSpeed(kph, mapSettings.value.units) : ""
})

// ---- state from Lua (every second) -------------------------------------------------------
let gpsWrites = 0
function poll() {
  const writes = gpsWrites
  engineLua("beamngEarth_settings and beamngEarth_settings.uiMapState and beamngEarth_settings.uiMapState() or nil", s => {
    if (!s) { state.value = { places: [], recent: [], missing: true }; return }
    state.value = st.adoptPoll({ ...s, places: toArray(s.places), recent: toArray(s.recent) }, state.value, writes, gpsWrites)
    applyTransportState(s.transport)
    applyRadioState(s.radio)
    if (s.nav && !syncedRemotePrefs) {
      syncedRemotePrefs = true
      const merged = mt.saveMapSettings(typeof localStorage !== "undefined" ? localStorage : null, mt.mergeNavPrefs(mapSettings.value, s.nav))
      mapSettings.value = merged
      cacheLayer.value = mt.sanitizeCacheOverlay(merged.cacheOverlay)
    }
    if (!s.others && playersPanel.value) closePlayers()
    if (followingPlayer()) {
      const o = followedPlayer.value
      if (o) glideTo(o.lat, o.lon)
      else { follow.value = false; showToast("That player is no longer on the map") }
    } else if (s.player && follow.value) {
      let targetZ = seenPlayer.value ? view.value.z : 15.6
      if (mapSettings.value.autoZoom && s.player.speed != null) {
        const kph = Number(s.player.speed) * 3.6
        const az = mt.speedAdaptiveZoom(kph)
        targetZ = seenPlayer.value ? (view.value.z + (az - view.value.z) * 0.28) : az
      }
      centreOn(s.player.lat, s.player.lon, targetZ)
      seenPlayer.value = true
    }
  })
}

function centreOn(lat, lon, z) {
  const v = view.value
  if (Math.abs(v.z - z) < 0.02) {
    const a = mm.project(v.lat, v.lon, v.z), b = mm.project(lat, lon, v.z)
    if (Math.abs(a.x - b.x) < 0.5 && Math.abs(a.y - b.y) < 0.5) return
  }
  view.value = { lat, lon, z }
}

// ---- Smooth Fly-To & Zero-Redraw GPU Pan / Zoom -----------------------------------------
let flyAnim = null, flyFrame = 0
let inertia = null, inertiaFrame = 0
let targetZoom = null, zoomAnchor = null, zoomAnimFrame = 0
let liveView = null, settleTimer = null, gestureMotion = false, lastCommitMs = 0
let panDx = 0, panDy = 0, panFrame = 0
const nextFrame = window.requestAnimationFrame ? f => window.requestAnimationFrame(f) : f => setTimeout(f, 16)

function currentView() {
  return liveView || view.value
}

function applyStageTransform() {
  const el = stageEl.value
  if (!el) return
  if (!liveView) {
    el.style.transform = ""
    return
  }
  const v = view.value
  const lv = liveView
  const tr = mv.gestureTransform(v, lv, (lat, lon) => mm.toScreen(lat, lon, lv.lat, lv.lon, lv.z, w.value, h.value), w.value, h.value)
  el.style.transform = tr === "none" ? "" : tr
}

// Only ever called once a gesture has fully settled (pointerup / 150 ms zoom settle / fly end).
// Never paints canvases or confirms Vue reactivity while a pan/zoom gesture is still active.
function commitLiveView() {
  clearTimeout(settleTimer)
  settleTimer = null
  const lv = liveView
  if (!lv) {
    if (gestureMotion) {
      gestureMotion = false
      queueBuildingsDraw()
    }
    applyStageTransform()
    return
  }
  liveView = null
  gestureMotion = false
  lastCommitMs = performance.now()
  view.value = { lat: lv.lat, lon: lv.lon, z: lv.z }
  nextTick(() => {
    if (buildingsFrame !== null && window.cancelAnimationFrame) {
      window.cancelAnimationFrame(buildingsFrame)
      buildingsFrame = null
    }
    drawVectorAndBuildings()
    applyStageTransform()
  })
}

function scheduleSettleCommit(delayMs = mv.DEBOUNCE_REDRAW_MS) {
  clearTimeout(settleTimer)
  settleTimer = setTimeout(() => { commitLiveView() }, delayMs)
}

function stopZoom() {
  targetZoom = null
  zoomAnchor = null
  if (zoomAnimFrame && window.cancelAnimationFrame) window.cancelAnimationFrame(zoomAnimFrame)
  zoomAnimFrame = 0
}

function stopMotion() {
  flyAnim = null
  inertia = null
  stopZoom()
  clearTimeout(settleTimer)
  settleTimer = null
  if (panFrame && window.cancelAnimationFrame) window.cancelAnimationFrame(panFrame)
  if (flyFrame && window.cancelAnimationFrame) window.cancelAnimationFrame(flyFrame)
  if (inertiaFrame && window.cancelAnimationFrame) window.cancelAnimationFrame(inertiaFrame)
  panFrame = 0
  flyFrame = 0
  inertiaFrame = 0
  panDx = 0
  panDy = 0
  if (liveView) commitLiveView()
  else if (gestureMotion) {
    gestureMotion = false
    queueBuildingsDraw()
  }
  flushPendingDraw()
}

function flyTo(lat, lon, z, durationMs = 420) {
  stopMotion()
  const v = currentView()
  flyAnim = {
    lat0: v.lat, lon0: v.lon, z0: v.z,
    lat1: lat, dLon: mm.wrapLon(lon - v.lon), z1: Math.max(mm.MIN_Z, Math.min(mm.MAX_Z, z)),
    t0: performance.now(), durationMs,
  }
  flyFrame = nextFrame(stepFly) || 1
}

function stepFly(now) {
  flyFrame = 0
  if (!flyAnim) return
  const res = mt.flyToStep(flyAnim, typeof now === "number" ? now : performance.now())
  if (!res) { flyAnim = null; return }
  view.value = { lat: res.lat, lon: res.lon, z: res.z }
  if (!res.done) flyFrame = nextFrame(stepFly) || 1
  else flyAnim = null
}

function startInertia(vx, vy) {
  if (Math.hypot(vx, vy) < 0.35) return
  gestureMotion = true
  inertia = { vx, vy, last: performance.now() }
  if (!inertiaFrame) inertiaFrame = nextFrame(stepInertia) || 1
}

function stepInertia(now) {
  inertiaFrame = 0
  if (!inertia) return
  const t = typeof now === "number" ? now : performance.now()
  const dt = Math.min(48, Math.max(4, t - inertia.last))
  inertia.last = t
  const decay = Math.pow(0.91, dt / 16)
  inertia.vx *= decay
  inertia.vy *= decay
  if (Math.hypot(inertia.vx, inertia.vy) < 0.08) {
    inertia = null
    scheduleSettleCommit(mv.DEBOUNCE_REDRAW_MS)
    return
  }
  const lv = liveView || { ...view.value }
  const c = mm.pan(lv.lat, lv.lon, lv.z, inertia.vx * dt, inertia.vy * dt)
  liveView = { lat: c.lat, lon: c.lon, z: lv.z }
  applyStageTransform()
  inertiaFrame = nextFrame(stepInertia) || 1
}

// ---- Tiles -------------------------------------------------------------------------------
const TILE_DIR = "/temp/beamngEarth/maptiles2/"
const layersPanel = ref(false)
const jobsPanel = ref(false)
const radioPanel = ref(false)

function togglePanel(which) {
  if (which === "places") {
    panelOpen.value = !panelOpen.value
    if (panelOpen.value) { layersPanel.value = false; jobsPanel.value = false; radioPanel.value = false; playersPanel.value = false }
  } else if (which === "layers") {
    layersPanel.value = !layersPanel.value
    if (layersPanel.value) { jobsPanel.value = false; radioPanel.value = false; playersPanel.value = false }
  } else if (which === "jobs") {
    jobsPanel.value = !jobsPanel.value
    if (jobsPanel.value) { layersPanel.value = false; radioPanel.value = false; playersPanel.value = false }
  } else if (which === "radio") {
    radioPanel.value = !radioPanel.value
    if (radioPanel.value) { layersPanel.value = false; jobsPanel.value = false; playersPanel.value = false }
  } else if (which === "players") {
    playersPanel.value = !playersPanel.value
    if (playersPanel.value) { layersPanel.value = false; jobsPanel.value = false; radioPanel.value = false }
  }
}

const readyTiles = ref({})
const NONE = new Set()
const readySet = layer => readyTiles.value[layer] || NONE
const tileBase = computed(() => (state.value.mapPort ? TILE_DIR : null))
const wanted = computed(() => {
  if (!tileBase.value) return []
  const v = view.value
  return mm.visibleTiles(v.lat, v.lon, v.z, w.value, h.value)
})

function missingTiles() {
  const out = []
  const layers = activeLayers.value
  for (const t of mm.centreFirst(wanted.value, w.value, h.value)) {
    for (const L of layers) if (!readySet(L).has(`${t.z}/${t.x}/${t.y}`)) out.push([t.z, t.x, t.y, L])
  }
  return out
}

const ASK_MAX = 128
let askTimer = null, askAt = 0
function scheduleAsk(ms_) {
  const at = Date.now() + ms_
  if (askTimer && askAt <= at) return
  clearTimeout(askTimer)
  askAt = at
  askTimer = setTimeout(askTiles, ms_)
}
function askTiles() {
  askTimer = null
  const missing = tileBase.value ? missingTiles() : []
  scheduleAsk(missing.length ? 250 : 1000)
  if (!tileBase.value) return
  const list = JSON.stringify(missing.slice(0, ASK_MAX))
  engineLua(`beamngEarth_settings and beamngEarth_settings.mapTiles and beamngEarth_settings.mapTiles(jsonDecode('${list}')) or {}`, r => {
    if (!Array.isArray(r) || !r.length) return
    let next = null
    for (const k of r) {
      const i = k.indexOf("/")
      const L = k.slice(0, i), zxy = k.slice(i + 1)
      if (((next && next[L]) || readySet(L)).has(zxy)) continue
      if (!next) next = { ...readyTiles.value }
      if (!next[L] || next[L] === readyTiles.value[L]) next[L] = new Set(next[L] || [])
      next[L].add(zxy)
    }
    if (next) readyTiles.value = next
  })
}
watch([wanted, activeLayers], () => scheduleAsk(120))
scheduleAsk(0)
onUnmounted(() => { clearTimeout(askTimer); askTimer = null; clearTimeout(searchTimer); typing(false); stopMotion() })

const tileLayers = computed(() => {
  const hideLowResRaster = vectorVisible.value && hasVectorData.value
  const layers = hideLowResRaster
    ? activeLayers.value.filter(L => styleCfg.value.tileBase === "sat" && L === "sat")
    : activeLayers.value
  return layers.map(L => {
    const ready = readySet(L)
    const stand = L === "sat" ? readySet("satp") : NONE
    const src = t => {
      const k = `${t.z}/${t.x}/${t.y}`
      return mm.tilePath(TILE_DIR, ready.has(k) || !stand.has(k) ? L : "satp", t.z, t.x, t.y)
    }
    return {
      id: L, overlay: L === "labels",
      tiles: wanted.value.filter(t => ready.has(`${t.z}/${t.x}/${t.y}`) || stand.has(`${t.z}/${t.x}/${t.y}`))
        .map(t => ({ ...t, src: src(t) })),
      fallback: mm.fallbackTiles(wanted.value, ready).map(t => ({ ...t, src: mm.tilePath(TILE_DIR, L, t.z, t.x, t.y) })),
    }
  })
})

function onTileLoad() { tileLoads.value++ }
function onTileError(ev) {
  tileErrors.value++
  if (ev && ev.target) ev.target.style.visibility = "hidden"
}

const notice = computed(() => {
  const s = state.value
  if (s.loading) return ""
  if (s.missing) return "BeamNG.Earth is not loaded"
  if (!s.connected) return "Companion server not connected: map tiles unavailable"
  if (!s.mapPort) return "Map tiles unavailable (--map-tiles off)"
  if (tileErrors.value > 8 && tileLoads.value === 0) return "Map tiles unavailable (offline?)"
  return ""
})

const weatherBadge = computed(() => {
  const w_ = state.value.weather
  if (!w_ || (!w_.localTime && w_.code == null)) return null
  const temp = w_.tempC == null ? null : (mapSettings.value.units !== "imperial" ? `${Math.round(w_.tempC)}°C` : `${Math.round(w_.tempC * 9 / 5 + 32)}°F`)
  return { localTime: w_.localTime || "", temp }
})

const creditsFull = ref(false)
const attributionText = computed(() => {
  if (!state.value.mapPort) return ""
  const sat = styleCfg.value.tileBase === "sat"
  const parts = [mm.layerCredits(styleCfg.value.tileBase, styleCfg.value.useLabels)]
  const cba = state.value.creditsByArea
  if (cba) {
    const v = view.value
    const list = sat ? toArray(cba.imagery).map(c => (Array.isArray(c) ? c : toArray(c))) : []
    parts.push(mm.creditsFor(list, cba.other || "", mm.viewBox(v.lat, v.lon, v.z, w.value, h.value, 0)))
  } else if (sat) {
    const a = state.value.attribution || ""
    parts.push(a.startsWith("Imagery") ? "Map " + a.charAt(0).toLowerCase() + a.slice(1) : a)
  }
  return parts.filter(Boolean).join("; ")
})

// ---- Crisp Vector Map, 2D/3D Building Footprints, Local POIs, Speed Cameras, German A/B Shields (server mapdetails.py) ----
const mapDetailsBuildings = shallowRef([])
const mapDetailsRoads = shallowRef([])
const mapDetailsWater = shallowRef([])
const mapDetailsLanduse = shallowRef([])
const mapDetailsPois = shallowRef([])
const mapDetailsCameras = shallowRef([])
const mapDetailsShields = shallowRef([])
let detailsTimer = null, detailsPoll = null, detailsSeq = 0, buildingsFrame = null

const vectorVisible = computed(() => view.value.z >= mv.VECTOR_MIN_Z)
const hasVectorData = computed(() => mapDetailsRoads.value.length > 0 || mapDetailsWater.value.length > 0 || mapDetailsLanduse.value.length > 0)
const buildings3dVisible = computed(() => mapSettings.value.buildings3d && view.value.z >= mv.VECTOR_MIN_Z)

function scheduleMapDetails(delay = 220) {
  clearTimeout(detailsTimer)
  detailsTimer = setTimeout(askMapDetails, delay)
}

function askMapDetails() {
  detailsTimer = null
  const v = view.value
  const wantVec = v.z >= mv.VECTOR_MIN_Z
  const wantBld = mapSettings.value.buildings3d && v.z >= mv.VECTOR_MIN_Z
  const wantPoi = mapSettings.value.poiPins && v.z >= 12.5
  const wantCam = mapSettings.value.speedCameras && v.z >= 12.0
  const wantSh = v.z >= 9.0
  if (!wantVec && !wantBld && !wantPoi && !wantCam && !wantSh) {
    mapDetailsBuildings.value = []
    mapDetailsRoads.value = []
    mapDetailsWater.value = []
    mapDetailsLanduse.value = []
    mapDetailsPois.value = []
    mapDetailsCameras.value = []
    mapDetailsShields.value = []
    return
  }
  const box = mm.viewBox(v.lat, v.lon, v.z, w.value, h.value, 24)
  const [west, south, rawEast, north] = box
  const east = rawEast < west ? rawEast + 360 : rawEast
  const seq = ++detailsSeq
  clearTimeout(detailsPoll)
  const optsLua = `{buildings=${wantBld},vector=${wantVec},pois=${wantPoi},cameras=${wantCam},shields=${wantSh}}`
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiMapDetails and beamngEarth_settings.uiMapDetails(${south},${west},${north},${east},${v.z},${optsLua}) or nil`, r => {
    if (seq !== detailsSeq || !r || !r.id) return
    let tries = 0
    const pollRes = () => {
      if (seq !== detailsSeq) return
      engineLua(`beamngEarth_settings and beamngEarth_settings.uiMapDetailsResult(${r.id}) or nil`, res => {
        if (seq !== detailsSeq) return
        if (!res) {
          if (++tries < 40) detailsPoll = setTimeout(pollRes, 100)
          return
        }
        mapDetailsBuildings.value = toArray(res.buildings)
        mapDetailsRoads.value = toArray(res.roads)
        mapDetailsWater.value = toArray(res.water)
        mapDetailsLanduse.value = toArray(res.landuse)
        mapDetailsPois.value = toArray(res.pois)
        mapDetailsCameras.value = toArray(res.cameras)
        mapDetailsShields.value = toArray(res.shields)
      })
    }
    detailsPoll = setTimeout(pollRes, 60)
  })
}

let pendingDraw = false
function isGestureActive() {
  return !!(drag || inertia || liveView || targetZoom !== null || zoomAnimFrame || panFrame || flyAnim || flyFrame || padFrame)
}
function flushPendingDraw() {
  if (pendingDraw && !isGestureActive()) {
    pendingDraw = false
    queueBuildingsDraw()
  }
}

function drawVectorAndBuildings() {
  buildingsFrame = null
  // Never paint vector/building canvases during a pointer drag or wheel/inertia zoom frame.
  if (isGestureActive()) {
    pendingDraw = true
    return
  }
  pendingDraw = false
  const pad = vecPad.value
  const cw = w.value + pad * 2
  const ch = h.value + pad * 2
  const activeDpr = mv.canvasDpr(cw, ch, dpr.value, gestureMotion)
  const pw = Math.max(1, Math.round(cw * activeDpr))
  const ph = Math.max(1, Math.round(ch * activeDpr))
  const vecScreen = (lat, lon) => {
    const p = screen(lat, lon)
    return { x: p.x + pad, y: p.y + pad }
  }
  const vcv = vectorEl.value
  if (vcv) {
    if (vcv.width !== pw) vcv.width = pw
    if (vcv.height !== ph) vcv.height = ph
    const vctx = vcv.getContext("2d")
    if (vctx) {
      if (!vectorVisible.value) {
        if (typeof vctx.setTransform === "function") vctx.setTransform(1, 0, 0, 1, 0, 0)
        vctx.clearRect(0, 0, pw, ph)
      } else {
        mv.paintVectorMap(vctx, {
          roads: mapDetailsRoads.value,
          water: mapDetailsWater.value,
          landuse: mapDetailsLanduse.value,
        }, {
          screen: vecScreen, z: view.value.z, theme: resolvedTheme.value, style: mapSettings.value.style,
          width: cw, height: ch, dpr: activeDpr,
        })
      }
    }
  }
  const cv = buildingsEl.value
  if (!cv) return
  if (cv.width !== pw) cv.width = pw
  if (cv.height !== ph) cv.height = ph
  const ctx2d = cv.getContext("2d")
  if (!ctx2d) return
  if (!buildings3dVisible.value) {
    if (typeof ctx2d.setTransform === "function") ctx2d.setTransform(1, 0, 0, 1, 0, 0)
    ctx2d.clearRect(0, 0, pw, ph)
    return
  }
  mb.paintBuildings3d(ctx2d, mapDetailsBuildings.value, {
    screen: vecScreen, z: view.value.z, theme: resolvedTheme.value, width: cw, height: ch,
    dpr: activeDpr, footprintsMinZ: mv.VECTOR_MIN_Z, motion: gestureMotion,
  })
}

function queueBuildingsDraw() {
  if (buildingsFrame === null) buildingsFrame = nextFrame(drawVectorAndBuildings) || 1
}

watch([view, w, h, dpr], () => {
  scheduleMapDetails(220)
  nextTick(queueBuildingsDraw)
})
watch([mapDetailsBuildings, mapDetailsRoads, mapDetailsWater, mapDetailsLanduse, buildings3dVisible, vectorVisible, resolvedTheme, () => mapSettings.value.style], () => nextTick(queueBuildingsDraw))
watch(() => [mapSettings.value.buildings3d, mapSettings.value.poiPins, mapSettings.value.speedCameras], () => scheduleMapDetails(40))
onUnmounted(() => {
  detailsSeq++; clearTimeout(detailsTimer); clearTimeout(detailsPoll); clearTimeout(settleTimer)
  stopZoom()
  if (buildingsFrame !== null && window.cancelAnimationFrame) window.cancelAnimationFrame(buildingsFrame)
})

const deShieldMarkers = computed(() => {
  view.value; w.value; h.value
  if (view.value.z < 9) return []
  return mapDetailsShields.value.map((s, i) => {
    const p = screen(s.lat, s.lon)
    return { ...s, key: `de_${s.label}_${i}`, sx: p.x, sy: p.y }
  }).filter(m => onScreen({ x: m.sx, y: m.sy }))
})

// ---- markers & unified clustered POI pins ------------------------------------------------
function screen(lat, lon) {
  const v = view.value
  return mm.toScreen(lat, lon, v.lat, v.lon, v.z, w.value, h.value)
}
const onScreen = p => p.x > -50 && p.y > -50 && p.x < w.value + 50 && p.y < h.value + 50

const placeMarkers = computed(() =>
  toArray(state.value.places).map(p => ({ ...p, ...(() => { const s = screen(p.lat, p.lon); return { sx: s.x, sy: s.y } })() }))
    .filter(p => onScreen({ x: p.sx, y: p.sy })))

const otherList = computed(() => toArray(state.value.others).map(o => (o.pid != null ? o : { ...o, pid: "name:" + o.name })))
const otherMarkers = computed(() =>
  otherList.value.map(o => {
    const s = o.pid === follow.value ? { x: w.value / 2, y: h.value / 2 } : screen(o.lat, o.lon)
    return { ...o, sx: s.x, sy: s.y }
  }).filter(o => onScreen({ x: o.sx, y: o.sy })))

const playerScreen = computed(() => {
  const p = state.value.player
  return p ? screen(p.lat, p.lon) : null
})
const targetScreen = computed(() => (target.value ? screen(target.value.lat, target.value.lon) : { x: 0, y: 0 }))
const selectedPlaceScreen = computed(() => (selectedPlace.value ? screen(selectedPlace.value.lat, selectedPlace.value.lon) : null))
const selectedPlaceMeta = computed(() => poi.poiMeta(selectedPlace.value || { kind: "place" }))
const selectedPlaceDist = computed(() => {
  const sp = selectedPlace.value, me = state.value.player
  if (!sp || !me) return null
  return mm.distanceM(me.lat, me.lon, sp.lat, sp.lon)
})

function openPlaceCard(place) {
  if (!place || !Number.isFinite(Number(place.lat)) || !Number.isFinite(Number(place.lon))) return
  selectedPlace.value = {
    lat: Number(place.lat),
    lon: mm.wrapLon(Number(place.lon)),
    name: place.name || "",
    brand: place.brand || "",
    kind: place.kind || "place",
    badge: place.badge || "",
    elev: place.elev != null ? Number(place.elev) : null,
    savedId: place.savedId || null,
  }
}

function onPoiClick(m) {
  if (m.cluster) {
    follow.value = false
    flyTo(m.lat, m.lon, Math.min(mm.MAX_Z, Math.max(view.value.z + 2, 15.5)))
    return
  }
  openPlaceCard(m)
}

function navigateSelectedPlace() {
  const p = selectedPlace.value
  if (!p) return
  setGps(p.lat, p.lon, p.name || p.badge || "")
  selectedPlace.value = null
}
function addStopSelectedPlace() {
  const p = selectedPlace.value
  if (!p) return
  addStopAt(p.lat, p.lon, p.name || p.badge || "")
  selectedPlace.value = null
}
function teleportSelectedPlace() {
  const p = selectedPlace.value
  if (!p || state.value.cannotGo) return
  selectedPlace.value = null
  teleportNow(p.lat, p.lon, p.name || "")
}
function saveSelectedPlace() {
  const p = selectedPlace.value
  if (!p) return
  const ll = `${p.lat.toFixed(6)}, ${p.lon.toFixed(6)}`
  placesCall(`uiPlaceAdd(${luaStr(p.name || "")}, ${luaStr(ll)})`, "Saved", () => showToast("Place saved"))
}
function copySelectedPlace() {
  const p = selectedPlace.value
  if (!p) return
  copyText(`${p.lat.toFixed(6)}, ${p.lon.toFixed(6)}`)
}
function focusSavedPlace(p) {
  showOnMap(p)
  openPlaceCard({ lat: p.lat, lon: p.lon, name: p.name || p.text, kind: "place", savedId: p.id })
}

// ---- Borders, Places, Highways -----------------------------------------------------------
const layersOn = ref(stored("beamngEarthMapLayers", "1") !== "0")
watch(layersOn, on => store("beamngEarthMapLayers", on ? "1" : "0"))
const borderBoxes = mm.lineBoxes(layerData.borders), borderNorm = mm.normLines(layerData.borders)
const stateBoxes = mm.lineBoxes(layerData.states), stateNorm = mm.normLines(layerData.states)
const countryPoints = layerData.countries.map(c => [c[0], c[1], c[2], Math.max(1.5, c[3] - 0.5)]).sort((a, b) => a[3] - b[3])
const countryNorm = mm.normPoints(countryPoints)
const placePoints = layerData.places.map(p => [p[0], p[1], p[2], mm.placeMinZoom(p[3], p[4]), p[4]])
const placeNorm = mm.normPoints(placePoints)

const lineAnchor = ref(null)
const lineShift = ref({ x: 0, y: 0 })
function placeLines() {
  const v = view.value, W = w.value, H = h.value
  const pad = Math.round(Math.max(W, H) / 2)
  const s = mm.TILE * Math.pow(2, v.z)
  const shiftable = s > W + 2 * pad + 40
  const a = lineAnchor.value
  if (shiftable && a && a.pad === pad && a.z === v.z && a.w === W && a.h === H) {
    const pa = mm.project(a.lat, a.lon, v.z), pc = mm.project(v.lat, v.lon, v.z)
    let dx = pa.x - pc.x
    if (dx > s / 2) dx -= s
    if (dx < -s / 2) dx += s
    const dy = pa.y - pc.y
    if (Math.abs(dx) <= pad && Math.abs(dy) <= pad) { lineShift.value = { x: dx - pad, y: dy - pad }; return }
  }
  const p = shiftable ? pad : 0
  lineAnchor.value = { lat: v.lat, lon: v.lon, z: v.z, w: W, h: H, pad: p }
  lineShift.value = { x: -p, y: -p }
}
watch([view, w, h], placeLines, { immediate: true })
const lineTransform = computed(() => `translate(${lineShift.value.x.toFixed(2)},${lineShift.value.y.toFixed(2)})`)
function anchoredLines(lines, boxes, norm) {
  const a = lineAnchor.value
  return mm.visibleLines(lines, boxes, a.lat, a.lon, a.z, a.w + 2 * a.pad, a.h + 2 * a.pad, 3000, norm)
}
const borderLines = computed(() => {
  const a = lineAnchor.value
  return layersOn.value && a && a.z <= 13 ? anchoredLines(layerData.borders, borderBoxes, borderNorm) : []
})
const stateLines = computed(() => {
  const a = lineAnchor.value
  return layersOn.value && a && a.z >= 4 && a.z <= 13 ? anchoredLines(layerData.states, stateBoxes, stateNorm) : []
})
const countryLabels = computed(() => {
  const v = view.value
  return layersOn.value ? mm.visibleLabels(countryPoints, v.lat, v.lon, v.z, w.value, h.value, { maxZoom: 6.5, charW: 8, norm: countryNorm }) : []
})
const placeLabels = computed(() => {
  const v = view.value
  return layersOn.value ? mm.visibleLabels(placePoints, v.lat, v.lon, v.z, w.value, h.value, { max: 80, norm: placeNorm }) : []
})

const HW_MAX_Z = 10.5, HW_I_MIN_Z = 3.5, HW_US_MIN_Z = 6
const highwaysOn = ref(stored("beamngEarthMapHighways", "0") === "1")
watch(highwaysOn, on => store("beamngEarthMapHighways", on ? "1" : "0"))
const hw = shallowRef(null)
let hwLoading = false
function loadHighways() {
  if (hw.value || hwLoading) return
  hwLoading = true
  import("./maphighways.js").then(m => {
    const d = m.default
    hw.value = {
      interstates: d.interstates, iBoxes: mm.lineBoxes(d.interstates), iNorm: mm.normLines(d.interstates),
      us: d.us, usBoxes: mm.lineBoxes(d.us), usNorm: mm.normLines(d.us),
      shields: d.shields, shieldNorm: mm.normPoints(d.shields),
    }
  }).catch(e => console.error("BeamNG.Earth: Highways layer failed to load", e))
    .finally(() => { hwLoading = false })
}
watch(highwaysOn, on => { if (on) loadHighways() }, { immediate: true })
const hwShown = computed(() => highwaysOn.value && !!hw.value && view.value.z <= HW_MAX_Z)
const hwFar = computed(() => view.value.z < 6)
const interstateLines = computed(() => {
  const a = lineAnchor.value, d = hw.value
  return highwaysOn.value && d && a && a.z >= HW_I_MIN_Z && a.z <= HW_MAX_Z ? anchoredLines(d.interstates, d.iBoxes, d.iNorm) : []
})
const usRouteLines = computed(() => {
  const a = lineAnchor.value, d = hw.value
  return highwaysOn.value && d && a && a.z >= HW_US_MIN_Z && a.z <= HW_MAX_Z ? anchoredLines(d.us, d.usBoxes, d.usNorm) : []
})
const SHIELDS = { I2: mm.shieldPath("I", 2), I3: mm.shieldPath("I", 3), US2: mm.shieldPath("US", 2), US3: mm.shieldPath("US", 3) }
const hwShields = computed(() => {
  const v = view.value, d = hw.value
  if (!hwShown.value) return []
  return mm.visibleLabels(d.shields, v.lat, v.lon, v.z, w.value, h.value,
    { maxZoom: HW_MAX_Z + 0.01, max: 90, charW: 7, lineH: 18, pad: 26, norm: d.shieldNorm })
    .map(s => {
      const p = SHIELDS[s.rank + (s.name.length >= 3 ? "3" : "2")]
      return {
        key: s.rank + s.name + "@" + s.x.toFixed(0) + "," + s.y.toFixed(0), kind: s.rank, name: s.name,
        body: p.body, top: p.top, small: s.name.length >= 3,
        transform: `translate(${s.x.toFixed(1)},${s.y.toFixed(1)})`,
      }
    })
})

const grid = computed(() => {
  if (!mapSettings.value.telemetryGrid) return []
  const v = view.value
  const pxPerDeg = 256 * Math.pow(2, v.z) / 360
  const steps = [30, 10, 5, 2, 1, 0.5, 0.2, 0.1, 0.05, 0.02, 0.01, 0.005, 0.002, 0.001]
  const step = steps.find(s => s * pxPerDeg < 300) || 0.001
  const tl = mm.fromScreen(0, 0, v.lat, v.lon, v.z, w.value, h.value)
  const br = mm.fromScreen(w.value, h.value, v.lat, v.lon, v.z, w.value, h.value)
  const out = []
  const dec = step >= 1 ? 0 : Math.min(3, Math.ceil(-Math.log10(step)))
  let lon0 = tl.lon, lon1 = br.lon
  if (lon1 < lon0) lon1 += 360
  for (let k = Math.ceil(lon0 / step); k * step <= lon1 && out.length < 200; k++) {
    const lon = mm.wrapLon(k * step)
    const x = screen(v.lat, lon).x
    out.push({ key: "x" + k, x1: x, y1: 0, x2: x, y2: h.value, cls: Math.abs(lon) < 1e-9 ? "meridian" : "",
      label: `${Math.abs(lon).toFixed(dec)}°${lon < 0 ? "W" : lon > 0 ? "E" : ""}`, lx: x + 4, ly: 74 })
  }
  for (let k = Math.ceil(br.lat / step); k * step <= tl.lat && out.length < 400; k++) {
    const lat = k * step
    const y = screen(lat, v.lon).y
    out.push({ key: "y" + k, x1: 0, y1: y, x2: w.value, y2: y, cls: Math.abs(lat) < 1e-9 ? "meridian" : "",
      label: `${Math.abs(lat).toFixed(dec)}°${lat < 0 ? "S" : lat > 0 ? "N" : ""}`, lx: 6, ly: y - 4 })
  }
  return out
})

const cursorText = computed(() => {
  const c = cursor.value
  const z = `Z${view.value.z.toFixed(1)}`
  return c ? `${mm.fmtLatLon(c.lat, c.lon)} · ${z}` : z
})

// ---- Mouse & Pointer: Zero-Redraw GPU Panning, Wheel Zoom, Click-to-Place-Card ----------
function localXY(ev) {
  const r = viewEl.value.getBoundingClientRect()
  return { x: ev.clientX - r.left, y: ev.clientY - r.top }
}

function onDown(ev) {
  if (ev.pointerType === "mouse" && ev.button !== 0) return
  stopMotion()
  layersPanel.value = false
  if (playersPanel.value) { closePlayers(); return }
  if (ctx.value) { closeCtx(); return }
  dismissSearch()
  if (selecting.value || ev.shiftKey) { startBox(ev); return }
  const rect = viewEl.value.getBoundingClientRect()
  const p = { x: ev.clientX - rect.left, y: ev.clientY - rect.top }
  drag = { x: p.x, y: p.y, sx: p.x, sy: p.y, moved: false, vx: 0, vy: 0, t: performance.now(), pointerId: ev.pointerId, left: rect.left, top: rect.top }
  window.addEventListener("pointermove", onMove)
  window.addEventListener("pointerup", onUp)
  window.addEventListener("pointercancel", onUp)
}

let hoverPending = null, hoverRaf = 0, lastHoverMs = 0
function flushHover() {
  hoverRaf = 0
  if (!hoverPending || !viewEl.value || drag || inertia || zoomAnimFrame) { hoverPending = null; return }
  const p = hoverPending
  hoverPending = null
  lastHoverMs = performance.now()
  const v = currentView()
  cursor.value = mm.fromScreen(p.x, p.y, v.lat, v.lon, v.z, w.value, h.value)
}
function onHover(ev) {
  if (!viewEl.value || drag || inertia || zoomAnimFrame || panFrame) return
  hoverPending = localXY(ev)
  if (performance.now() - lastHoverMs < 48) return
  if (!hoverRaf) hoverRaf = nextFrame(flushHover) || 1
}

function applyPan() {
  panFrame = 0
  if (!panDx && !panDy) return
  const lv = liveView || { ...view.value }
  const c = mm.pan(lv.lat, lv.lon, lv.z, panDx, panDy)
  panDx = 0; panDy = 0
  liveView = { lat: c.lat, lon: c.lon, z: lv.z }
  // Only the GPU compositor layer moves here: zero Vue reactive writes / canvas paints per frame.
  applyStageTransform()
}

function onMove(ev) {
  if (!drag) return
  const p = { x: ev.clientX - drag.left, y: ev.clientY - drag.top }
  const dx = p.x - drag.x, dy = p.y - drag.y
  if (!drag.moved && Math.hypot(p.x - drag.sx, p.y - drag.sy) < 4) return
  const now = performance.now()
  const dt = Math.max(4, now - drag.t)
  drag.vx = drag.vx * 0.45 + (dx / dt) * 0.55
  drag.vy = drag.vy * 0.45 + (dy / dt) * 0.55
  drag.t = now
  drag.moved = true
  gestureMotion = true
  if (follow.value) follow.value = false
  panDx += dx; panDy += dy
  drag.x = p.x; drag.y = p.y
  if (!panFrame) panFrame = nextFrame(applyPan) || 1
}

let clickTimer = null
function onUp(ev) {
  window.removeEventListener("pointermove", onMove)
  window.removeEventListener("pointerup", onUp)
  window.removeEventListener("pointercancel", onUp)
  applyPan()
  const d = drag
  drag = null
  if (d && d.moved) {
    if (performance.now() - d.t < 90 && Math.hypot(d.vx, d.vy) >= 0.35) {
      startInertia(d.vx, d.vy)
    } else {
      scheduleSettleCommit(mv.DEBOUNCE_REDRAW_MS)
    }
  } else if (d && !d.moved) {
    flushPendingDraw()
    const p = localXY(ev)
    const v = currentView()
    const ll = mm.fromScreen(p.x, p.y, v.lat, v.lon, v.z, w.value, h.value)
    clearTimeout(clickTimer)
    clickTimer = setTimeout(() => {
      openPlaceCard({ lat: ll.lat, lon: ll.lon, name: "", kind: "place", badge: "Dropped Pin" })
    }, 220)
  }
}

function stepContinuousZoom() {
  zoomAnimFrame = 0
  if (targetZoom === null) {
    scheduleSettleCommit(mv.DEBOUNCE_REDRAW_MS)
    return
  }
  const lv = liveView || { ...view.value }
  const step = mv.smoothZoomStep(lv.z, targetZoom, mv.ZOOM_SMOOTH_ALPHA)
  const anchor = followingPlayer()
    ? { x: w.value / 2, y: h.value / 2 }
    : (zoomAnchor || { x: w.value / 2, y: h.value / 2 })
  liveView = mm.zoomAt(lv.lat, lv.lon, lv.z, step.z, anchor.x, anchor.y, w.value, h.value)
  // Only the GPU compositor layer scales here: zero Vue reactive writes / canvas paints per zoom tick.
  applyStageTransform()
  if (step.settled) {
    targetZoom = null
    zoomAnchor = null
    scheduleSettleCommit(mv.DEBOUNCE_REDRAW_MS)
  } else {
    zoomAnimFrame = nextFrame(stepContinuousZoom) || 1
  }
}

function onWheel(ev) {
  flyAnim = null
  inertia = null
  clearTimeout(settleTimer)
  settleTimer = null
  if (flyFrame && window.cancelAnimationFrame) window.cancelAnimationFrame(flyFrame)
  if (inertiaFrame && window.cancelAnimationFrame) window.cancelAnimationFrame(inertiaFrame)
  flyFrame = 0
  inertiaFrame = 0
  const p = localXY(ev)
  const lv = liveView || { ...view.value }
  const rawDelta = -ev.deltaY * (ev.deltaMode === 1 ? 0.08 : 0.0028)
  const deltaZ = Math.max(-0.85, Math.min(0.85, rawDelta))
  const baseZ = targetZoom !== null ? targetZoom : lv.z
  targetZoom = Math.max(mm.MIN_Z, Math.min(mm.MAX_Z, baseZ + deltaZ))
  if (followingPlayer()) {
    zoomAnchor = { x: w.value / 2, y: h.value / 2 }
  } else {
    zoomAnchor = p
    if ((Math.abs(p.x - w.value / 2) > 2 || Math.abs(p.y - h.value / 2) > 2) && follow.value) follow.value = false
  }
  gestureMotion = true
  if (!zoomAnimFrame) zoomAnimFrame = nextFrame(stepContinuousZoom) || 1
}

function onDblClick(ev) {
  clearTimeout(clickTimer)
  if (Date.now() - followedAt < 500) return
  const p = localXY(ev)
  const v = currentView()
  const targetPt = followingPlayer() ? { lat: v.lat, lon: v.lon } : mm.fromScreen(p.x, p.y, v.lat, v.lon, v.z, w.value, h.value)
  if (!followingPlayer()) follow.value = false
  flyTo(targetPt.lat, targetPt.lon, Math.min(mm.MAX_Z, v.z + 1.2), 260)
}

function zoomBy(d) {
  const v = currentView()
  flyTo(v.lat, v.lon, Math.max(mm.MIN_Z, Math.min(mm.MAX_Z, Math.round(v.z + d))), 220)
}

function resetNorth() {
  const p = state.value.player
  if (p) flyTo(p.lat, p.lon, view.value.z, 260)
  showToast("North-up aligned")
}

function centreOnMe() {
  follow.value = true
  const p = state.value.player
  if (p) {
    const z = mapSettings.value.autoZoom && p.speed != null
      ? mt.speedAdaptiveZoom(Number(p.speed) * 3.6)
      : Math.max(view.value.z, 15.5)
    flyTo(p.lat, p.lon, z, 360)
  }
}

// ---- BeamMP Players ----------------------------------------------------------------------
const playersPanel = ref(false)
const playerRows = computed(() => {
  const me = state.value.player
  const rows = otherList.value.map(o => ({ ...o, dist: me ? mm.distanceM(me.lat, me.lon, o.lat, o.lon) : null }))
  return me ? rows.sort((a, b) => a.dist - b.dist) : rows
})
function closePlayers() {
  const el = document.activeElement
  const lost = !el || el === document.body || !!(el.closest && el.closest(".players-panel"))
  playersPanel.value = false
  if (lost && rootEl.value) rootEl.value.focus({ preventScroll: true })
}
let followedAt = 0
const followingPlayer = () => typeof follow.value === "string"
const followedPlayer = computed(() => (followingPlayer() ? otherList.value.find(p => p.pid === follow.value) || null : null))
function followPlayer(o) {
  closePlayers()
  if (follow.value === o.pid) { if (Date.now() - followedAt > 500) follow.value = false; return }
  followedAt = Date.now()
  follow.value = o.pid
  glide = null
  flyTo(o.lat, o.lon, Math.max(view.value.z, 13), 360)
}
const GLIDE_MS = 2000
let glide = null, glideFrame = 0
function glideTo(lat, lon) {
  if (glide && glide.lat === lat && glide.lon === lon) return
  const v = view.value, s = screen(lat, lon)
  const dx = s.x - w.value / 2, dy = s.y - h.value / 2
  if (Math.abs(dx) < 0.5 && Math.abs(dy) < 0.5) return
  if (Math.abs(dx) > w.value || Math.abs(dy) > h.value) { glide = null; view.value = { lat, lon, z: v.z }; return }
  glide = { lat, lon, lat0: v.lat, lon0: v.lon, dLat: lat - v.lat, dLon: mm.wrapLon(lon - v.lon), t0: performance.now() }
  if (!glideFrame) glideFrame = nextFrame(glideStep) || 1
}
function glideStep(now) {
  glideFrame = 0
  const g = glide
  if (!g || !followingPlayer()) { glide = null; return }
  const t = Math.max(0, Math.min(1, ((typeof now === "number" ? now : performance.now()) - g.t0) / GLIDE_MS))
  view.value = { lat: g.lat0 + g.dLat * t, lon: mm.wrapLon(g.lon0 + g.dLon * t), z: view.value.z }
  if (t < 1) glideFrame = nextFrame(glideStep) || 1
  else glide = null
}
function gpsToPlayer(o) { closePlayers(); setGps(o.lat, o.lon, o.name) }
function showAllPlayers() {
  const pts = state.value.player ? [state.value.player, ...otherList.value] : otherList.value
  if (!pts.length) return
  closePlayers()
  follow.value = false
  const right = panelOpen.value ? 360 : 0
  const v = mm.fitView(pts, w.value - right, h.value, 80)
  const shifted = mm.pan(v.lat, v.lon, v.z, -right / 2, 0)
  flyTo(shifted.lat, shifted.lon, v.z, 380)
}

// ---- Controller --------------------------------------------------------------------------
const padMode = ref(false)
const PAD_PAN_PX_S = 900, PAD_ZOOM_S = 2.5, PAD_DEAD = 0.08
const pad = { lr: 0, ud: 0, zin: 0, zout: 0, zaxis: 0, keys: [0, 0, 0, 0] }
let padFrame = 0, padLast = 0
function padActive() {
  return Math.abs(pad.lr) > PAD_DEAD || Math.abs(pad.ud) > PAD_DEAD || pad.zin > PAD_DEAD || pad.zout > PAD_DEAD ||
    Math.abs(pad.zaxis) > PAD_DEAD || pad.keys.some(k => k > 0)
}
function padTick(ts) {
  padFrame = 0
  const dt = padLast ? Math.min(0.1, (ts - padLast) / 1000) : 1 / 60
  padLast = ts
  const sq = v => (Math.abs(v) > PAD_DEAD ? Math.sign(v) * v * v : 0)
  const kx = pad.keys[3] - pad.keys[2], ky = pad.keys[0] - pad.keys[1]
  const sx = sq(pad.lr) + kx, sy = sq(pad.ud) + ky
  const dz = (pad.zin > PAD_DEAD ? pad.zin : 0) - (pad.zout > PAD_DEAD ? pad.zout : 0) + sq(pad.zaxis)
  if (sx || sy || dz) {
    if (sx || sy || !followingPlayer()) follow.value = false
    const v = view.value
    let nv = v
    if (sx || sy) {
      const c = mm.pan(v.lat, v.lon, v.z, -sx * PAD_PAN_PX_S * dt, sy * PAD_PAN_PX_S * dt)
      nv = { ...nv, lat: c.lat, lon: c.lon }
    }
    if (dz) nv = { ...nv, z: Math.max(mm.MIN_Z, Math.min(mm.MAX_Z, nv.z + dz * PAD_ZOOM_S * dt)) }
    view.value = nv
    if (selecting.value && boxStart.value && !areaAsk.value) boxEnd.value = { lat: nv.lat, lon: nv.lon }
  }
  if (padActive()) padFrame = nextFrame(padTick) || 1
  else padLast = 0
}
function releaseButtons() {
  const root = rootEl.value
  if (!root) return
  resultIndex.value = hoverIndex.value = -1
  hoverEnd()
  root.querySelectorAll(".focus-visible").forEach(el => { el.classList.remove("focus-visible"); if (el.blur) el.blur() })
  if (document.activeElement && root.contains(document.activeElement) && document.activeElement !== root) document.activeElement.blur()
  root.focus({ preventScroll: true })
}
function padStart() {
  padMode.value = true
  if (padActive()) releaseButtons()
  if (!padFrame && padActive()) padFrame = nextFrame(padTick) || 1
}
function showSelected() {
  nextTick(() => {
    const el = rootEl.value && rootEl.value.querySelector(".focus-visible")
    if (el && el.scrollIntoView) el.scrollIntoView({ block: "nearest", inline: "nearest" })
    const result = el && el.dataset && el.dataset.resultIndex
    if (result != null) selectResult(Number(result))
  })
}
const FOCUS_MOVES = new Set(["focus_u", "focus_d", "focus_l", "focus_r", "focus_ud", "focus_lr"])
function buttonFocused() { return !!(rootEl.value && rootEl.value.querySelector(".focus-visible")) }
function padSelect() {
  if (buttonFocused()) return
  if (selecting.value && !areaAsk.value) {
    padMode.value = true
    const v = view.value
    if (!boxStart.value) { boxStart.value = boxEnd.value = { lat: v.lat, lon: v.lon }; return }
    boxEnd.value = { lat: v.lat, lon: v.lon }
    askArea()
    return
  }
  if (!padMode.value) { padMode.value = true; return }
  if (state.value.gps) { clearGps(); return }
  const v = view.value
  setGps(v.lat, v.lon, "")
}
function padTeleport() {
  if (selecting.value) { if (areaAsk.value) confirmArea(); return }
  if (state.value.cannotGo || busy.value) return
  const g = state.value.gps
  if (g) teleportNow(g.lat, g.lon, g.name)
  else if (padMode.value) teleportNow(view.value.lat, view.value.lon, "")
}
function padAutodrive() {
  if (selecting.value) return
  const g = state.value.gps
  if (g) setAutodrive(!g.autodrive)
  else if (padMode.value) setGps(view.value.lat, view.value.lon, "", () => setAutodrive(true))
}
const PAD_BUTTONS = { action_2: padTeleport, context: padAutodrive, pad_x: padTeleport, pad_y: padAutodrive }
const PAD_BUTTON_MS = 300
const padPressedAt = new Map()
function padButton(name, value) {
  const fn = PAD_BUTTONS[name]
  if (embedded || !fn || Number(value) !== 1) return
  const now = Date.now()
  if (now - (padPressedAt.get(fn) || 0) < PAD_BUTTON_MS) return
  padPressedAt.set(fn, now)
  fn()
}
const mapEvents = useEvents()
mapEvents.on("BeamNGEarthMapInput", d => {
  if (!d) return
  const a = Number(d.a) || 0
  switch (d.kind) {
    case "move_lr": pad.lr = a; padStart(); break
    case "move_ud": pad.ud = a; padStart(); break
    case "zoom_trigger": if (d.b) pad.zin = Math.abs(a) * 2; else pad.zout = Math.abs(a) * 2; padStart(); break
    case "zoom_axis": pad.zaxis = -a * 2; padStart(); break
    case "move_key": if (d.b >= 1 && d.b <= 4) pad.keys[d.b - 1] = a; if (a) padStart(); break
    case "select": padSelect(); break
    case "pad_x": case "pad_y": padButton(d.kind, a); break
    case "filter": if (a) cycleCache(Number(d.b) < 0 || a < 0 ? -1 : 1); break
  }
})
mapEvents.on("UINavigation", (name, value) => {
  if (FOCUS_MOVES.has(name)) { if (Number(value)) showSelected(); return }
  if (selecting.value && (name === "back" || name === "cancel" || name === "menu_back") && Number(value)) { cancelSelect(); return }
  padButton(name, value)
})
function onNavDeclared() { return false }
watch(cursor, () => { if (padMode.value && !padActive()) padMode.value = false })

// ---- Cache view (explicit Layer toggle: Off [default] / World Built / Elevation) ---------
const cacheEl = ref(null)
const cacheLayer = ref(mt.loadCacheOverlay(typeof localStorage !== "undefined" ? localStorage : null))
const cacheOn = computed(() => cacheLayer.value !== "off")
const cacheMode = computed(() => (cacheLayer.value === "elevation" ? "elevation" : "world"))
const cacheSelectConfig = { value: o => o.value, label: o => o.label }
function setCacheLayer(val) {
  const clean = mt.saveCacheOverlay(typeof localStorage !== "undefined" ? localStorage : null, val)
  cacheLayer.value = clean
  updateMapSetting("cacheOverlay", clean)
}
const cacheGrid = ref(null)
const cacheMsg = ref("")
const CACHE_ASK_MS = 300, CACHE_REFRESH_MS = 5000, CACHE_POLL_MS = 100, CACHE_POLL_TRIES = 50
let cacheTimer = null, cachePollTimer = null, cacheSeq = 0
function scheduleCache(ms_) { clearTimeout(cacheTimer); cacheTimer = setTimeout(askCache, ms_) }
function askCache() {
  cacheTimer = null
  if (!cacheOn.value) return
  const v = view.value
  const b = mm.cacheGridBox(v.lat, v.lon, v.z, w.value, h.value, mm.cacheGridZoom(v.z))
  const mode = cacheMode.value
  const seq = ++cacheSeq
  clearTimeout(cachePollTimer)
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiCacheMap and beamngEarth_settings.uiCacheMap(${b.z}, ${b.x0}, ${b.y0}, ${b.x1}, ${b.y1}, ${luaStr(mode)}) or nil`, r => {
    if (seq !== cacheSeq) return
    if (!r || r.error || !r.id) { cacheMsg.value = (r && r.error) || "Cache view unavailable"; scheduleCache(CACHE_REFRESH_MS); return }
    let tries = 0
    const pollC = () => {
      if (seq !== cacheSeq) return
      engineLua(`beamngEarth_settings and beamngEarth_settings.uiCacheMapResult(${r.id}) or nil`, res => {
        if (seq !== cacheSeq) return
        if (!res) {
          if (++tries < CACHE_POLL_TRIES) cachePollTimer = setTimeout(pollC, CACHE_POLL_MS)
          else { cacheMsg.value = "No answer from server"; scheduleCache(CACHE_REFRESH_MS) }
          return
        }
        const waiting = res.ready === false
        cacheMsg.value = res.error ? String(res.error) : waiting ? "Indexing cache…" : ""
        if (!res.error && !waiting) cacheGrid.value = { z: res.z, x0: res.x0, y0: res.y0, w: res.w, h: res.h, cells: mm.b64Bytes(res.cells), mode }
        scheduleCache(waiting ? 1000 : CACHE_REFRESH_MS)
      })
    }
    cachePollTimer = setTimeout(pollC, CACHE_POLL_MS / 2)
  })
}
watch([view, w, h], () => { if (cacheOn.value) scheduleCache(CACHE_ASK_MS) })
watch([cacheOn, cacheMode], () => {
  if (cacheGrid.value && cacheGrid.value.mode !== cacheMode.value) cacheGrid.value = null
  if (cacheOn.value) scheduleCache(0)
  else { cacheSeq++; clearTimeout(cacheTimer); clearTimeout(cachePollTimer); cacheMsg.value = "" }
}, { immediate: true })
onUnmounted(() => { cacheSeq++; clearTimeout(cacheTimer); clearTimeout(cachePollTimer) })

// ---- Stations (Fuel + EV) + Combined Interactive Clustered POIs --------------------------
const stationItems = shallowRef([])
const STATION_ASK_MS = 400, STATION_PARTIAL_MS = 2000, STATION_POLL_MS = 150, STATION_POLL_TRIES = 140
const NEAR_FROM_HERE_MS = 20000
let stationTimer = null
const mapSlot = { seq: 0, timer: null }, nearSlot = { seq: 0, timer: null }
function askStations(slot, lat, lon, rKm, kinds, mode, cb) {
  const seq = ++slot.seq
  clearTimeout(slot.timer)
  const list = "{" + kinds.map(luaStr).join(",") + "}"
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiStations and beamngEarth_settings.uiStations(${luaNum(lat)}, ${luaNum(lon)}, ${luaNum(rKm)}, ${list}, ${luaStr(mode)}) or nil`, r => {
    if (seq !== slot.seq) return
    if (!r || r.error || !r.id) { cb(r && r.error ? { items: [], error: r.error } : null); return }
    let tries = 0
    const pollS = () => {
      if (seq !== slot.seq) return
      engineLua(`beamngEarth_settings and beamngEarth_settings.uiStationsResult(${r.id}) or nil`, res => {
        if (seq !== slot.seq) return
        if (res) cb(res)
        else if (++tries < STATION_POLL_TRIES) slot.timer = setTimeout(pollS, STATION_POLL_MS)
        else cb(null)
      })
    }
    slot.timer = setTimeout(pollS, STATION_POLL_MS)
  })
}
function scheduleStations(ms_) { clearTimeout(stationTimer); stationTimer = setTimeout(askMapStations, ms_) }
function askMapStations() {
  stationTimer = null
  const v = view.value
  if (!mapSettings.value.poiPins || v.z < ms.ICON_Z) { stationItems.value = []; return }
  askStations(mapSlot, v.lat, v.lon, ms.radiusKm(v, w.value, h.value), ["fuel", "ev"], "map", res => {
    if (!res) return
    stationItems.value = toArray(res.items)
    if (res.partial) scheduleStations(STATION_PARTIAL_MS)
  })
}
watch([view, w, h], () => scheduleStations(STATION_ASK_MS))
watch(() => mapSettings.value.poiPins, () => scheduleStations(0), { immediate: true })
onUnmounted(() => {
  mapSlot.seq++; nearSlot.seq++; nearSearchState.gen++
  clearTimeout(stationTimer); clearTimeout(mapSlot.timer); clearTimeout(nearSlot.timer); clearTimeout(nearSearchState.retry)
})

const poiMarkers = computed(() => {
  const v = view.value
  const combined = []
  if (mapSettings.value.poiPins && v.z >= ms.ICON_Z) {
    for (const s of stationItems.value) combined.push(s)
    for (const p of mapDetailsPois.value) combined.push(p)
  }
  if (mapSettings.value.speedCameras && v.z >= 12) {
    for (const c of mapDetailsCameras.value) combined.push(c)
  }
  return poi.clusterPois(combined, {
    z: v.z, screen, width: w.value, height: h.value,
    poiPins: mapSettings.value.poiPins, speedCameras: mapSettings.value.speedCameras,
  })
})

// ---- Power plants & Aircraft -------------------------------------------------------------
const plantsOn = ref(stored("beamngEarth.map.plants", "0") === "1")
watch(plantsOn, on => store("beamngEarth.map.plants", on ? "1" : "0"), { flush: "sync" })
const plantItems = shallowRef([])
let plantTimer = null, plantPoll = null, plantGen = 0
function askPlants() {
  plantTimer = null; clearTimeout(plantPoll)
  const v = view.value
  if (!plantsOn.value || v.z < mp.ICON_Z) { plantItems.value = []; return }
  const gen = ++plantGen
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiPlants and beamngEarth_settings.uiPlants(${luaNum(v.lat)}, ${luaNum(v.lon)}, ${luaNum(mp.radiusKm(v, w.value, h.value))}) or nil`, r => {
    if (gen !== plantGen || !r || !r.id) return
    let tries = 0
    const pollP = () => {
      engineLua(`beamngEarth_settings and beamngEarth_settings.uiPlantsResult(${r.id}) or nil`, res => {
        if (gen !== plantGen) return
        if (res) { plantItems.value = toArray(res.items); return }
        if (++tries < STATION_POLL_TRIES) plantPoll = setTimeout(pollP, STATION_POLL_MS)
      })
    }
    plantPoll = setTimeout(pollP, STATION_POLL_MS)
  })
}
function schedulePlants(ms_) { clearTimeout(plantTimer); plantTimer = setTimeout(askPlants, ms_) }
watch([view, w, h], () => { if (plantsOn.value) schedulePlants(400) })
watch(plantsOn, () => schedulePlants(0), { immediate: true })
onUnmounted(() => { clearTimeout(plantTimer); clearTimeout(plantPoll) })
const plantMarkers = computed(() => {
  const v = view.value
  const shown = mp.visible(plantItems.value, v.z)
    .map(i => { const s = screen(i.lat, i.lon); return { ...i, sx: s.x, sy: s.y } })
    .filter(m => onScreen({ x: m.sx, y: m.sy }))
  return v.z >= mp.LABEL_Z ? ms.labels(shown, ms.LABEL_Z, w.value, h.value) : shown.map(m => ({ ...m, showLabel: false }))
})

const airOn = ref(stored("beamngEarth.map.air", "1") === "1")
watch(airOn, on => store("beamngEarth.map.air", on ? "1" : "0"), { flush: "sync" })
const airFeature = ref(false)
const airItems = shallowRef([])
function pollAir() {
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiAirTraffic and beamngEarth_settings.uiAirTraffic(${airOn.value ? "true" : "false"}) or nil`, r => {
    airFeature.value = !!(r && r.status && r.status.on)
    airItems.value = (r && Array.isArray(r.items)) ? r.items : []
  })
}
const airTimer = setInterval(pollAir, ma.POLL_MS)
pollAir()
onUnmounted(() => clearInterval(airTimer))
const airMarkers = computed(() => {
  if (!airOn.value || !airFeature.value) return []
  return ma.markers(airItems.value, view.value.z, screen, onScreen)
})

function nearestStation() {
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiNearest and beamngEarth_settings.uiNearest() or nil`, r => {
    showToast(r && r.error ? r.error : "Finding nearest station…")
  })
}
const nearSearchState = { gen: 0, retry: null }
function ctxNearest() {
  if (!ctx.value) return
  const c = ctx.value
  closeCtx()
  showToast("Finding nearest station…")
  ms.nearSearch(nearSearchState, cb => askStations(nearSlot, c.lat, c.lon, ms.R_KM_MAX, ["fuel", "ev"], "near", cb), res => {
    const best = res && toArray(res.items)[0]
    if (!best) { showToast(res && res.error ? res.error : "No station within " + ms.R_KM_MAX + " km"); return }
    setGps(best.lat, best.lon, best.name || ms.NAMES[best.kind])
    scheduleStations(0)
  }, { limitMs: NEAR_FROM_HERE_MS })
}

// ---- Debug overlays ----------------------------------------------------------------------
const debugEl = ref(null), debugOn = ref(false), debugAvail = ref(false)
function askDebugAvail() {
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiCliffDebugAvailable and beamngEarth_settings.uiCliffDebugAvailable() or false`,
    r => { debugAvail.value = r === true; if (!debugAvail.value) debugOn.value = false })
}
const debugMode = ref("cliff_regions")
const debugOptions = ref([
  { label: "Natural cliff regions", value: "cliff_regions" },
  { label: "Generated cliffs & road cuts", value: "cliff_generated" },
  { label: "Cliff outcrops & rubble", value: "cliff_rocks" },
  { label: "Road-cut material regions", value: "cliff_cuts" },
])
const debugData = ref(null), debugMessage = ref("")
const debugTitle = computed(() => debugOptions.value.find(o => o.value === debugMode.value)?.label || "Cliff placement")
let debugTimer = null, debugPoll = null, debugSeq = 0, debugFrame = null
function scheduleDebug(delay = 350) { clearTimeout(debugTimer); debugTimer = setTimeout(askDebug, delay) }
function askDebug() {
  if (!debugOn.value) return
  const v = view.value, box = mm.viewBox(v.lat, v.lon, v.z, w.value, h.value, 0)
  const [west, south, rawEast, north] = box
  const east = rawEast < west ? rawEast + 360 : rawEast
  const seq = ++debugSeq
  clearTimeout(debugPoll)
  debugMessage.value = "Loading placement rules…"
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiDebugMap and beamngEarth_settings.uiDebugMap(${luaStr(debugMode.value)},${south},${west},${north},${east}) or nil`, r => {
    if (seq !== debugSeq) return
    if (!r?.id) { debugMessage.value = r?.error || "Connect companion server for debug overlays."; scheduleDebug(5000); return }
    let tries = 0
    const pollD = () => engineLua(`beamngEarth_settings.uiDebugMapResult(${r.id})`, result => {
      if (seq !== debugSeq) return
      if (!result) {
        if (++tries < 50) debugPoll = setTimeout(pollD, 100)
        else { debugMessage.value = "No response. Retrying…"; scheduleDebug(5000) }
        return
      }
      debugMessage.value = result.error || result.note || ""
      if (!result.error) {
        debugData.value = result
        if (result.layers?.length) debugOptions.value = result.layers.map(o => ({ label: o.label, value: o.id }))
      }
      scheduleDebug(5000)
    })
    debugPoll = setTimeout(pollD, 50)
  })
}
function drawDebug() {
  debugFrame = null
  const ctx2d = debugEl.value?.getContext("2d")
  if (!ctx2d) return
  ctx2d.clearRect(0, 0, w.value, h.value)
  if (!debugOn.value || !debugData.value) return
  paintDebugFeatures(ctx2d, debugData.value, {
    screen, width: w.value, world: 256 * Math.pow(2, view.value.z),
    alpha: ["cliff_generated", "cliff_rocks"].includes(debugMode.value) ? 0.68 : 0.28,
  })
}
function queueDebugDraw() { if (debugFrame === null) debugFrame = requestAnimationFrame(drawDebug) }
watch([view, w, h], () => { if (debugOn.value) { scheduleDebug(); nextTick(queueDebugDraw) } })
watch([debugData, debugOn], () => nextTick(queueDebugDraw))
watch([debugOn, debugMode], () => {
  debugSeq++; clearTimeout(debugTimer); clearTimeout(debugPoll)
  debugData.value = null; debugMessage.value = ""
  if (debugOn.value) scheduleDebug(0)
})
onUnmounted(() => {
  debugSeq++; clearTimeout(debugTimer); clearTimeout(debugPoll)
  if (debugFrame !== null) cancelAnimationFrame(debugFrame)
})

function cycleCache(dir) {
  const list = ["off", "world", "elevation"]
  const cur = Math.max(0, list.indexOf(cacheLayer.value))
  const next = list[(cur + (dir < 0 ? -1 : 1) + list.length) % list.length]
  setCacheLayer(next)
  showToast(next === "off" ? "Cache overlay off" : `Cache: ${mm.CACHE_MODE_NAMES[next]}`)
}

const CACHE_ALPHA = 0.45, CACHE_ALPHA_PARTIAL = 0.2
const cacheCss = (rgb, a) => `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${a})`
const cacheLegendRows = computed(() => {
  const mode = cacheMode.value
  const detail = mode === "elevation" || mode === "imagery"
  const rows = mm.cacheLegend(mode).map(c => ({ ...c, css: cacheCss(c.rgb, CACHE_ALPHA + 0.2), note: "" }))
  if (detail) {
    const f = m => mm.fmtRes(m, metricUnits.value)
    for (let i = 0; i < rows.length; i++) {
      const lo = i + 1 < rows.length ? rows[i + 1].max : 0
      rows[i].note = rows[i].max === Infinity ? `(over ${f(lo)})` : lo ? `(${f(lo)} - ${f(rows[i].max)})` : `(under ${f(rows[i].max)})`
    }
    rows.reverse()
  }
  return rows
})

function drawCache() {
  const cv = cacheEl.value
  if (!cv) return
  const ctx2d = cv.getContext("2d")
  if (!ctx2d) return
  ctx2d.clearRect(0, 0, cv.width, cv.height)
  const g = cacheGrid.value
  if (!cacheOn.value || !g || !g.cells || g.cells.length < g.w * g.h) return
  const v = view.value, W = w.value, H = h.value
  const c = mm.project(v.lat, v.lon, v.z)
  const s = mm.TILE * Math.pow(2, v.z - g.z)
  const left0 = W / 2 - c.x, top0 = H / 2 - c.y
  for (let j = 0; j < g.h; j++) {
    const y = g.y0 + j
    const ya = Math.round(top0 + y * s), yb = Math.round(top0 + (y + 1) * s)
    if (yb < 0 || ya > H) continue
    const lat = mm.unproject(0, (y + 0.5) * mm.TILE, g.z).lat
    for (let i = 0; i < g.w; i++) {
      const lv = g.cells[j * g.w + i]
      if (!lv) continue
      const x = g.x0 + i
      const xa = Math.round(left0 + x * s), xb = Math.round(left0 + (x + 1) * s)
      if (xb < 0 || xa > W) continue
      const k = mm.cacheClass(g.mode, lv, lat)
      if (!k) continue
      ctx2d.fillStyle = cacheCss(k.rgb, k.partial ? CACHE_ALPHA_PARTIAL : CACHE_ALPHA)
      ctx2d.fillRect(xa, ya, Math.max(1, xb - xa), Math.max(1, yb - ya))
    }
  }
}
let cacheFrame = 0
watch([cacheGrid, view, w, h, cacheOn], () => {
  if (!cacheFrame) cacheFrame = nextFrame(() => { cacheFrame = 0; drawCache() }) || 1
})

// ---- saved areas (server areas.py; settings.uiArea*) -------------------------------------
const selecting = ref(false), boxStart = ref(null), boxEnd = ref(null), areaAsk = ref(null)
const areaName = ref(""), areas = ref({ areas: [] }), areaMsg = ref(""), areaMsgError = ref(false), confirmAreaId = ref(null)
let areaSeq = 0, areaTimer = null, confirmAreaTimer = null
const areaList = computed(() => toArray(areas.value && areas.value.areas))
function areaLive(seq) { return seq === areaSeq && !!areaAsk.value }
const selectHint = computed(() => (areaAsk.value ? "X: pre-cache · B: cancel"
  : padMode.value ? (boxStart.value ? "A: other corner · B: cancel" : "A: first corner · B: cancel")
    : "Drag a box over the area to pre-cache · Esc: cancel"))

function toggleSelect() {
  if (selecting.value) { cancelSelect(); return }
  if (playersPanel.value) closePlayers()
  if (followingPlayer()) follow.value = false
  selecting.value = true; boxStart.value = boxEnd.value = null; areaAsk.value = null
}
function cancelSelect() { selecting.value = false; boxStart.value = boxEnd.value = null; areaAsk.value = null; areaSeq++ }
function llAt(ev) { const p = localXY(ev); const v = view.value; return mm.fromScreen(p.x, p.y, v.lat, v.lon, v.z, w.value, h.value) }
function startBox(ev) {
  selecting.value = true; areaAsk.value = null
  boxStart.value = llAt(ev); boxEnd.value = boxStart.value
  const move = e => { boxEnd.value = llAt(e) }
  const up = e => {
    window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); window.removeEventListener("pointercancel", up)
    boxEnd.value = llAt(e); askArea()
  }
  window.addEventListener("pointermove", move); window.addEventListener("pointerup", up); window.addEventListener("pointercancel", up)
}
const pickedBox = computed(() => {
  const a = boxStart.value, b = boxEnd.value
  if (!a || !b) return null
  return { s: Math.min(a.lat, b.lat), n: Math.max(a.lat, b.lat), w: Math.min(a.lon, b.lon), e: Math.max(a.lon, b.lon) }
})
function rectOf(b) {
  const p0 = screen(b.n, b.w), p1 = screen(b.s, b.e)
  return { x: Math.min(p0.x, p1.x), y: Math.min(p0.y, p1.y), w: Math.abs(p1.x - p0.x), h: Math.abs(p1.y - p0.y) }
}
const selectRect = computed(() => { view.value; w.value; h.value; return selecting.value && pickedBox.value ? rectOf(pickedBox.value) : null })
const areaRects = computed(() => {
  view.value; w.value; h.value
  if (!(panelOpen.value || cacheOn.value || selecting.value)) return []
  return areaList.value.filter(a => !a.route).map(a => ({ id: a.id, name: a.name, cls: a.state, ...rectOf(a) }))
    .filter(r => r.x < w.value && r.y < h.value && r.x + r.w > 0 && r.y + r.h > 0)
})
const areaRoutes = computed(() => {
  view.value; w.value; h.value
  if (!(panelOpen.value || cacheOn.value)) return []
  return areaList.value.filter(a => a.route).map(a => {
    const pts = toArray(a.route).map(p => toArray(p))
    if (pts.length < 2) return null
    const lat = Number(pts[0][0]), lon = Number(pts[0][1])
    const p0 = screen(lat, lon), p1 = screen(lat + (Number(a.half) || 800) / 111195, lon)
    return { id: a.id, cls: a.state, px: Math.max(3, 2 * Math.abs(p1.y - p0.y)),
      points: pts.map(p => { const q = screen(Number(p[0]), Number(p[1])); return `${q.x.toFixed(1)},${q.y.toFixed(1)}` }).join(" ") }
  }).filter(Boolean)
})
const ROUTE_WIDTHS = [
  { m: 402, mi: "¼ mi", km: "0.4 km" }, { m: 805, mi: "½ mi", km: "0.8 km" },
  { m: 1609, mi: "1 mi", km: "1.6 km" }, { m: 3219, mi: "2 mi", km: "3.2 km" },
]
const routeHalf = ref(805), areaWorld = ref(false)
const areaFast = ref(stored("beamngEarthAreaFast", "0") === "1")
watch(areaFast, on => store("beamngEarthAreaFast", on ? "1" : "0"))
const fastArea = computed(() => {
  const id = areas.value && areas.value.fast
  return id ? toArray(areas.value.areas).find(a => a.id === id) || null : null
})
const areaMode = () => (areaWorld.value ? "world" : "data")
function setAreaWorld(on) {
  areaWorld.value = !!on
  const a = areaAsk.value
  if (!a) return
  if (a.route) askRoute(a.half); else askArea(a.box)
}
function askRoute(half) {
  routeHalf.value = half
  const seq = ++areaSeq
  areaAsk.value = { route: true, half, plan: null, error: "" }
  areaName.value = state.value.gps && state.value.gps.name ? String(state.value.gps.name).slice(0, 60) : ""
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiRoutePlan and beamngEarth_settings.uiRoutePlan(${half}, ${luaStr(areaMode())}) or nil`, r => {
    if (!areaLive(seq)) return
    if (!r || r.error || !r.id) { areaAsk.value = { ...areaAsk.value, error: (r && r.error) || "BeamNG.Earth not loaded" }; return }
    areaAsk.value = { ...areaAsk.value, gpsRev: r.gpsRev }
    let tries = 0
    const pollA = () => {
      if (!areaLive(seq)) return
      engineLua(`beamngEarth_settings and beamngEarth_settings.uiAreaPlanResult(${r.id}) or nil`, res => {
        if (!areaLive(seq)) return
        if (!res) { if (++tries < 200) setTimeout(pollA, 150); else areaAsk.value = { ...areaAsk.value, error: "No answer from server" }; return }
        areaAsk.value = { ...areaAsk.value, plan: res, error: res.ok ? "" : String(res.error || "Not possible") }
      })
    }
    setTimeout(pollA, 100)
  })
}
function askArea(again) {
  const b = again || pickedBox.value
  if (!b) return
  const rect = rectOf(b)
  if (!again && (rect.w < 6 || rect.h < 6)) { boxStart.value = boxEnd.value = null; return }
  const seq = ++areaSeq
  areaAsk.value = { box: b, plan: null, error: "" }
  if (!again) areaName.value = ""
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiAreaPlan and beamngEarth_settings.uiAreaPlan(${b.s}, ${b.w}, ${b.n}, ${b.e}, ${luaStr(areaMode())}) or nil`, r => {
    if (!areaLive(seq)) return
    if (!r || r.error || !r.id) { areaAsk.value = { ...areaAsk.value, error: (r && r.error) || "BeamNG.Earth not loaded" }; return }
    let tries = 0
    const pollA = () => {
      if (!areaLive(seq)) return
      engineLua(`beamngEarth_settings and beamngEarth_settings.uiAreaPlanResult(${r.id}) or nil`, res => {
        if (!areaLive(seq)) return
        if (!res) { if (++tries < 100) setTimeout(pollA, 150); else areaAsk.value = { ...areaAsk.value, error: "No answer from server" }; return }
        areaAsk.value = { ...areaAsk.value, plan: res, error: res.ok ? "" : String(res.error || "Not possible") }
      })
    }
    setTimeout(pollA, 100)
  })
}
const areaHosts = computed(() => {
  const p = areaAsk.value && areaAsk.value.plan
  return p ? toArray(p.hosts).map(hst => toArray(hst)).slice(0, 5) : []
})
function confirmArea() {
  const a = areaAsk.value
  if (!a || !a.plan || !a.plan.ok || a.busy) return
  const seq = areaSeq
  areaAsk.value = { ...a, busy: true }
  const b = a.box
  const call = a.route
    ? `beamngEarth_settings.uiRouteAdd and beamngEarth_settings.uiRouteAdd(${a.half}, ${luaStr(areaName.value)}, ${luaStr(areaMode())}, ${areaFast.value ? "true" : "false"}, ${Number.isInteger(a.plan.routeVer) ? a.plan.routeVer : "nil"}, ${Number.isInteger(a.gpsRev) ? a.gpsRev : "nil"})`
    : `beamngEarth_settings.uiAreaAdd and beamngEarth_settings.uiAreaAdd(${b.s}, ${b.w}, ${b.n}, ${b.e}, ${luaStr(areaName.value)}, ${luaStr(areaMode())}, ${areaFast.value ? "true" : "false"})`
  engineLua(`beamngEarth_settings and ${call} or nil`, r => {
    if (!areaLive(seq)) return
    if (r && r.stale && a.route) { askRoute(a.half); return }
    if (!r || r.error) { areaAsk.value = { ...a, busy: false, error: (r && r.error) || "BeamNG.Earth not loaded" }; return }
    let tries = 0
    const pollA = () => {
      if (!areaLive(seq)) return
      engineLua(`beamngEarth_settings and beamngEarth_settings.uiAreaResult(${r.id}) or nil`, res => {
        if (!areaLive(seq)) return
        if (!res) { if (++tries < 60) setTimeout(pollA, 150); else areaAsk.value = { ...a, busy: false, error: "No answer from server" }; return }
        if (!res.ok && res.stale && a.route) { askRoute(a.half); return }
        if (!res.ok) { areaAsk.value = { ...a, busy: false, error: String(res.error || "Not saved") }; return }
        cancelSelect(); panelOpen.value = true
        areaMsg.value = areaFast.value ? "Fast pre-cache: the game is paused until it is done"
          : a.route ? "Downloading along the route in the background" : "Downloading the area in the background"
        areaMsgError.value = false; pollAreas()
      })
    }
    setTimeout(pollA, 100)
  })
}
function areaCmd(a, op) {
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiAreaCmd and beamngEarth_settings.uiAreaCmd(${luaStr(a.id)}, ${luaStr(op)}) or nil`, r => {
    if (!r || r.error) { areaMsg.value = (r && r.error) || "BeamNG.Earth not loaded"; areaMsgError.value = true; return }
    setTimeout(pollAreas, 200)
  })
}
function deleteArea(a) {
  clearTimeout(confirmAreaTimer)
  if (confirmAreaId.value !== a.id) { confirmAreaId.value = a.id; confirmAreaTimer = setTimeout(() => { confirmAreaId.value = null }, 4000); return }
  confirmAreaId.value = null; areaCmd(a, "delete")
}
function showArea(a) {
  follow.value = false
  const lat = (Number(a.s) + Number(a.n)) / 2, lon = (Number(a.w) + Number(a.e)) / 2
  const span = Math.max(1e-6, (Number(a.e) - Number(a.w)) / 360)
  const z = Math.max(mm.MIN_Z, Math.min(15, Math.log2(w.value * 0.5 / (mm.TILE * span))))
  flyTo(lat, lon, z, 380)
}
function pollAreas() {
  engineLua("beamngEarth_settings and beamngEarth_settings.uiAreas and beamngEarth_settings.uiAreas() or nil", r => { if (r) areas.value = r })
}
function areaPct(a) { return a.total ? Math.min(100, Math.round(100 * a.done / a.total)) : (a.state === "done" ? 100 : 0) }
function areaStateText(a) {
  const pct = `${areaPct(a)}%`
  const what = { queued: "queued", checking: "checking", running: "downloading", paused: "paused", waiting: "waiting", done: "ready" }[a.state] || a.state
  return a.msg ? `${pct} · ${what}: ${a.msg}` : `${pct} · ${what}`
}
areaTimer = setInterval(() => { if (panelOpen.value || cacheOn.value || selecting.value || fastArea.value) pollAreas() }, 2000)
pollAreas()
onUnmounted(() => { clearInterval(areaTimer); clearTimeout(confirmAreaTimer); areaSeq++ })

const metricUnits = computed(() => mapSettings.value.units !== "imperial")
function fmtArea(km2) {
  const m = metricUnits.value, v = m ? km2 : km2 / 2.58999
  return `${v < 10 ? v.toFixed(1) : Math.round(v).toLocaleString()} ${m ? "km²" : "sq mi"}`
}
function fmtBytes(b) { return b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(b / 1e6))} MB` }
function fmtEta(p) {
  if (p.days > 1) return `~${Math.ceil(p.days)} days`
  const s = p.seconds || 0
  return s < 3600 ? `~${Math.max(1, Math.round(s / 60))} min` : `~${Math.round(s / 3600)} h`
}

// ---- Places panel ------------------------------------------------------------------------
const PANEL_KEY = "beamngEarth.map.placesOpen"
const panelOpen = ref((() => { try { return localStorage.getItem(PANEL_KEY) === "1" } catch (e) { return false } })())
watch(panelOpen, on => { try { localStorage.setItem(PANEL_KEY, on ? "1" : "0") } catch (e) {} })
const newName = ref(""), coordText = ref(""), renameText = ref("")
const renamingId = ref(null), confirmDeleteId = ref(null)
const placesMsg = ref(""), placesMsgError = ref(false)
let confirmTimer = null

function toArray(v) { return mm.luaList(v) }
const placeList = computed(() => toArray(state.value.places))
const recentList = computed(() => toArray(state.value.recent))
function luaStr(v) { return '"' + String(v).replace(/[\x00-\x1f\x7f]/g, " ").replace(/\\/g, "\\\\").replace(/"/g, '\\"') + '"' }
function luaNum(v) { const n = Number(v); return Number.isFinite(n) ? String(n) : "nil" }
function recentDetail(r) { const p = []; if (r.name) p.push(r.text); if (r.kind === "start") p.push("start"); return p.join(" · ") }
function placesCall(script, okText, onOk) {
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiPlaces and beamngEarth_settings.${script} or nil`, res => {
    if (!res) { placesMsg.value = "BeamNG.Earth not loaded"; placesMsgError.value = true; return }
    state.value = { ...state.value, places: toArray(res.places), recent: toArray(res.recent), cannotGo: res.cannotGo }
    if (res.ok === false && res.error) { placesMsg.value = res.error; placesMsgError.value = true }
    else if (okText !== undefined) { placesMsg.value = okText; placesMsgError.value = false }
    if (res.ok && onOk) onOk()
  })
}
function showOnMap(p) {
  if (p.lat == null || p.lon == null) return
  follow.value = false
  flyTo(Number(p.lat), Number(p.lon), Math.max(view.value.z, 14), 380)
}
function wentThere() { follow.value = true; if (!embedded) close() }
function saveHere() { placesCall(`uiPlaceAddHere(${luaStr(newName.value)})`, "Saved", () => { newName.value = "" }) }
function goText() { if (coordText.value.trim()) placesCall(`uiPlaceGoText(${luaStr(coordText.value)})`, `Going…`, wentThere) }
function saveText() { if (coordText.value.trim()) placesCall(`uiPlaceAdd(${luaStr(newName.value)}, ${luaStr(coordText.value)})`, "Saved", () => { newName.value = ""; coordText.value = "" }) }
function goPlace(p) { placesCall(`uiPlaceGo(${luaNum(p.id)})`, `Going to ${p.name}`, wentThere) }
function startRename(p) { renamingId.value = p.id; renameText.value = p.name; confirmDeleteId.value = null }
function commitRename(p) { placesCall(`uiPlaceRename(${luaNum(p.id)}, ${luaStr(renameText.value)})`, "Renamed", () => { renamingId.value = null }) }
function deletePlace(p) {
  if (confirmTimer) clearTimeout(confirmTimer); confirmTimer = null
  if (confirmDeleteId.value !== p.id) { confirmDeleteId.value = p.id; confirmTimer = setTimeout(() => { confirmDeleteId.value = null }, 4000); return }
  confirmDeleteId.value = null; placesCall(`uiPlaceDelete(${luaNum(p.id)})`, `Deleted ${p.name}`)
}
function goRecent(r) { placesCall(`uiPlaceGoRecent(${luaNum(r.index)}, ${luaNum(r.lat)}, ${luaNum(r.lon)})`, `Going…`, wentThere) }
function saveRecent(r) { placesCall(`uiPlaceAdd(${luaStr(r.name || "")}, ${luaStr(`${Number(r.lat).toFixed(6)}, ${Number(r.lon).toFixed(6)}`)})`, "Saved") }

// ---- Context Menu & GPS Route ------------------------------------------------------------
const ctx = ref(null)
function onContext(ev) {
  const p = localXY(ev), v = currentView()
  const ll = mm.fromScreen(p.x, p.y, v.lat, v.lon, v.z, w.value, h.value)
  ctx.value = { x: Math.min(p.x, w.value - 200), y: Math.min(p.y, h.value - 260), lat: ll.lat, lon: ll.lon }
}
function closeCtx() { ctx.value = null }
function open3d() { engineLua("if beamngEarth_settings and beamngEarth_settings.uiOpen3d then beamngEarth_settings.uiOpen3d() end") }
function ctxTeleport() { if (!ctx.value || state.value.cannotGo) return; const c = ctx.value; closeCtx(); teleportNow(c.lat, c.lon, "") }
function ctxSave() { if (!ctx.value) return; const c = ctx.value; closeCtx(); placesCall(`uiPlaceAdd("", ${luaStr(`${c.lat.toFixed(6)}, ${c.lon.toFixed(6)}`)})`, "Saved", () => showToast("Place saved")) }
const toast = ref("")
let toastTimer = null
function showToast(msg) { toast.value = msg; clearTimeout(toastTimer); toastTimer = setTimeout(() => { toast.value = "" }, 1700) }
function copyText(text) {
  if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(() => showToast("Copied"), () => copyFallback(text))
  else copyFallback(text)
}
function copyFallback(text) {
  try {
    const ta = document.createElement("textarea"); ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0"
    document.body.appendChild(ta); ta.select(); document.execCommand("copy"); document.body.removeChild(ta); showToast("Copied")
  } catch (e) { showToast("Copy failed") }
}
function ctxCopy() { if (!ctx.value) return; const c = ctx.value; closeCtx(); copyText(`${c.lat.toFixed(6)}, ${c.lon.toFixed(6)}`) }
function ctxGps() { if (!ctx.value) return; const c = ctx.value; closeCtx(); setGps(c.lat, c.lon, "") }
function ctxStop() { if (!ctx.value) return; const c = ctx.value; closeCtx(); addStopAt(c.lat, c.lon, "") }

const stops = computed(() => st.toStops(state.value.gps && state.value.gps.waypoints))
const stopRows = computed(() => {
  const g = state.value.gps
  return g && stops.value.length ? st.legRows(g.legs, stops.value.length, g.remaining, g.eta, g.queue) : null
})
const stopMarkers = computed(() => {
  view.value; w.value; h.value
  return stops.value.map((s, i) => { const p = screen(s.lat, s.lon); return { n: i + 1, name: s.name, sx: p.x, sy: p.y } })
    .filter(m => onScreen({ x: m.sx, y: m.sy }))
})
function sendGps(points, gps, then) {
  const call = st.routeCall(points, st.currentRev(state.value))
  if (!call) { showToast(points.every(p => p && Number.isFinite(p.lat)) ? "GPS not ready yet" : "Invalid point"); poll(); return }
  gpsWrites++
  engineLua(call, r => {
    if (!r || !r.ok) { showToast((r && r.error) || "Could not update route"); if (r && r.stale) poll(); return }
    state.value = { ...state.value, gpsRev: r.rev, gps: gps && { ...gps, stopsRev: r.rev } }
    routePts.value = []; routeVersion = 0
    if (then) then()
  })
}
function sendRoute(list, dest, then) {
  sendGps(st.routePoints(list, dest), { ...(state.value.gps || {}), lat: dest.lat, lon: dest.lon, name: dest.name,
    waypoints: list, legs: null, remaining: null, eta: null, planning: true }, then)
}
function addStopAt(lat, lon, name) {
  const g = state.value.gps
  const r = st.addStop(stops.value, { lat, lon: mm.wrapLon(lon), name }, g)
  if (r.error) { showToast(r.error); return }
  sendRoute(r.stops, { lat: g.lat, lon: g.lon, name: g.name || "" }, () => showToast(`Waypoint ${r.stops.length} added`))
}
function gpsDest() { const g = state.value.gps; return { lat: g.lat, lon: g.lon, name: g.name || "" } }
function removeStopAt(i) { if (state.value.gps) sendRoute(st.removeStop(stops.value, i), gpsDest()) }
function moveStopAt(i, dir) { if (state.value.gps) sendRoute(st.moveStop(stops.value, i, dir), gpsDest()) }
function clearStops() { if (state.value.gps) sendRoute([], gpsDest()) }
function setGps(lat, lon, name, then, plain) {
  if (!plain && stops.value.length) {
    const c = st.checkDest(stops.value, { lat, lon })
    if (c.error) return showToast(c.error)
    return sendRoute(stops.value, { lat, lon, name: name || "" }, then)
  }
  const p = st.place(lat, lon, name)
  sendGps([p], { lat: p.lat, lon: p.lon, name, planning: true }, then)
}
function setAutodrive(on) {
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiGpsAutodrive(${on ? "true" : "false"}) or nil`, r => {
    if (!r || !r.ok) return
    state.value = { ...state.value, gps: state.value.gps && { ...state.value.gps, autodrive: r.autodrive } }
    if (r.autodrive && !embedded) close()
  })
}
function toggleAvoidHighways() {
  const on = !state.value.gps.avoidHighways
  engineLua(`beamngEarth_settings.uiSet('routeAvoidHighways', ${on})`)
  state.value.gps.avoidHighways = on
}
function clearGps() { closeCtx(); sendGps([], null) }

// ---- Route Polyline, Chevrons & TBT Banner Helpers ---------------------------------------
const routePts = ref([]), routeElev = ref([])
let routeVersion = 0
watch(() => state.value.gps && state.value.gps.routeVersion, v => {
  if (!v) { routePts.value = []; routeElev.value = []; routeVersion = 0; return }
  if (v === routeVersion) return
  engineLua("beamngEarth_settings and beamngEarth_settings.uiGpsRoute and beamngEarth_settings.uiGpsRoute() or nil", r => {
    if (!r || !r.points) return
    routeVersion = r.version
    const pair = p => (Array.isArray(p) ? [Number(p[0]), Number(p[1])] : [Number(p["1"]), Number(p["2"])])
    routePts.value = toArray(r.points).map(pair).filter(p => isFinite(p[0]) && isFinite(p[1]))
    routeElev.value = toArray(r.elev || []).map(pair).filter(p => isFinite(p[0]) && isFinite(p[1]))
  })
})
watch(() => state.value.gps, g => { if (!g) { routePts.value = []; routeElev.value = []; routeVersion = 0 } })

const ELEV_W = 220, ELEV_H = 42, ELEV_MIN_SPAN_M = 30
const elevStats = computed(() => {
  const pts = routeElev.value
  if (pts.length < 2) return null
  const total = pts[pts.length - 1][0]
  if (!(total > 0)) return null
  let minE = Infinity, maxE = -Infinity, up = 0, down = 0
  for (let i = 0; i < pts.length; i++) {
    const e = pts[i][1]
    if (e < minE) minE = e; if (e > maxE) maxE = e
    if (i > 0) { const d = e - pts[i - 1][1]; if (d > 0) up += d; else down -= d }
  }
  const span = Math.max(ELEV_MIN_SPAN_M, maxE - minE), lo = (minE + maxE) / 2 - span / 2
  const xs = d => (d / total) * ELEV_W, ys = e => ELEV_H - ((e - lo) / span) * ELEV_H
  const line = pts.map(p => `${xs(p[0]).toFixed(1)},${ys(p[1]).toFixed(1)}`).join(" ")
  const remaining = state.value.gps && state.value.gps.remaining
  const frac = remaining != null ? Math.max(0, Math.min(1, 1 - remaining / total)) : 0
  const ticks = st.stopTicks(state.value.gps && state.value.gps.legs, total).map(d => xs(d).toFixed(1))
  return { line, area: `0,${ELEV_H} ${line} ${ELEV_W},${ELEV_H}`, minE, maxE, up, down, markerX: xs(frac * total), ticks }
})

const routeSplit = computed(() => {
  const g = state.value.gps
  return Math.max(0, Math.min(routePts.value.length - 1, (g && g.progress ? g.progress : 1) - 1))
})
const routeAheadScreenPts = computed(() => {
  view.value; w.value; h.value
  const pts = routePts.value.slice(routeSplit.value)
  if (pts.length < 2) return []
  return pts.map(p => screen(p[0], p[1]))
})
const routeAhead = computed(() => routeAheadScreenPts.value.map(p => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" "))
const routeDone = computed(() => {
  view.value; w.value; h.value
  const pts = routePts.value.slice(0, routeSplit.value + 2)
  if (pts.length < 2) return ""
  return pts.map(p => { const s = screen(p[0], p[1]); return `${s.x.toFixed(1)},${s.y.toFixed(1)}` }).join(" ")
})
const routeChevronList = computed(() => (mapSettings.value.routeChevrons ? mb.routeChevrons(routeAheadScreenPts.value, 60, 48) : []))
const routeOriginScreen = computed(() => {
  view.value; w.value; h.value
  if (routePts.value.length < 2) return null
  const p = screen(routePts.value[0][0], routePts.value[0][1])
  return onScreen(p) ? p : null
})

function fmtDur(s) {
  const m = Math.round(s / 60)
  return m < 60 ? `${Math.max(1, m)} min` : `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`
}
function fmtArrivalClock(sec) {
  const d = new Date(Date.now() + Math.max(0, Number(sec) || 0) * 1000)
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`
}

const tbtManeuver = computed(() => (navLive.value && navLive.value.active && navLive.value.maneuver) || "straight")
const tbtTurnDist = computed(() => {
  if (navLive.value && navLive.value.active && navLive.value.distToTurnM != null) return fmtDist(navLive.value.distToTurnM)
  if (state.value.gps && state.value.gps.remaining != null) return fmtDist(state.value.gps.remaining)
  return "Route"
})
const tbtStreetTitle = computed(() => {
  if (navLive.value && navLive.value.active && navLive.value.streetName) return navLive.value.streetName
  const g = state.value.gps
  return (g && (g.name || fmtLatLon(g.lat, g.lon))) || "Continue on route"
})
function maneuverSvgPath(kind) {
  switch (kind) {
    case "turn_left": return '<path d="M16 20V11a3 3 0 0 0-3-3H6"/><polyline points="10 4 6 8 10 12"/>'
    case "turn_right": return '<path d="M8 20V11a3 3 0 0 1 3-3h7"/><polyline points="14 4 18 8 14 12"/>'
    case "slight_left": return '<path d="M15 20v-5.5a3 3 0 0 0-.88-2.12L8 6"/><polyline points="13 6 8 6 8 11"/>'
    case "slight_right": return '<path d="M9 20v-5.5a3 3 0 0 1 .88-2.12L16 6"/><polyline points="11 6 16 6 16 11"/>'
    case "sharp_left": return '<path d="M17 20V7a2 2 0 0 0-3.41-1.41L6 13.5"/><polyline points="6 8.5 6 13.5 11 13.5"/>'
    case "sharp_right": return '<path d="M7 20V7a2 2 0 0 1 3.41-1.41L18 13.5"/><polyline points="18 8.5 18 13.5 13 13.5"/>'
    case "uturn": return '<path d="M16 20V9a4 4 0 0 0-8 0v8"/><polyline points="4 13 8 17 12 13"/>'
    case "exit_right": return '<path d="M8 20V5" opacity="0.45"/><path d="M8 15c0-3 2-5 6-7.5L18 5"/><polyline points="13.5 4.5 18 5 17.5 9.5"/>'
    case "exit_left": return '<path d="M16 20V5" opacity="0.45"/><path d="M16 15c0-3-2-5-6-7.5L6 5"/><polyline points="10.5 4.5 6 5 6.5 9.5"/>'
    case "roundabout": return '<circle cx="12" cy="11" r="4"/><path d="M12 20v-5"/><path d="M15 8.5L19 5"/><polyline points="15 5 19 5 19 9"/>'
    case "arrive": return '<path d="M12 21s-6-5.2-6-10a6 6 0 1 1 12 0c0 4.8-6 10-6 10z"/><circle cx="12" cy="11" r="2.2" fill="currentColor" stroke="none"/>'
    default: return '<path d="M12 20V5"/><polyline points="7 10 12 5 17 10"/>'
  }
}

const gpsScreen = computed(() => { const g = state.value.gps; return g ? screen(g.lat, g.lon) : null })
const radioPlaying = computed(() => !!(state.value.radio && state.value.radio.playing))
const activeTransport = computed(() => (state.value.transport && state.value.transport.active) || null)
const transportStops = computed(() => activeTransport.value ? toArray(activeTransport.value.stops) : [])
const transportMarkers = computed(() => {
  view.value; w.value; h.value
  const act = activeTransport.value
  if (!act) return []
  return transportStops.value.map((s, idx) => {
    const p = screen(s.lat, s.lon), num = idx + 1
    return { ...s, index: num, sx: p.x, sy: p.y, done: num < act.stopIndex, current: num === act.stopIndex }
  }).filter(m => onScreen({ x: m.sx, y: m.sy }))
})
const transportPolyline = computed(() => {
  view.value; w.value; h.value
  const act = activeTransport.value
  if (!act || !transportStops.value.length) return ""
  const pts = []
  if (state.value.player) pts.push(screen(state.value.player.lat, state.value.player.lon))
  for (let i = Math.max(0, (act.stopIndex || 1) - 1); i < transportStops.value.length; i++) pts.push(screen(transportStops.value[i].lat, transportStops.value[i].lon))
  return pts.length >= 2 ? pts.map(p => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ") : ""
})
function focusTransportStop(s) {
  if (!s) return
  follow.value = false
  flyTo(s.lat, s.lon, Math.max(view.value.z, 14.5), 360)
}

// ---- search --------------------------------------------------------------------------------
function allPlaces() {
  return mm.searchList(state.value.places, state.value.recent)
}

function goTo(lat, lon, name) {
  follow.value = false
  view.value = { lat, lon, z: Math.max(view.value.z, 13) }
  askTeleport(lat, lon, name)
}

const MAP_WAIT_TRIES = 100
const searching = ref(false), searchWide = ref(false), categoriesOpen = ref(false)
const searchFocused = ref(false)
const searchPicked = ref(false)
const searchToolsVisible = computed(() => (searchFocused.value || !!query.value.trim()) && !searchPicked.value)
const searchPanelVisible = computed(() => searchToolsVisible.value || !!results.value.length || searching.value || !!searchMsg.value)
function searchFocusOut(event) {
  if (!event.currentTarget.contains(event.relatedTarget)) {
    searchFocused.value = false
    categoriesOpen.value = false
  }
}
const resultsEl = ref(null), hoverIndex = ref(-1)
const displayResults = computed(() => results.value.map(r => sm.present(r, state.value.player)))
const searchPreview = computed(() => {
  const r = results.value[hoverIndex.value >= 0 ? hoverIndex.value : resultIndex.value]
  if (!sm.validPoint(r)) return null
  return { ...sm.previewPosition(screen(r.lat, r.lon), w.value, h.value), result: r }
})
const resultIndex = ref(-1)
let searchTimer = null, searchPollTimer = null, searchSeq = 0, searchDisposed = false
let skipSearchWatch = false
let fullText = ""
const moreFor = ref("")
const LATLON_RE = /^[-+]?\d+(\.\d+)?[°\s]*[NSns]?\s*[,;\s]\s*[-+]?\d+(\.\d+)?/

function typing(on) { engineLua(`if setCEFTyping then setCEFTyping(${on ? "true" : "false"}) end`) }

function localHits(text) {
  return mm.searchPlaces(allPlaces(), text).slice(0, 3).map(r => ({ ...r, saved: true }))
}

function liveSearch(full = false) {
  if (searchDisposed) return
  clearTimeout(searchTimer)
  clearTimeout(searchPollTimer)
  hoverEnd()
  hoverIndex.value = -1
  searchWide.value = full
  const text = query.value.trim()
  searchMsg.value = ""
  resultIndex.value = -1
  fullText = ""
  moreFor.value = ""
  const seq = ++searchSeq
  const local = text ? localHits(text) : []
  if (!full) results.value = local
  if (text.length < 3 || LATLON_RE.test(text)) { searching.value = false; return }
  searching.value = true
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiGeocode(${luaStr(text)}, ${full ? "true" : "false"}) or nil`, r => {
    if (seq !== searchSeq) return
    if (!r || r.error || !r.id) {
      searching.value = false
      searchMsg.value = (r && r.error) || 'Search unavailable. Check the companion server and try again.'
      return
    }
    let tries = 0
    const poll = () => {
      if (seq !== searchSeq) return
      engineLua(`beamngEarth_settings and beamngEarth_settings.uiGeocodeResult(${r.id}) or nil`, res => {
        if (seq !== searchSeq) return
        if (!res) {
          if (++tries < MAP_WAIT_TRIES) searchPollTimer = setTimeout(poll, 150)
          else { searching.value = false; searchMsg.value = "Search timed out. Try again or search another place." }
          return
        }
        searching.value = false
        resultIndex.value = -1
        hoverIndex.value = -1
        hoverEnd()
        const online = toArray(res.results)
        results.value = [...local, ...online]
        if (full) fullText = text
        if (res.error) searchMsg.value = res.text || 'Search unavailable. Try again in a moment.'
        else if (!results.value.length) {
          searchMsg.value = full ? 'No places found. Try another category or add “near <place>”.'
            : 'No matches yet. Press Enter to search categories and addresses.'
        } else if (!full && !results.value[0].sure) {
          moreFor.value = text
        }
      })
    }
    searchPollTimer = setTimeout(poll, 150)
  })
}
watch(query, () => {
  if (skipSearchWatch) { skipSearchWatch = false; return }
  searchPicked.value = false
  searchSeq++
  clearTimeout(searchTimer)
  clearTimeout(searchPollTimer)
  hoverEnd()
  hoverIndex.value = resultIndex.value = -1
  results.value = []
  searching.value = false
  searchMsg.value = moreFor.value = ''
  fullText = ''
  if (query.value.trim()) searchTimer = setTimeout(() => liveSearch(false), 300)
})

function dismissSearch() {
  categoriesOpen.value = false
  searchSeq++
  clearTimeout(searchTimer)
  clearTimeout(searchPollTimer)
  hoverEnd()
  results.value = []
  resultIndex.value = hoverIndex.value = -1
  searching.value = false
  searchMsg.value = moreFor.value = ''
  fullText = ''
}
function clearSearch() { dismissSearch(); searchPicked.value = false; query.value = '' }

async function searchCategory(category) {
  if (query.value !== category.query) {
    skipSearchWatch = true
    query.value = category.query
    await nextTick()
  }
  categoriesOpen.value = false
  if (searchDisposed) return
  liveSearch(true)
}

function selectResult(i) {
  resultIndex.value = i
  previewResult(i)
}
function previewResult(i) {
  hoverIndex.value = i
  hoverPreload(results.value[i])
}
function leaveResult() { hoverIndex.value = -1; hoverEnd() }

onUnmounted(() => {
  searchDisposed = true
  searchSeq++
  clearTimeout(searchTimer)
  clearTimeout(searchPollTimer)
  hoverEnd()
})

function moveResult(d) {
  const n = results.value.length
  if (!n) return
  resultIndex.value = sm.moveIndex(resultIndex.value, d, n)
  hoverIndex.value = -1
  hoverPreload(results.value[resultIndex.value])
  nextTick(() => {
    const el = resultsEl.value && resultsEl.value.querySelector(`[data-result-index="${resultIndex.value}"]`)
    if (el && el.scrollIntoView) el.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    if (el && document.activeElement !== searchEl.value && el.focus) el.focus({ preventScroll: true })
  })
}

const PRELOAD_HOVER_MS = 600
let hoverTimer = null
function hoverPreload(p) {
  clearTimeout(hoverTimer)
  hoverTimer = null
  if (!p || !Number.isFinite(Number(p.lat)) || !Number.isFinite(Number(p.lon))) return
  hoverTimer = setTimeout(() => {
    hoverTimer = null
    engineLua(`if beamngEarth_settings and beamngEarth_settings.uiMapPreload then beamngEarth_settings.uiMapPreload(${Number(p.lat)}, ${Number(mm.wrapLon(p.lon))}, true) end`)
  }, PRELOAD_HOVER_MS)
}
function hoverEnd() { clearTimeout(hoverTimer); hoverTimer = null }

function onSearch() {
  const text = query.value.trim()
  if (searching.value && searchWide.value) return
  if (!text) { results.value = []; return }
  const seq = searchSeq
  if (results.value.length && (resultIndex.value >= 0 || fullText === text || results.value[0].sure)) {
    pickResult(results.value[Math.max(0, resultIndex.value)])
    return
  }
  if (text.length >= 3 && !LATLON_RE.test(text) && fullText !== text) {
    clearTimeout(searchTimer)
    engineLua(`beamngEarth_settings and beamngEarth_settings.uiMapParse(${luaStr(text)}) or nil`, r => {
      if (seq !== searchSeq || searchDisposed) return
      if (r && typeof r.lat === "number") goTo(r.lat, r.lon, "")
      else liveSearch(true)
    })
    return
  }
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiMapParse(${luaStr(text)}) or nil`, r => {
    if (seq !== searchSeq || searchDisposed) return
    if (r && typeof r.lat === "number") goTo(r.lat, r.lon, "")
    else if (!searching.value) searchMsg.value = "Nothing found (try more of the address, or a latitude, longitude)"
  })
}

function pickResult(r, asStop) {
  searchSeq++
  clearTimeout(searchTimer)
  clearTimeout(searchPollTimer)
  hoverEnd()
  hoverIndex.value = resultIndex.value = -1
  results.value = []
  searching.value = false
  searchMsg.value = moreFor.value = ""
  fullText = ''
  const name = r.name || ""
  if (query.value !== name) { skipSearchWatch = true; query.value = name }
  searchPicked.value = true
  searchFocused.value = false
  categoriesOpen.value = false
  const act = document.activeElement
  const lost = !act || act === document.body || (searchEl.value && act === searchEl.value) || !!(act.closest && act.closest(".search"))
  if (searchEl.value && searchEl.value.blur) searchEl.value.blur()
  if (lost && rootEl.value && rootEl.value.focus) rootEl.value.focus({ preventScroll: true })
  const label = r.detail ? `${name}, ${r.detail}` : name
  follow.value = false
  view.value = { lat: r.lat, lon: r.lon, z: Math.max(view.value.z, 13) }
  if (asStop) addStopAt(r.lat, r.lon, label)
  else setGps(r.lat, r.lon, label)
}

// ---- teleport ------------------------------------------------------------------------------
function askTeleport(lat, lon, name) {
  teleportMsg.value = ""
  target.value = { lat, lon: mm.wrapLon(lon), name: name || "" }
  engineLua(`if beamngEarth_settings and beamngEarth_settings.uiMapPreload then beamngEarth_settings.uiMapPreload(${Number(lat)}, ${Number(target.value.lon)}) end`)
}

function teleportNow(lat, lon, name) {
  if (state.value.cannotGo) return
  askTeleport(lat, lon, name)
  target.value.quick = true
  teleport()
}

function teleport() {
  const t = target.value
  if (!t) return
  busy.value = true
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiMapTeleport(${t.lat}, ${t.lon}, ${JSON.stringify(t.name)}) or nil`, r => {
    busy.value = false
    if (r && r.ok) {
      target.value = null; follow.value = true
      view.value = { ...view.value, lat: t.lat, lon: t.lon }
      if (!embedded) close()
    } else {
      teleportMsg.value = (r && r.error) || "Teleport failed"
    }
  })
}

function close() {
  engineLua("if beamngEarth_settings and beamngEarth_settings.mapOpened then beamngEarth_settings.mapOpened(false) end; " +
            "if beamngEarth_settings and beamngEarth_settings.navigate then beamngEarth_settings.navigate('play') else guihooks.trigger('ChangeState', {state = 'play'}) end")
}

function onEscape() {
  if (typeof selectedPlace !== "undefined" && selectedPlace.value) { selectedPlace.value = null; return }
  if (typeof jobsPanel !== "undefined" && jobsPanel.value) { jobsPanel.value = false; return }
  if (typeof radioPanel !== "undefined" && radioPanel.value) { radioPanel.value = false; return }
  if (playersPanel.value) { closePlayers(); return }
  if (selecting.value) { cancelSelect(); return }
  if (layersPanel.value) { layersPanel.value = false; return }
  if (target.value) { target.value = null; return }
  if (results.value.length || searching.value || query.value) { clearSearch(); return }
  if (categoriesOpen.value) { categoriesOpen.value = false; return }
  if (!embedded) close()
}

function measure() {
  const el = viewEl.value
  if (!el) return
  w.value = el.clientWidth || 1280
  h.value = el.clientHeight || 720
}

onMounted(() => {
  measure()
  if (window.ResizeObserver) { resizeObs = new ResizeObserver(measure); resizeObs.observe(viewEl.value) }
  viewEl.value.addEventListener("pointermove", onHover)
  engineLua("if beamngEarth_settings and beamngEarth_settings.mapOpened then beamngEarth_settings.mapOpened(true) end")
  askDebugAvail()
  poll()
  pollTimer = setInterval(poll, 1000)
  nextTick(() => { queueBuildingsDraw(); rootEl.value && rootEl.value.focus() })
})

onUnmounted(() => {
  clearInterval(pollTimer)
  if (resizeObs) resizeObs.disconnect()
  if (viewEl.value) viewEl.value.removeEventListener("pointermove", onHover)
  window.removeEventListener("pointermove", onMove)
  window.removeEventListener("pointerup", onUp)
  window.removeEventListener("pointercancel", onUp)
  if (hoverRaf && window.cancelAnimationFrame) window.cancelAnimationFrame(hoverRaf)
  if (padFrame && window.cancelAnimationFrame) window.cancelAnimationFrame(padFrame)
  if (glideFrame && window.cancelAnimationFrame) window.cancelAnimationFrame(glideFrame)
  stopMotion()
  glide = null; padFrame = 0; hoverRaf = 0
  engineLua("if beamngEarth_settings and beamngEarth_settings.mapOpened then beamngEarth_settings.mapOpened(false) end")
})

const fmtLatLon = mm.fmtLatLon
</script>

<style scoped>
/* ========================================================================= */
/* BeamNG Dev Look × Apple — Precision Telemetry & Frosted Glass Tokens      */
/* ========================================================================= */
.earth-map {
  --accent: #FF6600;
  --accent-soft: rgba(255, 102, 0, 0.16);
  --nav: #1A73E8;
  --nav-dark: #0F4FA8;
  --radius-card: 13px;
  --radius-ctrl: 8px;
  position: absolute;
  inset: 0;
  font-family: "Overpass", -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif;
  overflow: hidden;
  outline: none;
  user-select: none;
  pointer-events: auto;
}
.earth-map.theme-dark {
  --map-bg: #11151c;
  --glass-bg: rgba(18, 22, 30, 0.92);
  --glass-bg-strong: rgba(15, 19, 26, 0.96);
  --glass-border: rgba(255, 255, 255, 0.12);
  --glass-shadow: 0 10px 30px rgba(0, 0, 0, 0.42);
  --ink: #f1f5f9;
  --ink-muted: #94a3b8;
  --surface-sub: rgba(255, 255, 255, 0.06);
  --surface-hover: rgba(255, 255, 255, 0.11);
  --route-casing: rgba(10, 24, 48, 0.92);
  --route-done: rgba(148, 163, 184, 0.52);
  --grid-stroke: rgba(255, 255, 255, 0.14);
  --label-bg: rgba(15, 20, 28, 0.84);
  --label-ink: #f1f5f9;
}
.earth-map.theme-light {
  --map-bg: #e8eef4;
  --glass-bg: rgba(255, 255, 255, 0.92);
  --glass-bg-strong: rgba(255, 255, 255, 0.96);
  --glass-border: rgba(15, 23, 42, 0.12);
  --glass-shadow: 0 10px 28px rgba(15, 23, 42, 0.14);
  --ink: #0f172a;
  --ink-muted: #475569;
  --surface-sub: rgba(15, 23, 42, 0.05);
  --surface-hover: rgba(15, 23, 42, 0.09);
  --route-casing: #ffffff;
  --route-done: rgba(100, 116, 139, 0.55);
  --grid-stroke: rgba(15, 23, 42, 0.14);
  --label-bg: rgba(255, 255, 255, 0.92);
  --label-ink: #0f172a;
}

.earth-map { background: var(--map-bg); color: var(--ink); }
.earth-map.embedded { position: relative; width: 100%; height: 70vh; min-height: 420px; border-radius: 12px; }
.num { font-variant-numeric: tabular-nums; font-feature-settings: "tnum" 1; }

/* CEF/Linux: no blur filter over the live map canvas — full-viewport readback kills pan/zoom FPS.
   Crisp semi-opaque gradient fills give the same frosted look with zero per-frame readback. */
.glass-card {
  background: linear-gradient(180deg, rgba(255, 255, 255, 0.075), rgba(255, 255, 255, 0) 62%), var(--glass-bg);
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-card);
  box-shadow: var(--glass-shadow);
  color: var(--ink);
}
.glass-pill {
  background: linear-gradient(180deg, rgba(255, 255, 255, 0.075), rgba(255, 255, 255, 0) 62%), var(--glass-bg);
  border: 1px solid var(--glass-border);
  border-radius: 12px;
  box-shadow: var(--glass-shadow);
  color: var(--ink);
}

/* Map canvas & tiles */
.map-view { position: absolute; inset: 0; overflow: hidden; cursor: grab; background: var(--map-bg); touch-action: none; }
.map-view:active { cursor: grabbing; }
.map-stage { position: absolute; inset: 0; transform-origin: 0 0; will-change: transform; }
.map-tile { position: absolute; pointer-events: none; image-rendering: auto; }
.map-tile.tile-standard-light { filter: contrast(1.03) saturate(0.95) brightness(1.03); }
.map-tile.tile-standard-dark { filter: invert(1) hue-rotate(180deg) brightness(0.86) contrast(1.08) saturate(0.74); }
.map-tile.tile-terrain-light { filter: contrast(1.12) saturate(1.15) brightness(0.99); }
.map-tile.tile-terrain-dark { filter: invert(1) hue-rotate(180deg) brightness(0.84) contrast(1.16) saturate(0.9); }
.map-tile.tile-hybrid-dark { filter: brightness(0.84) contrast(1.06); }
.map-tile.tile-labels-dark { filter: invert(1) hue-rotate(180deg) brightness(1.05); opacity: 0.92; }
.map-tile.tile-labels-light { opacity: 0.95; }
.vector-canvas, .buildings-canvas { position: absolute; pointer-events: none; }
.cache-canvas, .debug-canvas { position: absolute; inset: 0; pointer-events: none; }

/* Vector SVG overlays */
.map-grid { position: absolute; left: 0; top: 0; pointer-events: none; }
.map-grid line { stroke: var(--grid-stroke); stroke-width: 1; }
.map-grid line.meridian { stroke: rgba(255, 102, 0, 0.4); }
.grid-label { fill: var(--ink-muted); font-size: 10.5px; font-variant-numeric: tabular-nums; }
.map-grid polyline { fill: none; stroke-linejoin: round; stroke-linecap: round; }
.map-grid .layer-border { fill: none; stroke: rgba(255, 196, 110, 0.8); stroke-width: 1.5; stroke-dasharray: 6 3; }
.map-grid .layer-state { fill: none; stroke: rgba(148, 163, 184, 0.45); stroke-width: 1; stroke-dasharray: 3 3; }
.map-grid .hw-i-casing { stroke: rgba(15, 23, 42, 0.72); stroke-width: 5; }
.map-grid .hw-i { stroke: #FF6600; stroke-width: 2.6; }
.map-grid .hw-us { stroke: rgba(255, 244, 214, 0.85); stroke-width: 1.5; }
.map-grid .hw-far .hw-i-casing { stroke-width: 3.4; }
.map-grid .hw-far .hw-i { stroke-width: 1.8; }
.map-grid .shield-i { fill: #1d4f9e; stroke: #fff; stroke-width: 1.4; }
.map-grid .shield-i-top { fill: #c8202f; }
.map-grid .shield-us { fill: #fff; stroke: #111; stroke-width: 1.3; }
.map-grid .shield-num { font-size: 10px; font-weight: 700; text-anchor: middle; }
.map-grid .shield-num.small { font-size: 8.5px; }
.map-grid .num-i { fill: #fff; }
.map-grid .num-us { fill: #111; }

/* German A / B Highway Shields */
.shield-de-a { fill: #005AA9; stroke: #ffffff; stroke-width: 1.5; }
.shield-de-b { fill: #FFCC00; stroke: #111827; stroke-width: 1.4; }
.shield-de-num { font-size: 9.5px; font-weight: 800; text-anchor: middle; font-variant-numeric: tabular-nums; }
.shield-de-num.num-a { fill: #ffffff; }
.shield-de-num.num-b { fill: #111827; }

.map-grid .layer-country { fill: var(--ink); font-size: 14px; font-weight: 700; letter-spacing: 0.08em; text-anchor: middle;
  text-transform: uppercase; paint-order: stroke; stroke: var(--map-bg); stroke-width: 3.5px; }
.map-grid .layer-place { fill: var(--ink); font-size: 12px; font-weight: 600; paint-order: stroke; stroke: var(--map-bg); stroke-width: 3px; }
.map-grid .layer-place.capital { font-weight: 800; font-size: 13px; }
.map-grid .layer-dot { fill: var(--ink); stroke: var(--map-bg); stroke-width: 1.2; }

/* High-contrast anti-aliased route polyline */
.map-grid .route-done-casing { stroke: var(--route-casing); stroke-width: 6.5; opacity: 0.55; }
.map-grid .route-done { stroke: var(--route-done); stroke-width: 3.8; }
.map-grid .route-line-shadow { stroke: rgba(0, 0, 0, 0.28); stroke-width: 11; }
.map-grid .route-line-casing { stroke: var(--route-casing); stroke-width: 8.8; }
.map-grid .route-line { stroke: var(--nav); stroke-width: 5.4; }
.route-chevron { fill: none; stroke: rgba(255, 255, 255, 0.94); stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.map-grid .transport-line { fill: none; stroke: rgba(255, 102, 0, 0.78); stroke-width: 3.2; stroke-dasharray: 7 5; }

/* Markers & Interactive POI Pins */
.marker { position: absolute; width: 0; height: 0; }
.marker-label {
  position: absolute; left: 15px; top: -10px; white-space: nowrap; font-size: 11.5px; font-weight: 600;
  padding: 2px 7px; background: var(--label-bg); color: var(--label-ink);
  border: 1px solid var(--glass-border); border-radius: 6px; box-shadow: 0 2px 6px rgba(0, 0, 0, 0.18);
  pointer-events: none;
}

.marker.poi-pin { cursor: pointer; z-index: 3; }
.poi-dot {
  position: absolute; left: -12px; top: -12px; width: 24px; height: 24px; border-radius: 50%;
  background: var(--pin-color, #FF6600); border: 2px solid #ffffff;
  box-shadow: 0 2px 6px rgba(0, 0, 0, 0.32); display: flex; align-items: center; justify-content: center;
  transition: transform 0.14s ease;
}
.poi-dot:hover { transform: scale(1.14); }
.poi-dot svg { width: 13px; height: 13px; fill: none; stroke: #ffffff; stroke-width: 2.2; stroke-linecap: round; stroke-linejoin: round; }
.poi-cluster {
  position: absolute; left: -13px; top: -13px; width: 26px; height: 26px; border-radius: 50%;
  background: var(--glass-bg-strong); color: var(--ink); border: 2px solid var(--pin-color, #FF6600);
  font-size: 11px; font-weight: 800; display: flex; align-items: center; justify-content: center;
  font-variant-numeric: tabular-nums; box-shadow: 0 2px 8px rgba(0, 0, 0, 0.3);
}

.marker.place { cursor: pointer; z-index: 3; }
.pin-saved {
  position: absolute; left: -11px; top: -11px; width: 22px; height: 22px; border-radius: 50%;
  background: var(--accent); border: 2px solid #ffffff; display: flex; align-items: center; justify-content: center;
  box-shadow: 0 2px 6px rgba(0, 0, 0, 0.35);
}
.pin-saved svg { width: 12px; height: 12px; fill: none; stroke: #fff; stroke-width: 2.2; }

.marker.route-origin { z-index: 3; pointer-events: none; }
.origin-dot {
  position: absolute; left: -6px; top: -6px; width: 12px; height: 12px; border-radius: 50%;
  background: #ffffff; border: 3px solid var(--nav); box-shadow: 0 1px 4px rgba(0, 0, 0, 0.4);
}
.marker.gps { z-index: 4; pointer-events: none; }
.dest-pulse {
  position: absolute; left: -16px; top: -16px; width: 32px; height: 32px; border-radius: 50%;
  background: rgba(26, 115, 232, 0.25); animation: bng-pulse 2s ease-out infinite;
}
.marker.gps .flag {
  position: absolute; left: -10px; top: -19px; width: 20px; height: 20px; border-radius: 50% 50% 50% 0;
  transform: rotate(-45deg); background: var(--nav); border: 2.5px solid #ffffff; box-shadow: 0 3px 8px rgba(0, 0, 0, 0.4);
}
.marker.selected-pin { z-index: 4; pointer-events: none; }
.selected-ring {
  position: absolute; left: -14px; top: -14px; width: 28px; height: 28px; border-radius: 50%;
  border: 2px solid var(--accent); opacity: 0.55; animation: bng-pulse 1.8s ease-out infinite;
}
.selected-dot {
  position: absolute; left: -7px; top: -7px; width: 14px; height: 14px; border-radius: 50%;
  background: var(--accent); border: 2.5px solid #ffffff; box-shadow: 0 2px 6px rgba(0, 0, 0, 0.4);
}
@keyframes bng-pulse { 0% { transform: scale(0.75); opacity: 0.85; } 100% { transform: scale(1.7); opacity: 0; } }
@media (prefers-reduced-motion: reduce) { .dest-pulse, .selected-ring, .player-pulse { animation: none; } }

.marker.player { z-index: 5; pointer-events: none; }
.player-pulse {
  position: absolute; left: -16px; top: -16px; width: 32px; height: 32px; border-radius: 50%;
  background: rgba(255, 102, 0, 0.22); animation: bng-pulse 2.2s ease-out infinite;
}
.marker.player .arrow {
  position: absolute; left: -11px; top: -13px; width: 22px; height: 26px;
  background: var(--accent); border: 2px solid #ffffff;
  clip-path: polygon(50% 0, 100% 100%, 50% 74%, 0 100%);
  transform-origin: 50% 50%; filter: drop-shadow(0 2px 4px rgba(0, 0, 0, 0.55));
}
.marker.player .arrow.noheading { clip-path: circle(42%); }
.marker.other { z-index: 4; pointer-events: none; }
.marker.other .marker-label { pointer-events: auto; cursor: pointer; }
.marker.other .arrow {
  position: absolute; left: -9px; top: -11px; width: 18px; height: 22px;
  background: #22c55e; clip-path: polygon(50% 0, 100% 100%, 50% 75%, 0 100%);
}
.marker.stop { z-index: 4; }
.marker.stop .stop-pin {
  position: absolute; left: -10px; top: -10px; width: 20px; height: 20px; border-radius: 50%;
  background: #ffffff; border: 2.5px solid var(--nav); color: var(--nav-dark);
  font-size: 11px; font-weight: 800; line-height: 15px; text-align: center; box-shadow: 0 2px 6px rgba(0, 0, 0, 0.35);
}
.marker.station.plant { cursor: pointer; z-index: 2; }
.marker.station .station-icon {
  position: absolute; left: -11px; top: -11px; width: 22px; height: 22px; line-height: 18px; text-align: center;
  font-size: 12px; border-radius: 50%; background: var(--glass-bg-strong); border: 2px solid #f59e0b;
}
.marker.aircraft { cursor: pointer; z-index: 3; }
.marker.aircraft .aircraft-icon { position: absolute; left: -11px; top: -11px; width: 22px; height: 22px; fill: #fbbf24; stroke: rgba(0,0,0,0.75); stroke-width: 1.2px; }
.marker.transport-stop { cursor: pointer; z-index: 3; }
.marker.transport-stop .tm-pin {
  position: absolute; left: -11px; top: -11px; width: 22px; height: 22px; border-radius: 50%;
  background: #1e293b; border: 2px solid #fbbf24; color: #fff; font-size: 11px; font-weight: 700; line-height: 18px; text-align: center;
}
.marker.transport-stop.current .tm-pin { background: var(--accent); border-color: #fff; }
.marker.target { z-index: 3; pointer-events: none; }
.marker.target .cross { position: absolute; left: -10px; top: -10px; width: 20px; height: 20px; border: 2px solid #ef4444; border-radius: 50%; }

/* Top-Left Floating Stack: Search Pill + TBT Card */
.top-left-stack {
  position: absolute; left: 16px; top: 16px; z-index: 12;
  width: min(376px, calc(100vw - 32px)); display: flex; flex-direction: column; gap: 10px;
}
.search { position: relative; width: 100%; }
.search-field {
  display: flex; align-items: center; gap: 8px; padding: 0 10px 0 12px; height: 42px;
  transition: border-color 0.15s ease;
}
.search-field:focus-within { border-color: var(--accent); }
.search-glyph { width: 16px; height: 16px; flex-shrink: 0; fill: none; stroke: var(--ink-muted); stroke-width: 2; stroke-linecap: round; }
.search-input {
  flex: 1; min-width: 0; border: 0; background: transparent; color: var(--ink);
  font: inherit; font-size: 13.5px; font-weight: 500; outline: none;
}
.search-input::placeholder { color: var(--ink-muted); }
.search-clear, .search-action-icon {
  width: 28px; height: 28px; border: 0; border-radius: 8px; background: transparent;
  color: var(--ink-muted); display: flex; align-items: center; justify-content: center; cursor: pointer;
}
.search-clear:hover, .search-action-icon:hover { background: var(--surface-hover); color: var(--accent); }
.search-clear svg, .search-action-icon svg { width: 16px; height: 16px; fill: none; stroke: currentColor; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }

.search-panel {
  position: absolute; top: 48px; left: 0; width: 100%; display: flex; flex-direction: column;
  max-height: calc(100vh - 160px - 6.5vh); overflow: hidden; box-sizing: border-box;
}
.search-tools, .category-picker { display: flex; flex-wrap: wrap; gap: 5px; padding: 9px 10px; flex-shrink: 0; }
.category-picker { border-top: 1px solid var(--glass-border); max-height: 148px; overflow-y: auto; }
.category-chip {
  display: inline-flex; align-items: center; gap: 5px; padding: 4px 8px; border-radius: 8px;
  border: 1px solid var(--glass-border); background: var(--surface-sub); color: var(--ink);
  font: inherit; font-size: 11.5px; font-weight: 600; cursor: pointer;
}
.category-chip:hover, .category-chip.on { border-color: var(--accent); background: var(--accent-soft); color: var(--accent); }
.category-chip svg, .result-icon, .preview-pin svg { width: 15px; height: 15px; flex-shrink: 0; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.search-hint { padding: 0 11px 8px; font-size: 11px; color: var(--ink-muted); }
.search-status { display: flex; align-items: center; gap: 8px; padding: 10px 12px; color: var(--ink-muted); border-top: 1px solid var(--glass-border); font-size: 12px; }
.search-spinner { width: 12px; height: 12px; border-radius: 50%; border: 2px solid var(--accent-soft); border-top-color: var(--accent); animation: search-spin 0.9s linear infinite; }
@keyframes search-spin { to { transform: rotate(360deg); } }
.search-results { overflow-y: auto; min-height: 0; border-top: 1px solid var(--glass-border); }
.search-result {
  padding: 9px 11px; display: flex; align-items: flex-start; gap: 9px; width: 100%;
  border: 0; border-bottom: 1px solid var(--glass-border); background: transparent; color: var(--ink);
  font: inherit; text-align: left; cursor: pointer;
}
.search-result:hover, .search-result.active { background: var(--accent-soft); }
.result-icon { color: var(--accent); margin-top: 2px; width: 18px; height: 18px; }
.result-copy { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1; }
.result-heading { display: flex; align-items: baseline; gap: 6px; justify-content: space-between; }
.result-name { font-size: 13px; font-weight: 600; overflow-wrap: anywhere; }
.result-kind { flex-shrink: 0; color: var(--ink-muted); font-size: 10.5px; }
.result-meta { color: var(--accent); font-size: 11px; font-weight: 600; }
.result-description { color: var(--ink-muted); font-size: 11px; overflow-wrap: anywhere; }
.result-stop { flex-shrink: 0; padding: 1px 6px; border: 1px solid var(--nav); border-radius: 6px; color: var(--nav); font-size: 10px; font-weight: 700; cursor: pointer; }
.search-more { padding: 9px 12px; border: 0; border-top: 1px solid var(--glass-border); background: var(--surface-sub); color: var(--accent); text-align: left; font: inherit; font-size: 12px; font-weight: 600; cursor: pointer; }
.search-credit { padding: 6px 11px; font-size: 10px; color: var(--ink-muted); border-top: 1px solid var(--glass-border); }
.search-preview { pointer-events: none; z-index: 8; color: var(--accent); }
.preview-pin { display: grid; place-items: center; width: 30px; height: 30px; margin: -30px 0 0 -15px; background: var(--glass-bg-strong); border: 2px solid var(--accent); border-radius: 50% 50% 50% 0; transform: rotate(-45deg); }
.preview-pin svg { transform: rotate(45deg); }
.preview-name { margin-top: 6px; transform: translateX(-50%); padding: 3px 8px; border-radius: 7px; background: var(--glass-bg-strong); border: 1px solid var(--accent); color: var(--ink); font-size: 11.5px; font-weight: 600; width: max-content; max-width: 180px; }

/* Turn-by-Turn Navigation Card */
.tbt-card { overflow: hidden; }
.tbt-banner {
  display: flex; align-items: center; gap: 11px; padding: 11px 12px;
  background: linear-gradient(135deg, #125c32, #0d4525); color: #ffffff;
}
.tbt-banner.is-exit { background: linear-gradient(135deg, #0b5394, #083b6b); }
.tbt-arrow-box {
  width: 38px; height: 38px; border-radius: 10px; background: rgba(0, 0, 0, 0.22);
  display: flex; align-items: center; justify-content: center; flex-shrink: 0;
}
.tbt-arrow-box svg { width: 24px; height: 24px; fill: none; stroke: #ffffff; stroke-width: 2.5; stroke-linecap: round; stroke-linejoin: round; }
.tbt-copy { flex: 1; min-width: 0; }
.tbt-dist-row { display: flex; align-items: baseline; gap: 6px; }
.tbt-dist { font-size: 20px; font-weight: 800; line-height: 1.05; letter-spacing: -0.01em; }
.tbt-exit-pill { font-size: 10px; font-weight: 800; padding: 1px 6px; border-radius: 5px; background: rgba(255, 255, 255, 0.22); letter-spacing: 0.05em; }
.tbt-street { font-size: 13px; font-weight: 600; margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; opacity: 0.95; }
.tbt-end-btn {
  padding: 5px 10px; border: 1px solid rgba(255, 255, 255, 0.28); border-radius: 8px;
  background: rgba(239, 68, 68, 0.88); color: #ffffff; font: inherit; font-size: 11.5px; font-weight: 700; cursor: pointer; flex-shrink: 0;
}
.tbt-end-btn:hover { background: #dc2626; }
.tbt-meta-bar {
  display: flex; align-items: center; gap: 10px; padding: 8px 12px;
  font-size: 12.5px; border-bottom: 1px solid var(--glass-border);
}
.tbt-eta { font-weight: 800; color: var(--accent); }
.tbt-rem { font-weight: 700; }
.tbt-arr { color: var(--ink-muted); font-size: 11.5px; margin-left: auto; }
.tbt-warn { color: #f59e0b; font-size: 11px; font-weight: 700; }
.tbt-dl-row { display: flex; align-items: center; gap: 8px; padding: 5px 12px; font-size: 11px; color: var(--ink-muted); }
.gps-download-bar { width: 64px; height: 4px; border-radius: 2px; background: var(--surface-sub); overflow: hidden; }
.gps-download-fill { display: block; height: 100%; background: var(--nav); }
.tbt-actions { display: flex; flex-wrap: wrap; gap: 5px; padding: 8px 10px; }

.gps-stops { display: flex; flex-direction: column; gap: 4px; padding: 6px 10px 8px; border-top: 1px solid var(--glass-border); }
.gps-stop { display: flex; align-items: center; gap: 6px; font-size: 11.5px; }
.stop-num { width: 16px; height: 16px; border-radius: 50%; background: var(--nav); color: #fff; font-size: 10px; font-weight: 800; line-height: 16px; text-align: center; flex-shrink: 0; }
.stop-num.dest { background: var(--accent); }
.stop-name { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.icon-mini { border: 0; background: var(--surface-sub); color: var(--ink); border-radius: 4px; padding: 1px 5px; font-size: 10px; cursor: pointer; }
.elev-box { padding: 7px 11px 9px; border-top: 1px solid var(--glass-border); }
.elev-title { display: flex; justify-content: space-between; font-size: 11px; color: var(--ink-muted); margin-bottom: 4px; }
.elev-profile { display: flex; gap: 8px; align-items: flex-end; }
.elev-area { fill: rgba(26, 115, 232, 0.2); stroke: none; }
.elev-line { fill: none; stroke: var(--nav); stroke-width: 1.6; }
.elev-marker { stroke: var(--accent); stroke-width: 2; }
.elev-stop { stroke: var(--ink-muted); stroke-width: 1; stroke-dasharray: 2 2; }
.elev-minmax { display: flex; flex-direction: column; justify-content: space-between; height: 42px; font-size: 10px; color: var(--ink-muted); }

/* Top-Right Compact Utility Bar */
.top-right-bar {
  position: absolute; right: 16px; top: 16px; z-index: 12;
  display: flex; align-items: center; gap: 6px;
}
.telemetry-pill {
  display: inline-flex; align-items: center; gap: 6px; padding: 0 11px; height: 36px;
  font-size: 12px; font-weight: 700; white-space: nowrap;
}
.tel-speed { color: var(--accent); }
.tel-sep { opacity: 0.4; }
.tel-time { color: var(--ink-muted); font-weight: 600; }
.util-pill {
  display: inline-flex; align-items: center; gap: 5px; padding: 0 11px; height: 36px;
  font: inherit; font-size: 12px; font-weight: 700; cursor: pointer; transition: background 0.14s, border-color 0.14s;
}
.util-pill:hover { background: var(--glass-bg-strong); }
.util-pill.on { border-color: var(--accent); color: var(--accent); }
.util-pill svg { width: 15px; height: 15px; fill: none; stroke: currentColor; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
.close-pill { padding: 0; width: 36px; justify-content: center; }

/* Apple-Maps-Style Place Card (Bottom-Left) */
.place-card {
  position: absolute; left: 16px; bottom: 48px; z-index: 12;
  width: min(350px, calc(100vw - 32px)); padding: 13px 14px;
}
.earth-map.embedded .place-card { bottom: 38px; }
.place-card-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 6px; }
.place-badge { padding: 2px 8px; border-radius: 6px; color: #ffffff; font-size: 10.5px; font-weight: 800; letter-spacing: 0.03em; text-transform: uppercase; }
.place-title { font-size: 16px; font-weight: 800; line-height: 1.25; margin-bottom: 3px; }
.place-meta { display: flex; flex-wrap: wrap; gap: 5px; font-size: 11.5px; color: var(--ink-muted); margin-bottom: 11px; }
.place-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.cta-primary {
  display: inline-flex; align-items: center; gap: 6px; padding: 8px 13px; border: 0; border-radius: 9px;
  background: var(--accent); color: #ffffff; font: inherit; font-size: 12.5px; font-weight: 800; cursor: pointer;
}
.cta-primary:hover { filter: brightness(1.08); }
.cta-primary:disabled { opacity: 0.45; cursor: default; }
.cta-primary svg { width: 14px; height: 14px; fill: currentColor; }
.cta-secondary {
  padding: 8px 10px; border: 1px solid var(--glass-border); border-radius: 9px;
  background: var(--surface-sub); color: var(--ink); font: inherit; font-size: 12px; font-weight: 700; cursor: pointer;
}
.cta-secondary:hover { background: var(--surface-hover); }
.cta-secondary:disabled { opacity: 0.45; cursor: default; }
.cta-icon {
  width: 34px; height: 34px; border: 1px solid var(--glass-border); border-radius: 9px;
  background: var(--surface-sub); color: var(--ink); display: inline-flex; align-items: center; justify-content: center; cursor: pointer;
}
.cta-icon:hover { border-color: var(--accent); color: var(--accent); }
.cta-icon svg { width: 15px; height: 15px; fill: none; stroke: currentColor; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }

/* Bottom-Right Compact Control Dock & Settings Popover */
.control-dock-wrap {
  position: absolute; right: 16px; bottom: 16px; z-index: 12;
  display: flex; align-items: flex-end; gap: 10px;
}
.earth-map.embedded .control-dock-wrap { bottom: 14px; }
.control-dock { display: flex; flex-direction: column; overflow: hidden; padding: 3px; }
.dock-btn {
  width: 36px; height: 36px; border: 0; border-radius: 9px; background: transparent; color: var(--ink);
  display: flex; align-items: center; justify-content: center; cursor: pointer;
}
.dock-btn:hover { background: var(--surface-hover); }
.dock-btn.active { background: var(--accent); color: #ffffff; }
.dock-btn svg { width: 18px; height: 18px; fill: none; stroke: currentColor; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
.dock-div { height: 1px; margin: 2px 6px; background: var(--glass-border); }
.compass-btn svg { fill: none; stroke: none; transition: transform 0.2s ease; }
.compass-n { fill: var(--accent); }
.compass-s { fill: var(--ink-muted); opacity: 0.6; }

/* Map & Navigation Settings Popover */
.settings-popover { width: 292px; max-height: calc(100vh - 140px - 6.5vh); overflow-y: auto; padding: 12px 14px; }
.settings-header {
  display: flex; align-items: center; justify-content: space-between;
  font-size: 13.5px; font-weight: 800; padding-bottom: 9px; margin-bottom: 10px;
  border-bottom: 1px solid var(--glass-border);
}
.icon-close {
  width: 26px; height: 26px; border: 0; border-radius: 7px; background: transparent; color: var(--ink-muted);
  display: flex; align-items: center; justify-content: center; cursor: pointer;
}
.icon-close:hover { background: var(--surface-hover); color: var(--ink); }
.icon-close svg { width: 15px; height: 15px; fill: none; stroke: currentColor; stroke-width: 2.2; stroke-linecap: round; }
.settings-section { margin-bottom: 12px; }
.settings-section:last-child { margin-bottom: 0; }
.section-label { font-size: 10.5px; font-weight: 800; text-transform: uppercase; letter-spacing: 0.06em; color: var(--ink-muted); margin-bottom: 6px; }
.seg-group { display: flex; padding: 3px; border-radius: 9px; background: var(--surface-sub); border: 1px solid var(--glass-border); gap: 3px; }
.seg-group.compact { width: 112px; }
.seg-btn {
  flex: 1; padding: 5px 6px; border: 0; border-radius: 7px; background: transparent; color: var(--ink-muted);
  font: inherit; font-size: 11.5px; font-weight: 700; cursor: pointer;
}
.seg-btn.active { background: var(--accent); color: #ffffff; }
.toggle-row {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 5px 0; font-size: 12.5px; font-weight: 500; cursor: pointer;
}
.toggle-row input[type="checkbox"] { width: 16px; height: 16px; accent-color: var(--accent); cursor: pointer; }
.row-hint { font-style: normal; font-size: 10.5px; color: var(--ink-muted); }
.section-disclosure {
  width: 100%; display: flex; justify-content: space-between; align-items: center; padding: 5px 0;
  border: 0; background: transparent; color: var(--ink-muted); font: inherit; font-size: 11.5px; font-weight: 700; cursor: pointer;
}
.disclosure-body { padding-top: 4px; border-top: 1px solid var(--glass-border); }

/* Shared buttons & Popovers */
.pill-btn {
  padding: 5px 9px; border: 1px solid var(--glass-border); border-radius: var(--radius-ctrl);
  background: var(--surface-sub); color: var(--ink); font: inherit; font-size: 11.5px; font-weight: 700; cursor: pointer;
}
.pill-btn:hover { background: var(--surface-hover); }
.pill-btn.active, .pill-btn.primary { background: var(--accent); border-color: var(--accent); color: #ffffff; }
.pill-btn.danger { background: #dc2626; border-color: #dc2626; color: #ffffff; }
.pill-btn.tiny { padding: 3px 7px; font-size: 11px; }
.pill-btn:disabled { opacity: 0.45; cursor: default; }

.layers-wrap { position: relative; }
.popover-panel { position: absolute; right: 0; top: 44px; z-index: 14; overflow-y: auto; padding: 11px 13px; box-sizing: border-box; }
.players-panel { width: 296px; }
.jobs-panel { width: 320px; }
.players-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 6px; }

/* Places Drawer */
.places-drawer {
  position: absolute; right: 16px; top: 62px; z-index: 11; width: 332px;
  max-height: calc(100% - 140px - 6.5vh); display: flex; flex-direction: column; padding: 12px 14px; box-sizing: border-box;
}
.panel-body { overflow-y: auto; user-select: text; }
.panel-sub { margin: 11px 0 5px; font-size: 10.5px; font-weight: 800; text-transform: uppercase; letter-spacing: 0.06em; color: var(--ink-muted); }
.panel-sub:first-child { margin-top: 0; }
.panel-row { display: flex; gap: 6px; align-items: center; }
.panel-input {
  flex: 1; min-width: 0; padding: 6px 9px; font: inherit; font-size: 12.5px; color: var(--ink);
  background: var(--surface-sub); border: 1px solid var(--glass-border); border-radius: var(--radius-ctrl); outline: none;
}
.panel-input:focus { border-color: var(--accent); }
.panel-msg { margin-bottom: 6px; font-size: 12px; color: var(--nav); }
.panel-msg.warn { color: #f59e0b; }
.panel-item { display: flex; gap: 8px; align-items: center; padding: 6px 2px; border-bottom: 1px solid var(--glass-border); }
.item-text { flex: 1; min-width: 0; cursor: pointer; }
.item-text:hover .item-name { color: var(--accent); }
.item-name { font-size: 12.5px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.item-sub { font-size: 11px; color: var(--ink-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.item-btns { display: flex; gap: 4px; flex-shrink: 0; }
.panel-empty { padding: 6px 2px; font-size: 12px; color: var(--ink-muted); }

/* Context Menu, Confirm, Banners, Bottom Telemetry */
.ctx-menu { position: absolute; z-index: 15; min-width: 196px; padding: 6px; }
.ctx-where { padding: 4px 9px 7px; font-size: 10.5px; color: var(--ink-muted); border-bottom: 1px solid var(--glass-border); margin-bottom: 4px; }
.ctx-item { padding: 7px 10px; font-size: 12.5px; font-weight: 600; border-radius: 7px; cursor: pointer; }
.ctx-item:hover { background: var(--surface-hover); }
.ctx-item.primary-item { color: var(--accent); font-weight: 800; }
.ctx-item.danger-item { color: #ef4444; }
.ctx-item.disabled { opacity: 0.4; cursor: default; }

.confirm { position: absolute; left: 50%; bottom: 64px; transform: translateX(-50%); z-index: 14; min-width: 310px; max-width: 500px; padding: 14px 16px; }
.confirm-title { font-size: 15px; font-weight: 800; margin-bottom: 4px; }
.confirm-where { font-size: 12.5px; color: var(--ink-muted); }
.confirm-warn { margin-top: 6px; font-size: 12px; color: #f59e0b; }
.confirm-btns { display: flex; gap: 8px; margin-top: 12px; }
.area-host { font-size: 11.5px; color: var(--ink-muted); margin-top: 2px; }
.area-name-row { margin-top: 8px; }
.area-bar { height: 4px; margin-top: 4px; border-radius: 2px; background: var(--surface-sub); overflow: hidden; }
.area-bar-fill { display: block; height: 100%; background: var(--nav); }
.area-bar-fill.done { background: #22c55e; }
.area-rect { position: absolute; pointer-events: none; border: 2px dashed var(--accent); box-sizing: border-box; background: rgba(255, 102, 0, 0.08); z-index: 1; }
.area-rect.done { border-color: #22c55e; background: rgba(34, 197, 94, 0.08); }
.area-rect.selecting { border: 2px solid var(--accent); background: rgba(255, 102, 0, 0.16); z-index: 3; }
.area-rect-label { position: absolute; left: 4px; top: 3px; font-size: 11px; padding: 1px 5px; background: var(--glass-bg-strong); border-radius: 5px; }

.fast-banner { position: absolute; left: 50%; bottom: 72px; transform: translateX(-50%); z-index: 14; display: flex; align-items: center; gap: 10px; padding: 8px 13px; font-size: 12.5px; }
.fast-banner .area-bar { width: 150px; }
.cache-legend, .debug-legend { position: absolute; left: 16px; bottom: 48px; z-index: 10; padding: 9px 12px; font-size: 11.5px; }
.cache-legend-title { font-weight: 800; margin-bottom: 4px; }
.cache-legend-row { display: flex; align-items: center; gap: 6px; padding: 1px 0; }
.cache-swatch { width: 11px; height: 11px; border-radius: 3px; border: 1px solid var(--glass-border); flex-shrink: 0; }
.map-notice { position: absolute; left: 50%; top: 68px; transform: translateX(-50%); z-index: 12; padding: 7px 14px; font-size: 12.5px; border-color: rgba(239, 68, 68, 0.55); }
.map-toast { position: absolute; left: 50%; bottom: 52px; transform: translateX(-50%); z-index: 15; padding: 7px 14px; font-size: 12.5px; font-weight: 700; pointer-events: none; }

.map-bottom {
  position: absolute; left: 16px; right: 72px; bottom: 12px; z-index: 9;
  display: flex; justify-content: space-between; align-items: flex-end; gap: 16px; pointer-events: none; font-size: 10.5px;
}
.earth-map.embedded .map-bottom { bottom: 8px; }
.cursor-pos, .attribution {
  padding: 3px 8px; background: var(--glass-bg); border: 1px solid var(--glass-border);
  border-radius: 7px; color: var(--ink-muted);
}
.cursor-pos { white-space: nowrap; }
.attribution {
  text-align: right; max-width: 55%; pointer-events: auto; cursor: pointer;
  display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 1; overflow: hidden;
}
.attribution.full, .attribution:hover { -webkit-line-clamp: unset; display: block; }

.pad-cross {
  position: absolute; left: 50%; top: 50%; width: 32px; height: 32px; margin: -16px 0 0 -16px;
  border: 2px solid var(--accent); border-radius: 50%; pointer-events: none; z-index: 5;
}
.pad-hint {
  position: absolute; left: 50%; top: 68px; transform: translateX(-50%); padding: 5px 12px;
  background: var(--glass-bg-strong); color: var(--ink); border: 1px solid var(--glass-border);
  border-radius: 9px; font-size: 11.5px; pointer-events: none; white-space: nowrap; z-index: 9;
}
.earth-map .focus-visible, .earth-map :focus-visible { outline: 2.5px solid var(--accent) !important; outline-offset: 2px; }
</style>
