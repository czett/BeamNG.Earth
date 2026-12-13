<template>
  <div class="nv-root">
    <BngCard class="nv-card">
      <BngCardHeading type="line">
        Turn-by-Turn Navigation
        <span class="nv-pills">
          <BngPill marked :class="st.active ? 'nv-pill-ok' : 'nv-pill-neutral'">
            {{ st.active ? "ACTIVE ROUTE" : "STANDBY" }}
          </BngPill>
        </span>
      </BngCardHeading>

      <div class="nv-body">
        <div class="nv-preview">
          <div class="nv-preview-top">
            <span class="nv-preview-label">HUD Design</span>
            <BngButton :accent="ACCENTS.outlined" @click="cycleDesign">Cycle Design</BngButton>
          </div>
          <div class="nv-designs">
            <BngButton
              v-for="d in designOptions"
              :key="d.value"
              class="nv-design-btn"
              :accent="(st.navDesign || 'gmaps_card') === d.value ? ACCENTS.main : ACCENTS.outlined"
              @click="setDesign(d.value)"
            >{{ d.label }}</BngButton>
          </div>
          <div class="nv-design-desc">{{ activeDesignDesc }}</div>
        </div>

        <div v-if="st.active" class="nv-live">
          <div class="nv-live-head">
            <span class="nv-live-dist nv-num">{{ formattedDist }}</span>
            <span class="nv-live-street">{{ st.streetName || st.destName || "Continue on route" }}</span>
          </div>
          <div class="nv-live-meta nv-num">
            <span>Remaining: {{ formattedRem }}</span>
            <span>ETA: {{ formattedEta }}</span>
            <span v-if="st.nextStreetName">Then: {{ st.nextStreetName }}</span>
          </div>
        </div>

        <div v-if="sign || trip" class="nv-live nv-infotain">
          <div class="nv-live-meta nv-num">
            <span v-if="tsrLabel">TSR: <strong>{{ tsrLabel }}</strong></span>
            <span v-if="overspeed" class="nv-overspeed">OVERSPEED</span>
            <span v-if="cameraText">Camera: {{ cameraText }}</span>
          </div>
          <div v-if="trip" class="nv-live-meta nv-num">
            <span>Trip A: {{ tripDist }} km</span>
            <span>Avg: {{ tripAvg }}</span>
            <span v-if="rangeText">{{ rangeText }}</span>
          </div>
        </div>

        <div class="nv-settings">
          <BngRow class="nv-row">
            <template #label>Show Turn-by-Turn HUD</template>
            <BngSwitch :modelValue="st.enabled !== false" @update:modelValue="val => setEnabled(val)" />
          </BngRow>

          <BngRow class="nv-row">
            <template #label>HUD Style</template>
            <BngSelect
              :value="st.navDesign || 'gmaps_card'"
              :options="designOptions"
              :config="selectCfg"
              @valueChanged="val => setDesign(val)"
            />
          </BngRow>

          <BngRow class="nv-row">
            <template #label>Hide 3D World Turn Arrows</template>
            <BngSwitch :modelValue="st.hideWorldMarkers === true" @update:modelValue="val => setHideWorldMarkers(val)" />
          </BngRow>

          <BngRow class="nv-row">
            <template #label>Audio Approach Chimes</template>
            <BngSwitch :modelValue="st.chimeEnabled !== false" @update:modelValue="val => setChimeEnabled(val)" />
          </BngRow>

          <BngRow class="nv-row">
            <template #label>Full-Screen Map Theme</template>
            <BngSelect
              :value="st.mapTheme || 'auto'"
              :options="themeOptions"
              :config="selectCfg"
              @valueChanged="val => setMapPref('mapTheme', val)"
            />
          </BngRow>

          <BngRow class="nv-row">
            <template #label>Route Direction Chevrons</template>
            <BngSwitch :modelValue="st.routeChevrons !== false" @update:modelValue="val => setMapPref('routeChevrons', val)" />
          </BngRow>

          <BngRow class="nv-row">
            <template #label>Auto-Zoom with Speed</template>
            <BngSwitch :modelValue="st.autoZoom !== false" @update:modelValue="val => setMapPref('autoZoom', val)" />
          </BngRow>

          <BngRow class="nv-row">
            <template #label>Distance Units</template>
            <BngSelect
              :value="st.units || 'metric'"
              :options="unitOptions"
              :config="selectCfg"
              @valueChanged="val => setUnits(val)"
            />
          </BngRow>

          <BngRow class="nv-row">
            <template #label>North-Up Round Minimap</template>
            <BngSwitch :modelValue="st.northUp === true" @update:modelValue="val => setNorthUp(val)" />
          </BngRow>

          <BngRow class="nv-row">
            <template #label>
              <span>Round Minimap Size <span class="nv-num">({{ st.minimapSize ?? 236 }} px)</span></span>
            </template>
            <BngSlider
              :min="180"
              :max="320"
              :step="8"
              :modelValue="Number(st.minimapSize ?? 236)"
              @update:modelValue="val => setMinimapSize(val)"
              :with-input="true"
            />
          </BngRow>

          <BngRow class="nv-row">
            <template #label>Reset Trip A / B</template>
            <div class="nv-actions">
              <BngButton :accent="ACCENTS.outlined" @click="resetTrip('a')">Trip A</BngButton>
              <BngButton :accent="ACCENTS.outlined" @click="resetTrip('b')">Trip B</BngButton>
            </div>
          </BngRow>
        </div>
      </div>
    </BngCard>

    <div v-if="navError" class="nv-note is-err">{{ navError }}</div>
    <div v-else class="nv-note">
      Tracks active GPS destinations, Transport Mode routes, and waypoints — even with 3D world turn arrows disabled.
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted } from "vue"
import {
  BngCard, BngCardHeading, BngButton, BngSwitch, BngSelect, BngSlider, BngRow, BngPill, ACCENTS,
} from "@/common/components/base"
import {
  navState, navError, start, stop,
  setEnabled, setDesign, cycleDesign, setChimeEnabled, setUnits, setHideWorldMarkers, setNorthUp, setMinimapSize, setMapPref, resetTrip,
} from "./earthNavStore.js"

onMounted(start)
onUnmounted(stop)

const st = computed(() => navState.value || {})
const selectCfg = { label: x => x.label, value: x => x.value }

const designOptions = [
  {
    value: "gmaps_card",
    label: "Maps Card",
    desc: "Dark-first frosted-glass turn-by-turn card with spacious non-truncated street names, Signal Orange progress bar, 'Then' preview, and telemetry footer.",
  },
  {
    value: "round_minimap",
    label: "Round Minimap",
    desc: "Vanilla-inspired dark obsidian circular radar with high-contrast roads, vivid blue route, ring-edge controls, spacious turn header, and aligned ETA pill.",
  },
  {
    value: "ets_advisor",
    label: "Route Advisor",
    desc: "Dark-first cockpit bar with compass strip, speed-limit sign badge, next turn/exit chip, and ETA telemetry.",
  },
]

const unitOptions = [
  { value: "metric", label: "Metric (km / m)" },
  { value: "imperial", label: "Imperial (mi / ft)" },
]

const themeOptions = [
  { value: "auto", label: "Auto (Time of Day)" },
  { value: "light", label: "Light (Apple Day)" },
  { value: "dark", label: "Dark (Slate Night)" },
]

const activeDesignDesc = computed(() => {
  const cur = st.value.navDesign || "gmaps_card"
  const found = designOptions.find(d => d.value === cur)
  return found ? found.desc : designOptions[0].desc
})

function fmtDist(m) {
  const v = Math.max(0, Number(m) || 0)
  if (st.value.units === "imperial") {
    const ft = v * 3.28084
    if (ft < 1000) return `${Math.round(ft / 10) * 10} ft`
    return `${(v / 1609.344).toFixed(1)} mi`
  }
  if (v < 1000) return `${Math.round(v)} m`
  return `${(v / 1000).toFixed(1)} km`
}

const formattedDist = computed(() => fmtDist(st.value.distToTurnM))
const formattedRem = computed(() => fmtDist(st.value.remainingM))
const formattedEta = computed(() => {
  const s = Math.max(0, Math.round(Number(st.value.etaSec) || 0))
  if (s < 60) return "< 1 min"
  const mins = Math.round(s / 60)
  if (mins < 60) return `${mins} min`
  return `${Math.floor(mins / 60)}h ${String(mins % 60).padStart(2, "0")}m`
})

const tsrState = computed(() => st.value.tsr || null)
const sign = computed(() => (tsrState.value && tsrState.value.sign) || null)
const tsrLabel = computed(() => {
  const s = sign.value
  if (!s) return ""
  if (s.unlimited) return "Autobahn ∞"
  return s.label != null ? String(s.label) : ""
})
const overspeed = computed(() => !!(tsrState.value && tsrState.value.overspeed && tsrState.value.overspeed.alert))
const cameraText = computed(() => {
  const ca = st.value.cameraAlert
  if (!ca || ca.dist == null) return ""
  const d = Math.round((Number(ca.dist) || 0) / 25) * 25
  return `${ca.kind === "roadworks" ? "Baustelle" : "Blitzer"} ${d} m`
})
const trip = computed(() => st.value.trip || null)
const tripUnit = computed(() => (trip.value && trip.value.kind === "ev") ? "kWh/100km" : "L/100km")
const tripDist = computed(() => trip.value && trip.value.a ? (Number(trip.value.a.distKm) || 0).toFixed(1) : "0.0")
const tripAvg = computed(() => {
  const a = trip.value ? Number(trip.value.avg) || 0 : 0
  return a > 0 ? `${a.toFixed(1)} ${tripUnit.value}` : "--"
})
const rangeText = computed(() => {
  const r = trip.value ? trip.value.rangeKm : null
  return r != null ? `Range: ${Math.round(Number(r) || 0)} km` : ""
})
</script>

<style scoped lang="scss">
.nv-root {
  display: flex;
  flex-direction: column;
  gap: 0.55em;
}

.nv-card {
  width: 100%;
}

.nv-pills {
  display: inline-flex;
  gap: 0.35em;
  margin-left: 0.6em;
  vertical-align: middle;
}

.nv-pill-ok {
  --bng-pill-bg: rgba(34, 155, 84, 0.25);
  --bng-pill-color: var(--bng-add-green-300, #7ee2a8);
}

.nv-pill-neutral {
  --bng-pill-bg: rgba(255, 255, 255, 0.1);
  --bng-pill-color: var(--bng-cool-gray-200, #c8ccd4);
}

.nv-body {
  display: flex;
  flex-direction: column;
  gap: 0.75em;
  padding: 0.65em 0.85em 0.85em;
}

.nv-preview {
  display: flex;
  flex-direction: column;
  gap: 0.45em;
  padding: 0.65em 0.75em;
  border-radius: 12px;
  background: rgba(18, 22, 30, 0.78);
  backdrop-filter: blur(18px) saturate(165%);
  -webkit-backdrop-filter: blur(18px) saturate(165%);
  border: 1px solid rgba(255, 255, 255, 0.12);
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.28);
}

.nv-preview-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5em;
}

.nv-preview-label {
  font-weight: 700;
  font-size: 0.92em;
  color: var(--bng-off-white, #f1f5f9);
}

.nv-designs {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4em;
}

.nv-design-btn {
  flex: 1 1 0;
  min-width: 100px;
}

.nv-design-desc {
  font-size: 0.86em;
  line-height: 1.35;
  color: var(--bng-cool-gray-300, #94a3b8);
}

.nv-live {
  display: flex;
  flex-direction: column;
  gap: 0.25em;
  padding: 0.6em 0.75em;
  border-radius: 12px;
  background: rgba(18, 22, 30, 0.82);
  backdrop-filter: blur(18px) saturate(165%);
  -webkit-backdrop-filter: blur(18px) saturate(165%);
  border: 1px solid rgba(255, 255, 255, 0.12);
  border-left: 3px solid var(--bng-orange-b400, #ff6600);
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.26);
}

.nv-live-head {
  display: flex;
  align-items: baseline;
  gap: 0.6em;
}

.nv-live-dist {
  font-weight: 800;
  font-size: 1.15em;
  color: var(--bng-off-white, #ffffff);
}

.nv-live-street {
  font-weight: 700;
  color: var(--bng-off-white, #f0f0f0);
}

.nv-live-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 0.8em;
  font-size: 0.85em;
  color: var(--bng-cool-gray-200, #d0d4dc);
}

.nv-overspeed {
  color: var(--bng-add-red-400, #f88);
  font-weight: 800;
  letter-spacing: 0.05em;
}

.nv-actions {
  display: flex;
  gap: 0.4em;
}

.nv-settings {
  display: flex;
  flex-direction: column;
  gap: 0.2em;
}

.nv-num {
  font-variant-numeric: tabular-nums;
}

.nv-note {
  font-size: 0.88em;
  color: var(--bng-cool-gray-300, #b4b8c2);

  &.is-err {
    color: var(--bng-add-red-400, #f88);
  }
}
</style>
