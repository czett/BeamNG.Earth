// State & Lua bridge for Turn-by-Turn Navigation & Multi-Design HUD (turnByTurn.lua).
import { ref } from "vue"
import { engineLua } from "./earthSettingsStore.js"

export const navState = ref(null)
export const navError = ref("")

let timer = null
let users = 0

export function applyNavState(st) {
  if (st === undefined) return
  navState.value = st || null
  if (st && st.error) navError.value = st.error
}

export function poll() {
  engineLua("beamngEarth_settings and beamngEarth_settings.uiNavState and beamngEarth_settings.uiNavState() or nil", st => {
    if (st) applyNavState(st)
  })
}

export function start() {
  if (users++ === 0) {
    poll()
    timer = setInterval(poll, 700)
  }
}

export function stop() {
  if (--users <= 0) {
    users = 0
    if (timer) clearInterval(timer)
    timer = null
  }
}

function runAction(luaExpr) {
  navError.value = ""
  engineLua(luaExpr, res => {
    if (!res || res.ok === false) {
      if (res && res.error) navError.value = res.error
    } else if (res.state) {
      applyNavState(res.state)
    } else {
      setTimeout(poll, 80)
    }
  })
}

export function setEnabled(flag) {
  runAction(`beamngEarth_settings and beamngEarth_settings.uiNavSetEnabled and beamngEarth_settings.uiNavSetEnabled(${flag ? "true" : "false"}) or nil`)
}

export function setDesign(design) {
  runAction(`beamngEarth_settings and beamngEarth_settings.uiNavSetDesign and beamngEarth_settings.uiNavSetDesign(${JSON.stringify(String(design || "gmaps_card"))}) or nil`)
}

export function cycleDesign() {
  runAction("beamngEarth_settings and beamngEarth_settings.uiNavCycleDesign and beamngEarth_settings.uiNavCycleDesign() or nil")
}

export function setChimeEnabled(flag) {
  runAction(`beamngEarth_settings and beamngEarth_settings.uiNavSetChime and beamngEarth_settings.uiNavSetChime(${flag ? "true" : "false"}) or nil`)
}

export function setUnits(units) {
  runAction(`beamngEarth_settings and beamngEarth_settings.uiNavSetUnits and beamngEarth_settings.uiNavSetUnits(${JSON.stringify(String(units || "metric"))}) or nil`)
}

export function setHideWorldMarkers(flag) {
  runAction(`beamngEarth_settings and beamngEarth_settings.uiNavSetHideWorldMarkers and beamngEarth_settings.uiNavSetHideWorldMarkers(${flag ? "true" : "false"}) or nil`)
}

export function setNorthUp(flag) {
  runAction(`beamngEarth_settings and beamngEarth_settings.uiNavSetNorthUp and beamngEarth_settings.uiNavSetNorthUp(${flag ? "true" : "false"}) or nil`)
}

export function setMinimapSize(size) {
  const n = Math.max(180, Math.min(320, Math.round(Number(size) || 236)))
  runAction(`beamngEarth_settings and beamngEarth_settings.uiNavSetMinimapSize and beamngEarth_settings.uiNavSetMinimapSize(${n}) or nil`)
}

export function setMapPref(key, val) {
  const lit = typeof val === "boolean" ? (val ? "true" : "false") : JSON.stringify(String(val ?? ""))
  runAction(`beamngEarth_settings and beamngEarth_settings.uiNavSetMapPref and beamngEarth_settings.uiNavSetMapPref(${JSON.stringify(String(key || ""))}, ${lit}) or nil`)
}

export function setCacheOverlay(mode) {
  const clean = (mode === "world" || mode === "elevation") ? mode : "off"
  setMapPref("cacheOverlay", clean)
}

export function resetTrip(which) {
  const w = which === "b" ? "b" : (which === "all" ? "all" : "a")
  runAction(`beamngEarth_turnByTurn and beamngEarth_turnByTurn.resetTrip and beamngEarth_turnByTurn.resetTrip(${JSON.stringify(w)}) or nil`)
}

export function setTsrTolerance(kph) {
  const n = Math.max(0, Math.round(Number(kph) || 0))
  runAction(`beamngEarth_turnByTurn and beamngEarth_turnByTurn.setTsrTolerance and beamngEarth_turnByTurn.setTsrTolerance(${n}) or nil`)
}
