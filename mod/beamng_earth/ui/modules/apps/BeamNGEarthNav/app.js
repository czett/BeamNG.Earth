// BeamNG.Earth Turn-by-Turn Navigation & Multi-Design HUD App (turnByTurn.lua + hudapps.lua).
// Dark-first high-contrast cockpit HUD inspired by vanilla BeamNG radar, independent of full-screen map theme.
// Pure vector <svg> 60-FPS round_minimap + gmaps_card + ets_advisor.
angular.module('beamng.apps')
.directive('beamngEarthNav', [function () {
  var FONT = 'font-family:"Overpass",-apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",var(--fnt-defs,sans-serif);'
  var NUM = 'font-variant-numeric:tabular-nums;font-feature-settings:"tnum" 1;'

  function svgPaths (varName, size) {
    return '<svg width="' + size + '" height="' + size + '" viewBox="0 0 24 24" fill="none" ' +
      'stroke="currentColor" stroke-width="2.45" stroke-linecap="round" stroke-linejoin="round" ' +
      'style="display:block;flex-shrink:0;" ng-switch="' + varName + '">' +
      '<g ng-switch-when="turn_left"><path d="M16 20V11a3 3 0 0 0-3-3H6"/><polyline points="10 4 6 8 10 12"/></g>' +
      '<g ng-switch-when="turn_right"><path d="M8 20V11a3 3 0 0 1 3-3h7"/><polyline points="14 4 18 8 14 12"/></g>' +
      '<g ng-switch-when="slight_left"><path d="M15 20v-5.5a3 3 0 0 0-.88-2.12L8 6"/><polyline points="13 6 8 6 8 11"/></g>' +
      '<g ng-switch-when="slight_right"><path d="M9 20v-5.5a3 3 0 0 1 .88-2.12L16 6"/><polyline points="11 6 16 6 16 11"/></g>' +
      '<g ng-switch-when="sharp_left"><path d="M17 20V7a2 2 0 0 0-3.41-1.41L6 13.5"/><polyline points="6 8.5 6 13.5 11 13.5"/></g>' +
      '<g ng-switch-when="sharp_right"><path d="M7 20V7a2 2 0 0 1 3.41-1.41L18 13.5"/><polyline points="18 8.5 18 13.5 13 13.5"/></g>' +
      '<g ng-switch-when="uturn"><path d="M16 20V9a4 4 0 0 0-8 0v8"/><polyline points="4 13 8 17 12 13"/></g>' +
      '<g ng-switch-when="exit_right">' +
        '<path d="M8 20V5" opacity="0.45"/>' +
        '<path d="M8 15c0-3 2-5 6-7.5L18 5"/>' +
        '<polyline points="13.5 4.5 18 5 17.5 9.5"/>' +
      '</g>' +
      '<g ng-switch-when="exit_left">' +
        '<path d="M16 20V5" opacity="0.45"/>' +
        '<path d="M16 15c0-3-2-5-6-7.5L6 5"/>' +
        '<polyline points="10.5 4.5 6 5 6.5 9.5"/>' +
      '</g>' +
      '<g ng-switch-when="merge_left">' +
        '<path d="M10 20V5"/><polyline points="6 9 10 5 14 9"/>' +
        '<path d="M18 19c-2-2-4-4-8-8"/>' +
      '</g>' +
      '<g ng-switch-when="merge_right">' +
        '<path d="M14 20V5"/><polyline points="10 9 14 5 18 9"/>' +
        '<path d="M6 19c2-2 4-4 8-8"/>' +
      '</g>' +
      '<g ng-switch-when="roundabout">' +
        '<circle cx="12" cy="11" r="4"/>' +
        '<path d="M12 20v-5"/><path d="M15 8.5L19 5"/><polyline points="15 5 19 5 19 9"/>' +
      '</g>' +
      '<g ng-switch-when="arrive">' +
        '<path d="M12 21s-6-5.2-6-10a6 6 0 1 1 12 0c0 4.8-6 10-6 10z"/>' +
        '<circle cx="12" cy="11" r="2.2" fill="currentColor" stroke="none"/>' +
      '</g>' +
      '<g ng-switch-default><path d="M12 20V5"/><polyline points="7 10 12 5 17 10"/></g>' +
    '</svg>'
  }

  // Crisp pure-vector circular German/EU speed-limit SVG sign
  function speedSignSvg (sizePx) {
    return '<svg ng-if="limitBadgeText" width="' + sizePx + '" height="' + sizePx + '" viewBox="0 0 36 36" style="display:block;flex-shrink:0;">' +
      '<circle cx="18" cy="18" r="16" ng-attr-fill="{{ limitSvgFill }}" ng-attr-stroke="{{ limitSvgStroke }}" stroke-width="3.2"/>' +
      '<text x="18" y="18.6" text-anchor="middle" dominant-baseline="central" ng-attr-fill="{{ limitSvgText }}" ' +
        'font-family="Overpass, sans-serif" font-size="13.5" font-weight="800">{{ limitBadgeText }}</text>' +
    '</svg>'
  }

  // German traffic-sign-recognition badge: red ring, pulses only while overspeeding.
  var TSR_BADGE =
    '<span ng-if="tsrLabel" ng-class="{\'is-overspeed\': overspeed}" class="bng-tsr-badge" ' +
      'style="display:inline-flex;align-items:center;justify-content:center;min-width:26px;height:26px;padding:0 5px;' +
      'border-radius:7px;background:#ffffff;border:2.5px solid #d92d20;color:#111827;' +
      'font-size:10px;font-weight:800;line-height:1;white-space:nowrap;' + NUM + '">{{ tsrLabel }}</span>'

  // Compact unobtrusive chrome controls (view-mode badge + mute toggle) — edge/hover tucked so turn cards stay spacious
  var CTRL_BAR =
    '<div class="bng-nav-ctrls">' +
      '<button type="button" class="bng-nav-ctrl-btn" ng-click="cycleDesign($event)" title="Switch navigation HUD design (Maps / Minimap / Advisor)">' +
        '<span>{{ designBadge }}</span>' +
      '</button>' +
      '<button type="button" class="bng-nav-ctrl-btn bng-nav-ctrl-icon" ng-class="{\'is-muted\': !nav.chimeEnabled}" ng-click="toggleChime($event)" title="{{ nav.chimeEnabled ? \'Mute turn chimes\' : \'Enable turn chimes\' }}">' +
        '<svg ng-if="nav.chimeEnabled" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">' +
          '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/>' +
        '</svg>' +
        '<svg ng-if="!nav.chimeEnabled" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">' +
          '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="22" y1="9" x2="16" y2="15"/><line x1="16" y1="9" x2="22" y2="15"/>' +
        '</svg>' +
      '</button>' +
    '</div>'

  var STYLE_BLOCK =
    '<style>' +
      '@keyframes bngTsrPulse{0%{opacity:1}50%{opacity:0.4}100%{opacity:1}}' +
      '.bng-tsr-badge.is-overspeed{animation:bngTsrPulse 0.8s ease-in-out infinite;}' +
      '.bng-nav-root{--nav-accent:#FF6600;--nav-blue:#3B82F6;--nav-exit:#005AA9;--nav-radius:14px;--nav-pill-radius:12px;--nav-blur:blur(18px) saturate(160%);width:100%;height:100%;display:flex;flex-direction:column;overflow:hidden;box-sizing:border-box;background:transparent;' + FONT + '}' +
      '.bng-nav-root.bng-nav-dark{--nav-glass:rgba(15,18,24,0.88);--nav-glass-strong:rgba(12,15,20,0.94);--nav-border:rgba(255,255,255,0.16);--nav-rim-hi:rgba(255,255,255,0.10);--nav-shadow:0 10px 28px rgba(0,0,0,0.52);--nav-ink:#f8fafc;--nav-ink-muted:#94a3b8;--nav-sub:rgba(255,255,255,0.06);--nav-sub-hover:rgba(255,255,255,0.15);--nav-divider:rgba(255,255,255,0.10);--nav-bezel:rgba(12,15,20,0.86);--nav-prog-track:rgba(255,255,255,0.12);}' +
      '.bng-nav-root.bng-nav-light{--nav-glass:rgba(255,255,255,0.86);--nav-glass-strong:rgba(255,255,255,0.94);--nav-border:rgba(15,23,42,0.14);--nav-rim-hi:rgba(255,255,255,0.65);--nav-shadow:0 10px 28px rgba(15,23,42,0.15);--nav-ink:#0f172a;--nav-ink-muted:#475569;--nav-sub:rgba(15,23,42,0.06);--nav-sub-hover:rgba(15,23,42,0.12);--nav-divider:rgba(15,23,42,0.10);--nav-bezel:rgba(255,255,255,0.82);--nav-prog-track:rgba(15,23,42,0.10);}' +
      '.bng-nav-glass{background:var(--nav-glass);backdrop-filter:var(--nav-blur);-webkit-backdrop-filter:var(--nav-blur);border:1px solid var(--nav-border);border-radius:var(--nav-radius);box-shadow:var(--nav-shadow),inset 0 1px 0 var(--nav-rim-hi);color:var(--nav-ink);overflow:hidden;box-sizing:border-box;}' +
      '.bng-nav-pill{background:var(--nav-glass-strong);backdrop-filter:var(--nav-blur);-webkit-backdrop-filter:var(--nav-blur);border:1px solid var(--nav-border);border-radius:var(--nav-pill-radius);box-shadow:0 6px 18px rgba(0,0,0,0.38),inset 0 1px 0 var(--nav-rim-hi);color:var(--nav-ink);box-sizing:border-box;}' +
      '.bng-nav-bezel{background:var(--nav-bezel);backdrop-filter:var(--nav-blur);-webkit-backdrop-filter:var(--nav-blur);border:1px solid var(--nav-border);border-radius:50%;box-shadow:var(--nav-shadow),inset 0 1px 0 var(--nav-rim-hi);padding:4px;box-sizing:border-box;}' +
      '.bng-nav-ctrls{display:inline-flex;align-items:center;gap:4px;flex-shrink:0;}' +
      '.bng-nav-hover-ctrls{opacity:0.42;transition:opacity 0.16s ease;}' +
      '.bng-nav-root:hover .bng-nav-hover-ctrls,.bng-nav-hover-ctrls:focus-within{opacity:1;}' +
      '.bng-nav-ring-ctrls{position:absolute;top:0;right:0;z-index:6;padding:3px;border-radius:999px;background:var(--nav-glass-strong);border:1px solid var(--nav-border);box-shadow:0 4px 12px rgba(0,0,0,0.45);backdrop-filter:var(--nav-blur);-webkit-backdrop-filter:var(--nav-blur);opacity:0.42;transition:opacity 0.16s ease;}' +
      '.bng-nav-root:hover .bng-nav-ring-ctrls,.bng-nav-ring-ctrls:focus-within{opacity:1;}' +
      '.bng-nav-ctrl-btn{height:20px;padding:0 6px;border-radius:999px;background:var(--nav-sub);color:var(--nav-ink);border:1px solid var(--nav-border);font-size:10px;font-weight:700;line-height:1;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:3px;transition:background 0.14s ease;' + FONT + NUM + '}' +
      '.bng-nav-ctrl-btn:hover{background:var(--nav-sub-hover);}' +
      '.bng-nav-ctrl-icon{width:20px;padding:0;}' +
      '.bng-nav-ctrl-btn.is-muted{color:var(--nav-ink-muted);}' +
      '.bng-nav-icon-chip{display:flex;align-items:center;justify-content:center;flex-shrink:0;color:#ffffff;border-radius:11px;background:linear-gradient(135deg,#3B82F6,#1D4ED8);box-shadow:0 2px 10px rgba(59,130,246,0.38);}' +
      '.bng-nav-icon-chip.is-exit{background:linear-gradient(135deg,#0066B3,#00427A);box-shadow:0 2px 10px rgba(0,90,169,0.42);}' +
      '.bng-nav-exit-tag{font-size:10px;font-weight:800;letter-spacing:0.06em;text-transform:uppercase;padding:2px 6px;border-radius:6px;background:var(--nav-exit);color:#ffffff;line-height:1.25;flex-shrink:0;}' +
      '.bng-nav-street-full{font-size:12.5px;font-weight:700;line-height:1.22;margin-top:4px;color:var(--nav-ink);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%;}' +
      '.bng-nav-prog{position:absolute;left:0;right:0;bottom:0;height:3px;background:var(--nav-prog-track);}' +
      '.bng-nav-prog-fill{height:100%;background:var(--nav-accent);transition:width 0.18s ease-out;}' +
      '.bng-nav-muted{color:var(--nav-ink-muted);}' +
      '.bng-nav-accent{color:var(--nav-accent);}' +
      '.bng-nav-sep{opacity:0.42;}' +
      '.bng-nav-subrow{display:flex;align-items:center;gap:6px;padding:6px 13px;font-size:11px;font-weight:600;color:var(--nav-ink-muted);border-top:1px solid var(--nav-divider);background:var(--nav-sub);}' +
      '.bng-nav-triprow{display:flex;align-items:center;gap:6px;padding:5px 13px;font-size:10.5px;color:var(--nav-ink-muted);border-top:1px solid var(--nav-divider);' + NUM + '}' +
      '.bng-nav-mm-head{flex:0 0 auto;width:100%;max-width:100%;box-sizing:border-box;}' +
      '.bng-nav-mm-body{flex:1 1 auto;min-height:0;width:100%;display:flex;align-items:center;justify-content:center;position:relative;overflow:hidden;}' +
      '.bng-nav-mm-footer{display:flex;align-items:center;justify-content:center;gap:8px;flex:0 0 auto;width:100%;max-width:100%;margin-top:0;padding:1px 0;box-sizing:border-box;}' +
    '</style>'

  return {
    template:
      '<div class="bngApp bng-nav-root" ng-class="isLightTheme ? \'bng-nav-light\' : \'bng-nav-dark\'">' +
        STYLE_BLOCK +

        // ============================================================
        // DESIGN 1: gmaps_card (Dark-First OEM Turn Card)
        // ============================================================
        '<div ng-if="nav && nav.enabled && !hidden && nav.navDesign === \'gmaps_card\'" ' +
          'class="bng-nav-glass" style="width:100%;max-height:100%;min-height:0;flex:0 1 auto;">' +

          // ACTIVE ROUTE: Spacious maneuver header (icon + distance/EXIT on top, full street below, subtle hover controls)
          '<div ng-if="nav.active" style="position:relative;padding:12px 13px 14px;">' +
            '<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;">' +
              '<div style="display:flex;align-items:center;gap:11px;min-width:0;flex:1;">' +
                '<div class="bng-nav-icon-chip" ng-class="{\'is-exit\': nav.isHighwayExit}" style="width:42px;height:42px;">' +
                  svgPaths('nav.maneuver', 26) +
                '</div>' +
                '<div style="display:flex;align-items:baseline;gap:7px;flex-wrap:wrap;min-width:0;">' +
                  '<span style="font-size:23px;font-weight:800;line-height:1.05;letter-spacing:-0.015em;' + NUM + '">{{ distText }}</span>' +
                  '<span ng-if="nav.isHighwayExit" class="bng-nav-exit-tag">EXIT</span>' +
                  '<span ng-if="nav.exitNum && !nav.isHighwayExit" class="bng-nav-exit-tag">EXIT {{ nav.exitNum }}</span>' +
                '</div>' +
              '</div>' +
              '<div class="bng-nav-hover-ctrls">' + CTRL_BAR + '</div>' +
            '</div>' +
            '<div class="bng-nav-street-full">{{ primaryTitle }}</div>' +
            '<div class="bng-nav-prog"><div class="bng-nav-prog-fill" ng-style="{width: progressPct + \'%\'}"></div></div>' +
          '</div>' +

          // ACTIVE ROUTE: Compact "Then" sub-bar
          '<div ng-if="nav.active && nav.nextManeuver" class="bng-nav-subrow">' +
            '<span style="text-transform:uppercase;font-size:9.5px;font-weight:800;letter-spacing:0.06em;">Then</span>' +
            svgPaths('nav.nextManeuver', 14) +
            '<span style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--nav-ink);">{{ nav.nextStreetName || nextActionLabel }}</span>' +
          '</div>' +

          // ACTIVE ROUTE: Telemetry footer with 36px crisp SVG speed sign
          '<div ng-if="nav.active" style="display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 13px;font-size:12.5px;border-top:1px solid var(--nav-divider);">' +
            '<div style="display:flex;align-items:center;gap:7px;min-width:0;flex-wrap:wrap;' + NUM + '">' +
              '<span class="bng-nav-accent" style="font-weight:800;">{{ etaText }}</span>' +
              '<span class="bng-nav-sep">&middot;</span>' +
              '<span style="font-weight:700;">{{ remText }}</span>' +
              '<span class="bng-nav-sep">&middot;</span>' +
              '<span class="bng-nav-muted">{{ arrivalClock }}</span>' +
            '</div>' +
            '<div style="display:flex;align-items:center;gap:6px;flex-shrink:0;">' + TSR_BADGE + speedSignSvg(36) + '</div>' +
          '</div>' +

          // ACTIVE / IDLE: Trip A footer strip
          '<div ng-if="tripDistText" class="bng-nav-triprow">' +
            '<span style="font-weight:700;color:var(--nav-ink);">Trip A {{ tripDistText }}</span>' +
            '<span class="bng-nav-sep">&middot;</span>' +
            '<span>{{ tripAvg }}</span>' +
            '<span ng-if="rangeText" class="bng-nav-sep">&middot;</span>' +
            '<span ng-if="rangeText">{{ rangeText }}</span>' +
            '<span ng-if="cameraAlertText" class="bng-nav-accent" style="margin-left:auto;font-weight:700;">{{ cameraAlertText }}</span>' +
          '</div>' +

          // IDLE CRUISE STATE
          '<div ng-if="!nav.active" style="padding:11px 13px;">' +
            '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px;">' +
              '<div style="display:flex;align-items:center;gap:6px;' + NUM + '">' +
                '<span class="bng-nav-accent" style="font-size:11px;font-weight:800;letter-spacing:0.05em;">{{ cardinalText }}</span>' +
                '<span class="bng-nav-muted" style="font-size:11px;font-weight:600;">{{ headingText }}</span>' +
                '<span class="bng-nav-sep">&middot;</span>' +
                '<span style="font-size:11px;font-weight:700;">{{ speedText }}</span>' +
              '</div>' +
              '<div class="bng-nav-hover-ctrls">' + CTRL_BAR + '</div>' +
            '</div>' +
            '<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;">' +
              '<div style="min-width:0;flex:1;">' +
                '<div style="font-size:13.5px;font-weight:700;line-height:1.25;">{{ cruiseTitle }}</div>' +
                '<div class="bng-nav-muted" style="font-size:11px;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">{{ cruiseSub }}</div>' +
              '</div>' +
              '<div style="display:flex;align-items:center;gap:6px;flex-shrink:0;">' + TSR_BADGE + speedSignSvg(36) + '</div>' +
            '</div>' +
          '</div>' +
        '</div>' +

        // ============================================================
        // DESIGN 2: round_minimap (Dark-First Vanilla-Inspired Radar + Spacious OEM Turn Card)
        // ============================================================
        '<div ng-if="nav && nav.enabled && !hidden && nav.navDesign === \'round_minimap\'" ' +
          'style="display:flex;flex-direction:column;align-items:center;gap:5px;width:100%;height:100%;min-height:0;margin:0 auto;overflow:hidden;box-sizing:border-box;">' +

          // Fixed-height Turn-by-Turn Header Card (single-line clamped street name, never grows to 2+ lines)
          '<div class="bng-nav-glass bng-nav-mm-head" ng-style="{maxWidth: headerWidth + \'px\'}" style="position:relative;">' +
            // Active Route Header
            '<div ng-if="nav.active" style="padding:8px 11px 10px;">' +
              '<div style="display:flex;align-items:center;gap:9px;min-width:0;">' +
                '<div class="bng-nav-icon-chip" ng-class="{\'is-exit\': nav.isHighwayExit}" style="width:32px;height:32px;border-radius:9px;">' +
                  svgPaths('nav.maneuver', 21) +
                '</div>' +
                '<div style="display:flex;align-items:baseline;gap:6px;flex-wrap:nowrap;min-width:0;flex:1;overflow:hidden;">' +
                  '<span style="font-size:18px;font-weight:800;line-height:1.05;letter-spacing:-0.015em;white-space:nowrap;' + NUM + '">{{ distText }}</span>' +
                  '<span ng-if="nav.isHighwayExit" class="bng-nav-exit-tag">EXIT</span>' +
                  '<span ng-if="nav.exitNum && !nav.isHighwayExit" class="bng-nav-exit-tag">EXIT {{ nav.exitNum }}</span>' +
                '</div>' +
              '</div>' +
              '<div class="bng-nav-street-full">{{ primaryTitle }}</div>' +
              '<div class="bng-nav-prog"><div class="bng-nav-prog-fill" ng-style="{width: progressPct + \'%\'}"></div></div>' +
            '</div>' +
            // Idle Cruise Compact Header
            '<div ng-if="!nav.active" style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 11px;">' +
              '<div style="display:flex;align-items:center;gap:6px;min-width:0;flex:1;font-size:11.5px;' + NUM + '">' +
                '<span class="bng-nav-accent" style="font-weight:800;letter-spacing:0.04em;">{{ cardinalText }}</span>' +
                '<span class="bng-nav-muted" style="font-weight:600;">{{ headingText }}</span>' +
                '<span class="bng-nav-sep">&middot;</span>' +
                '<span style="font-weight:700;white-space:nowrap;">{{ speedText }}</span>' +
              '</div>' +
              '<span ng-if="nav.currentHighway" class="bng-nav-muted" style="font-size:10.5px;font-weight:700;">{{ nav.currentHighway }}</span>' +
            '</div>' +
          '</div>' +

          // Flexible minimap body: flex:1 1 auto + min-height:0, circle sized to min(availableW, availableH) via ResizeObserver
          '<div class="bng-nav-mm-body">' +
            '<div style="position:relative;overflow:visible;flex:0 0 auto;transition:width 0.16s ease,height 0.16s ease;" ng-style="{width: (mapDiameter + 8) + \'px\', height: (mapDiameter + 8) + \'px\'}">' +
              '<div class="bng-nav-ring-ctrls">' + CTRL_BAR + '</div>' +
              '<div class="bng-nav-bezel" ng-style="{width: (mapDiameter + 8) + \'px\', height: (mapDiameter + 8) + \'px\'}">' +
                '<svg class="bng-nav-minimap-svg" viewBox="0 0 200 200" ' +
                  'ng-attr-width="{{ mapDiameter }}" ng-attr-height="{{ mapDiameter }}" ' +
                  'style="display:block;overflow:visible;">' +
                '<defs>' +
                  '<clipPath id="bngNavCircleClip"><circle cx="100" cy="100" r="98.5"/></clipPath>' +
                '</defs>' +
                // Dark-first obsidian disc + crisp 1px subtle metallic glass rim
                '<circle class="bng-nav-bg-circle" cx="100" cy="100" r="98.5" ng-attr-fill="{{ mmTheme.bg }}" ng-attr-stroke="{{ mmTheme.innerBorder }}" stroke-width="1"/>' +
                // Clipped vector map group
                '<g clip-path="url(#bngNavCircleClip)">' +
                  '<g class="bng-nav-world" transform="translate(100,108)">' +
                    // Road casings by class (world-space paths, non-scaling-stroke)
                    '<path class="bng-nav-rc3" fill="none" ng-attr-stroke="{{ mmTheme.rc3 }}" stroke-width="4.4" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke" d=""/>' +
                    '<path class="bng-nav-rc2" fill="none" ng-attr-stroke="{{ mmTheme.rc2 }}" stroke-width="5.2" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke" d=""/>' +
                    '<path class="bng-nav-rc1" fill="none" ng-attr-stroke="{{ mmTheme.rc1 }}" stroke-width="6.0" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke" d=""/>' +
                    '<path class="bng-nav-rc0" fill="none" ng-attr-stroke="{{ mmTheme.rc0 }}" stroke-width="7.4" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke" d=""/>' +
                    // High-contrast road hierarchy (minor #5B6675, secondary #8A96A6, primary #D2DCE8, highway #D4C38A)
                    '<path class="bng-nav-rf3" fill="none" ng-attr-stroke="{{ mmTheme.rf3 }}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke" d=""/>' +
                    '<path class="bng-nav-rf2" fill="none" ng-attr-stroke="{{ mmTheme.rf2 }}" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke" d=""/>' +
                    '<path class="bng-nav-rf1" fill="none" ng-attr-stroke="{{ mmTheme.rf1 }}" stroke-width="4.0" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke" d=""/>' +
                    '<path class="bng-nav-rf0" fill="none" ng-attr-stroke="{{ mmTheme.rf0 }}" stroke-width="5.0" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke" d=""/>' +
                    // Subtle dotted off-route connector from vehicle arrow to nearest route point
                    '<path class="bng-nav-route-conn" fill="none" stroke="#3B82F6" stroke-width="2.6" stroke-dasharray="3.5 4.5" stroke-linecap="round" opacity="0.88" vector-effect="non-scaling-stroke" d=""/>' +
                    // Vivid Navigation Blue (#3B82F6) route over dark outer casing + crisp chevrons
                    '<path class="bng-nav-route-bg" fill="none" ng-attr-stroke="{{ mmTheme.routeCasing }}" stroke-width="7.8" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke" d=""/>' +
                    '<path class="bng-nav-route-fg" fill="none" stroke="#3B82F6" stroke-width="4.8" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke" d=""/>' +
                    '<path class="bng-nav-route-chev" fill="none" stroke="rgba(255,255,255,0.96)" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke" d=""/>' +
                  '</g>' +
                  // Glowing BeamNG Signal Orange (#FF6600) player arrow (rotated by vehHeading - camHeading)
                  '<g class="bng-nav-arrow" transform="translate(100,108) rotate(0)">' +
                    '<circle cx="0" cy="0" r="13.5" fill="rgba(255,102,0,0.22)"/>' +
                    '<circle cx="0" cy="0" r="9.5" fill="rgba(255,102,0,0.34)"/>' +
                    '<path d="M 0,-11.5 Q 2.4,-5.2 8.0,6.4 Q 8.6,8.4 6.4,7.5 Q 1.7,4.7 0,4.5 Q -1.7,4.7 -6.4,7.5 Q -8.6,8.4 -8.0,6.4 Q -2.4,-5.2 0,-11.5 Z" ' +
                      'fill="#FF6600" stroke="#ffffff" stroke-width="2.0" stroke-linejoin="round"/>' +
                  '</g>' +
                  // Dark frosted North compass badge on inner rim (never overlapped by external ETA pill)
                  '<g class="bng-nav-north" transform="translate(100,14)">' +
                    '<circle cx="0" cy="0" r="9" ng-attr-fill="{{ mmTheme.northBg }}" ng-attr-stroke="{{ mmTheme.innerBorder }}" stroke-width="1"/>' +
                    '<text x="0" y="0.6" text-anchor="middle" dominant-baseline="central" fill="#FF6600" ' +
                      'font-family="Overpass, sans-serif" font-size="10" font-weight="800">N</text>' +
                  '</g>' +
                '</g>' +
              '</svg>' +
            '</div>' +
            '</div>' +
          '</div>' +

          // Pinned flex:0 0 auto footer row (Speed Limit + Dark Frosted ETA Pill) — always 100% visible
          '<div class="bng-nav-mm-footer" ng-style="{maxWidth: headerWidth + \'px\'}">' +
            '<div ng-if="limitBadgeText" style="flex-shrink:0;">' + speedSignSvg(32) + '</div>' +
            '<div class="bng-nav-pill" style="padding:4px 12px;font-size:11px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%;' + NUM + '">' +
              '<span ng-if="nav.active"><span>{{ remText }}</span> <span class="bng-nav-sep">&middot;</span> <span class="bng-nav-accent" style="font-weight:800;">{{ etaText }}</span></span>' +
              '<span ng-if="!nav.active">{{ cruiseTitle }}</span>' +
            '</div>' +
          '</div>' +
        '</div>' +

        // ============================================================
        // DESIGN 3: ets_advisor (Dark-First Cockpit Route Advisor)
        // ============================================================
        '<div ng-if="nav && nav.enabled && !hidden && nav.navDesign === \'ets_advisor\'" ' +
          'class="bng-nav-glass" style="width:100%;max-height:100%;min-height:0;flex:0 1 auto;">' +
          '<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;padding:5px 11px;background:var(--nav-sub);border-bottom:1px solid var(--nav-divider);font-size:10.5px;">' +
            '<div style="display:flex;align-items:center;gap:5px;min-width:0;' + NUM + '">' +
              '<span class="bng-nav-accent" style="font-weight:800;letter-spacing:0.05em;">{{ cardinalText }}</span>' +
              '<span class="bng-nav-muted">{{ headingText }}</span>' +
              '<span class="bng-nav-sep">&middot;</span>' +
              '<span style="max-width:140px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-weight:600;">{{ cruiseTitle }}</span>' +
            '</div>' +
            '<div class="bng-nav-hover-ctrls">' + CTRL_BAR + '</div>' +
          '</div>' +

          '<div style="display:flex;align-items:center;gap:10px;padding:10px 12px;">' +
            '<svg width="36" height="36" viewBox="0 0 36 36" style="display:block;flex-shrink:0;">' +
              '<circle cx="18" cy="18" r="16" ng-attr-fill="{{ limitSvgFill }}" ng-attr-stroke="{{ limitSvgStroke }}" stroke-width="3.2"/>' +
              '<text x="18" y="18.6" text-anchor="middle" dominant-baseline="central" ng-attr-fill="{{ limitSvgText }}" ' +
                'font-family="Overpass, sans-serif" font-size="13.5" font-weight="800">{{ limitBadgeText || "--" }}</text>' +
            '</svg>' +
            TSR_BADGE +

            '<div style="display:flex;align-items:center;gap:9px;flex:1;min-width:0;">' +
              '<div ng-if="nav.active" class="bng-nav-icon-chip" ng-class="{\'is-exit\': nav.isHighwayExit}" style="width:36px;height:36px;border-radius:9px;">' +
                svgPaths('nav.maneuver', 22) +
              '</div>' +
              '<div style="min-width:0;flex:1;">' +
                '<div ng-if="nav.active" style="display:flex;align-items:baseline;gap:6px;">' +
                  '<span style="font-size:18px;font-weight:800;line-height:1.05;' + NUM + '">{{ distText }}</span>' +
                  '<span ng-if="nav.isHighwayExit" class="bng-nav-exit-tag">EXIT</span>' +
                  '<span ng-if="nav.exitNum && !nav.isHighwayExit" class="bng-nav-exit-tag">EXIT {{ nav.exitNum }}</span>' +
                '</div>' +
                '<div ng-if="!nav.active" class="bng-nav-muted" style="font-size:11px;font-weight:700;">Cruise &middot; Free Drive</div>' +
                '<div style="font-size:12.5px;font-weight:700;line-height:1.25;margin-top:2px;white-space:normal;word-break:break-word;">{{ nav.active ? primaryTitle : cruiseSub }}</div>' +
                '<div ng-if="nav.active" style="height:2.5px;background:var(--nav-prog-track);border-radius:2px;margin-top:5px;overflow:hidden;">' +
                  '<div ng-style="{width: progressPct + \'%\'}" style="height:100%;background:var(--nav-accent);"></div>' +
                '</div>' +
              '</div>' +
            '</div>' +

            '<div style="text-align:right;flex-shrink:0;padding-left:10px;border-left:1px solid var(--nav-divider);' + NUM + '">' +
              '<div class="bng-nav-accent" style="font-size:13px;font-weight:800;">{{ nav.active ? etaText : speedText }}</div>' +
              '<div class="bng-nav-muted" style="font-size:10.5px;font-weight:600;">{{ nav.active ? remText : "CRUISE" }}</div>' +
            '</div>' +
          '</div>' +

          '<div ng-if="tripDistText || cameraAlertText" class="bng-nav-triprow">' +
            '<span ng-if="tripDistText" style="font-weight:700;color:var(--nav-ink);">Trip A {{ tripDistText }}</span>' +
            '<span ng-if="tripDistText" class="bng-nav-sep">&middot;</span>' +
            '<span ng-if="tripAvg">{{ tripAvg }}</span>' +
            '<span ng-if="rangeText" class="bng-nav-sep">&middot;</span>' +
            '<span ng-if="rangeText">{{ rangeText }}</span>' +
            '<span ng-if="cameraAlertText" class="bng-nav-accent" style="margin-left:auto;font-weight:700;">{{ cameraAlertText }}</span>' +
          '</div>' +
        '</div>' +

      '</div>',
    replace: true,
    link: function (scope, element) {
      'use strict'
      scope.nav = null
      scope.hidden = false
      scope.isLightTheme = false
      scope.distText = '--'
      scope.remText = '--'
      scope.etaText = '--'
      scope.arrivalClock = '--:--'
      scope.primaryTitle = ''
      scope.nextActionLabel = ''
      scope.cruiseTitle = 'Free Drive'
      scope.cruiseSub = 'Set a destination on Map'
      scope.progressPct = 0
      scope.designBadge = '1/3'
      scope.cardinalText = 'N'
      scope.headingText = '000°'
      scope.speedText = '0 km/h'
      scope.mapDiameter = 236
      scope.headerWidth = 244
      scope.limitBadgeText = ''
      scope.limitSvgFill = '#262b33'
      scope.limitSvgStroke = '#48515e'
      scope.limitSvgText = '#9aa2b0'
      scope.tsrLabel = ''
      scope.tsrKind = ''
      scope.overspeed = false
      scope.cameraAlertText = ''
      scope.tripDistText = ''
      scope.tripInstant = ''
      scope.tripAvg = ''
      scope.rangeText = ''

      var MM_THEMES = {
        dark: {
          bg: 'rgba(15, 18, 24, 0.88)',
          innerBorder: 'rgba(255, 255, 255, 0.16)',
          northBg: 'rgba(15, 18, 24, 0.94)',
          rc0: 'rgba(6, 8, 12, 0.94)', rc1: 'rgba(7, 9, 14, 0.92)', rc2: 'rgba(8, 10, 15, 0.88)', rc3: 'rgba(10, 12, 17, 0.84)',
          rf0: '#D4C38A', rf1: '#D2DCE8', rf2: '#8A96A6', rf3: '#5B6675',
          routeCasing: 'rgba(9, 20, 42, 0.96)'
        },
        light: {
          bg: 'rgba(232, 238, 244, 0.94)',
          innerBorder: 'rgba(15, 23, 42, 0.14)',
          northBg: 'rgba(255, 255, 255, 0.94)',
          rc0: '#d97706', rc1: '#cbd5e1', rc2: '#cbd5e1', rc3: '#cbd5e1',
          rf0: '#fbbf24', rf1: '#ffffff', rf2: '#f8fafc', rf3: '#e2e8f0',
          routeCasing: '#ffffff'
        }
      }
      scope.mmTheme = MM_THEMES.dark

      var lastChimeSeq = -1
      var audioCtx = null

      // ResizeObserver state for UI Apps editor drag-resizing (160px..360px)
      var boxW = 0
      var boxH = 0
      var resizeObs = null
      var mmBodyEl = null
      var mmBodyW = 0
      var mmBodyH = 0
      var mmBodyResizeObs = null
      var bodySyncTimer = null

      // High-FPS pose & smooth interpolation state for 60-FPS requestAnimationFrame loop
      var poseInitialized = false
      var targetPose = { x: 0, y: 0, vehHeadingRad: 0, camHeadingRad: 0, speedKph: 0 }
      var renderPose = { x: 0, y: 0, vehHeadingRad: 0, camHeadingRad: 0, speedKph: 0 }
      var rafId = null
      var lastRafMs = 0
      var lastHudTextPoseMs = 0
      var lastAppliedRoadsSeq = -1
      var latestRoads = null
      var latestRoadsSeq = -1
      var prevDesign = ''
      var svgRefs = null

      var ACTION_LABELS = {
        turn_left: 'Turn left',
        turn_right: 'Turn right',
        slight_left: 'Keep left',
        slight_right: 'Keep right',
        sharp_left: 'Sharp left',
        sharp_right: 'Sharp right',
        uturn: 'Make a U-turn',
        exit_right: 'Take exit right',
        exit_left: 'Take exit left',
        merge_left: 'Merge left',
        merge_right: 'Merge right',
        roundabout: 'Enter roundabout',
        straight: 'Continue straight',
        arrive: 'Arrive at destination'
      }

      var CARDINALS = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW']

      function unclip () {
        var el = element && element[0]
        var host = el && el.closest ? el.closest('.ui-app-host') : null
        if (host) host.style.overflow = 'visible'
      }

      function formatDist (m, units) {
        var val = Math.max(0, Number(m) || 0)
        if (units === 'imperial') {
          var ft = val * 3.28084
          if (ft < 1000) return Math.max(10, Math.round(ft / 10) * 10) + ' ft'
          var mi = val / 1609.344
          return (mi >= 10 ? Math.round(mi) : mi.toFixed(1)) + ' mi'
        }
        if (val < 1000) {
          if (val >= 100) return (Math.round(val / 10) * 10) + ' m'
          if (val >= 20) return (Math.round(val / 5) * 5) + ' m'
          return Math.round(val) + ' m'
        }
        var km = val / 1000
        return (km >= 10 ? Math.round(km) : km.toFixed(1)) + ' km'
      }

      function formatEta (sec) {
        var s = Math.max(0, Math.round(Number(sec) || 0))
        if (s < 60) return '< 1 min'
        var mins = Math.round(s / 60)
        if (mins < 60) return mins + ' min'
        var h = Math.floor(mins / 60)
        var r = mins % 60
        return h + 'h ' + (r < 10 ? '0' : '') + r + 'm'
      }

      function formatArrival (sec) {
        var d = new Date(Date.now() + Math.max(0, Number(sec) || 0) * 1000)
        var hh = d.getHours()
        var mm = d.getMinutes()
        return (hh < 10 ? '0' : '') + hh + ':' + (mm < 10 ? '0' : '') + mm
      }

      function formatHeadingFields (hdgDeg, speedKph, units) {
        var hdg = ((Number(hdgDeg) || 0) % 360 + 360) % 360
        scope.headingText = (hdg < 10 ? '00' : (hdg < 100 ? '0' : '')) + Math.round(hdg) + '°'
        scope.cardinalText = CARDINALS[Math.round(hdg / 45) % 8]
        scope.speedText = (units === 'imperial'
          ? Math.round((Number(speedKph) || 0) * 0.621371) + ' mph'
          : Math.round(Number(speedKph) || 0) + ' km/h')
      }

      function shortestAngleDiff (fromRad, toRad) {
        var diff = (toRad - fromRad) % (Math.PI * 2)
        if (diff > Math.PI) diff -= Math.PI * 2
        if (diff < -Math.PI) diff += Math.PI * 2
        return diff
      }

      function playChime (kind) {
        try {
          var Ctx = window.AudioContext || window.webkitAudioContext
          if (!Ctx) return
          if (!audioCtx) audioCtx = new Ctx()
          if (audioCtx.state === 'suspended' && audioCtx.resume) audioCtx.resume()
          var t0 = audioCtx.currentTime
          var notes = [[660, 0.0, 0.12, 0.07]]
          if (kind === 'exit_far') {
            notes = [[587.33, 0.0, 0.11, 0.06], [783.99, 0.13, 0.14, 0.07]]
          } else if (kind === 'exit_near') {
            notes = [[783.99, 0.0, 0.09, 0.08], [987.77, 0.11, 0.13, 0.09]]
          } else if (kind === 'arrive') {
            notes = [[523.25, 0.0, 0.12, 0.07], [659.25, 0.14, 0.18, 0.08]]
          }
          for (var i = 0; i < notes.length; i++) {
            var n = notes[i]
            var osc = audioCtx.createOscillator()
            var gain = audioCtx.createGain()
            osc.type = 'sine'
            osc.frequency.setValueAtTime(n[0], t0 + n[1])
            gain.gain.setValueAtTime(0.0001, t0 + n[1])
            gain.gain.exponentialRampToValueAtTime(n[3], t0 + n[1] + 0.015)
            gain.gain.exponentialRampToValueAtTime(0.0001, t0 + n[1] + n[2])
            osc.connect(gain)
            gain.connect(audioCtx.destination)
            osc.start(t0 + n[1])
            osc.stop(t0 + n[1] + n[2] + 0.02)
          }
        } catch (e) {}
      }

      function ensureSvgRefs () {
        if (svgRefs && svgRefs.svg && svgRefs.svg.isConnected) return svgRefs
        var el = element && element[0]
        if (!el) return null
        var svg = el.querySelector('.bng-nav-minimap-svg')
        if (!svg) return null
        svgRefs = {
          svg: svg,
          world: svg.querySelector('.bng-nav-world'),
          arrow: svg.querySelector('.bng-nav-arrow'),
          north: svg.querySelector('.bng-nav-north'),
          rc: [
            svg.querySelector('.bng-nav-rc0'),
            svg.querySelector('.bng-nav-rc1'),
            svg.querySelector('.bng-nav-rc2'),
            svg.querySelector('.bng-nav-rc3')
          ],
          rf: [
            svg.querySelector('.bng-nav-rf0'),
            svg.querySelector('.bng-nav-rf1'),
            svg.querySelector('.bng-nav-rf2'),
            svg.querySelector('.bng-nav-rf3')
          ],
          routeConn: svg.querySelector('.bng-nav-route-conn'),
          routeBg: svg.querySelector('.bng-nav-route-bg'),
          routeFg: svg.querySelector('.bng-nav-route-fg'),
          routeChev: svg.querySelector('.bng-nav-route-chev')
        }
        lastAppliedRoadsSeq = -1
        return svgRefs
      }

      // Rebuild world-space vector road <path> geometry immediately on road feed updates
      function rebuildRoadPaths (refs, roads) {
        var buckets = [[], [], [], []]
        if (Array.isArray(roads) && roads.length >= 5) {
          for (var i = 0; i < roads.length; i += 5) {
            var cls = roads[i + 4]
            var b = cls === 0 ? 0 : (cls === 1 ? 1 : (cls === 2 ? 2 : 3))
            // World ENU (x East, y North) -> SVG (x, -y) so +Y North points UP
            buckets[b].push('M' + roads[i] + ',' + (-roads[i + 1]) + 'L' + roads[i + 2] + ',' + (-roads[i + 3]))
          }
        }
        for (var c = 0; c < 4; c++) {
          var d = buckets[c].join('')
          if (refs.rc[c]) refs.rc[c].setAttribute('d', d)
          if (refs.rf[c]) refs.rf[c].setAttribute('d', d)
        }
      }

      function applyRoadSnapshot (seq, roads) {
        if (Array.isArray(roads)) {
          latestRoads = roads
          latestRoadsSeq = Number(seq) || (latestRoadsSeq + 1)
          var refs = ensureSvgRefs()
          if (refs) {
            lastAppliedRoadsSeq = latestRoadsSeq
            rebuildRoadPaths(refs, latestRoads)
          }
        }
      }

      function fetchRoadsNow () {
        bngApi.engineLua('beamngEarth_turnByTurn and beamngEarth_turnByTurn.getRoads and beamngEarth_turnByTurn.getRoads() or nil', function (res) {
          if (res && Array.isArray(res.roads)) {
            applyRoadSnapshot(res.seq, res.roads)
          }
        })
      }

      // 60-FPS Pure Vector SVG update (camera-pan rotation, relative chevron, full remaining route + off-route connector)
      function updateRoundMinimapSvg () {
        var nav = scope.nav
        if (!nav || !nav.enabled || scope.hidden || nav.navDesign !== 'round_minimap') return
        var refs = ensureSvgRefs()
        if (!refs || !refs.world) return

        if (latestRoads && lastAppliedRoadsSeq !== latestRoadsSeq) {
          lastAppliedRoadsSeq = latestRoadsSeq
          rebuildRoadPaths(refs, latestRoads)
        }

        var cx = 100
        var cy = 108
        var spd = renderPose.speedKph
        var viewM = Math.max(155, Math.min(380, 155 + spd * 1.7))
        var pxPerM = 92 / viewM
        var px = renderPose.x
        var py = renderPose.y

        // Camera yaw (clockwise from North): rotate SVG world group COUNTER-CLOCKWISE (-camDeg)
        // so camera look direction always points straight UP (-Y in SVG).
        var camRad = nav.northUp ? 0 : renderPose.camHeadingRad
        var camDeg = (camRad * 180) / Math.PI
        var vehDeg = (renderPose.vehHeadingRad * 180) / Math.PI
        var arrowDeg = nav.northUp ? vehDeg : (vehDeg - camDeg)

        refs.world.setAttribute(
          'transform',
          'translate(' + cx + ',' + cy + ') rotate(' + (-camDeg).toFixed(2) + ') scale(' + pxPerM.toFixed(5) + ') translate(' + (-px).toFixed(2) + ',' + py.toFixed(2) + ')'
        )

        if (refs.arrow) {
          refs.arrow.setAttribute('transform', 'translate(' + cx + ',' + cy + ') rotate(' + arrowDeg.toFixed(2) + ')')
        }

        // North marker moves counter-clockwise around rim by -camRad
        if (refs.north) {
          var nx = 100 - Math.sin(camRad) * 84
          var ny = 100 - Math.cos(camRad) * 84
          refs.north.setAttribute('transform', 'translate(' + nx.toFixed(2) + ',' + ny.toFixed(2) + ')')
        }

        // Full remaining route polyline: project (px, py) onto nearest route segment with loop/overpass guard
        var rpts = nav.miniRoute
        if (refs.routeBg && refs.routeFg) {
          if (Array.isArray(rpts) && rpts.length >= 4) {
            var bestSeg = 0
            var bestDistSq = Infinity
            var bestArcS = 0
            var projX = rpts[0]
            var projY = rpts[1]
            var arcS = 0
            for (var s = 0; s < rpts.length - 2; s += 2) {
              var ax = rpts[s]
              var ay = rpts[s + 1]
              var bx = rpts[s + 2]
              var by = rpts[s + 3]
              var abx = bx - ax
              var aby = by - ay
              var l2 = abx * abx + aby * aby
              var segLen = l2 > 1e-6 ? Math.sqrt(l2) : 0
              var t = l2 > 1e-6 ? Math.max(0, Math.min(1, ((px - ax) * abx + (py - ay) * aby) / l2)) : 0
              var qx = ax + t * abx
              var qy = ay + t * aby
              var d2 = (qx - px) * (qx - px) + (qy - py) * (qy - py)
              var candArcS = arcS + t * segLen
              // Guard against cloverleaf/overpass self-crossing jumps when already locked on-route
              var farJump = bestDistSq <= 324 && (candArcS - bestArcS) > 250
              if ((!farJump && d2 < bestDistSq) || (farJump && d2 < bestDistSq * 0.25)) {
                bestDistSq = d2
                bestSeg = s
                bestArcS = candArcS
                projX = qx
                projY = qy
              }
              arcS += segLen
            }

            // Smooth snap on-route (<= 18m) or subtle dotted off-route connector (> 18m)
            var segs = []
            var connD = ''
            var chevStartX = projX
            var chevStartY = -projY
            if (bestDistSq <= 16) {
              segs.push('M' + px.toFixed(2) + ',' + (-py).toFixed(2))
              chevStartX = px
              chevStartY = -py
            } else if (bestDistSq <= 324) {
              segs.push('M' + px.toFixed(2) + ',' + (-py).toFixed(2))
              segs.push('L' + projX.toFixed(2) + ',' + (-projY).toFixed(2))
            } else {
              segs.push('M' + projX.toFixed(2) + ',' + (-projY).toFixed(2))
              connD = 'M' + px.toFixed(2) + ',' + (-py).toFixed(2) + 'L' + projX.toFixed(2) + ',' + (-projY).toFixed(2)
            }
            for (var k = bestSeg + 2; k < rpts.length; k += 2) {
              segs.push('L' + rpts[k] + ',' + (-rpts[k + 1]))
            }
            var rd = segs.join('')
            if (refs.routeConn) refs.routeConn.setAttribute('d', connD)
            refs.routeBg.setAttribute('d', rd)
            refs.routeFg.setAttribute('d', rd)

            if (refs.routeChev) {
              if (nav.routeChevrons === false) {
                refs.routeChev.setAttribute('d', '')
              } else {
                var chevSegs = []
                var chevStep = Math.max(24, viewM * 0.16)
                var chevSize = Math.max(3.6, viewM * 0.022)
                var acc = chevStep * 0.5
                var prevX = chevStartX, prevY = chevStartY
                for (var ck = bestSeg + 2; ck < rpts.length && chevSegs.length < 28; ck += 2) {
                  var nx2 = rpts[ck], ny2 = -rpts[ck + 1]
                  var cdx = nx2 - prevX, cdy = ny2 - prevY
                  var clen = Math.sqrt(cdx * cdx + cdy * cdy)
                  if (clen > 1e-3) {
                    var ux = cdx / clen, uy = cdy / clen
                    var pxv = -uy, pyv = ux
                    var cd = acc
                    while (cd <= clen && chevSegs.length < 28) {
                      var mx = prevX + ux * cd, my = prevY + uy * cd
                      var tx = mx + ux * chevSize * 0.5, ty = my + uy * chevSize * 0.5
                      var lx = mx - ux * chevSize * 0.5 + pxv * chevSize * 0.65
                      var ly = my - uy * chevSize * 0.5 + pyv * chevSize * 0.65
                      var rx = mx - ux * chevSize * 0.5 - pxv * chevSize * 0.65
                      var ry = my - uy * chevSize * 0.5 - pyv * chevSize * 0.65
                      chevSegs.push('M' + lx.toFixed(1) + ',' + ly.toFixed(1) + 'L' + tx.toFixed(1) + ',' + ty.toFixed(1) + 'L' + rx.toFixed(1) + ',' + ry.toFixed(1))
                      cd += chevStep
                    }
                    acc = cd - clen
                  }
                  prevX = nx2; prevY = ny2
                }
                refs.routeChev.setAttribute('d', chevSegs.join(''))
              }
            }
          } else {
            if (refs.routeConn) refs.routeConn.setAttribute('d', '')
            refs.routeBg.setAttribute('d', '')
            refs.routeFg.setAttribute('d', '')
            if (refs.routeChev) refs.routeChev.setAttribute('d', '')
          }
        }
      }

      function rafStep (nowMs) {
        rafId = null
        var nav = scope.nav
        if (!nav || !nav.enabled || scope.hidden || nav.navDesign !== 'round_minimap') return

        var dt = lastRafMs > 0 ? Math.min(0.1, Math.max(0.001, (nowMs - lastRafMs) / 1000)) : 0.016
        lastRafMs = nowMs

        var dx = targetPose.x - renderPose.x
        var dy = targetPose.y - renderPose.y
        if (dx * dx + dy * dy > 14400) {
          renderPose.x = targetPose.x
          renderPose.y = targetPose.y
          renderPose.vehHeadingRad = targetPose.vehHeadingRad
          renderPose.camHeadingRad = targetPose.camHeadingRad
          renderPose.speedKph = targetPose.speedKph
        } else {
          var alpha = 1 - Math.exp(-dt * 20)
          renderPose.x += dx * alpha
          renderPose.y += dy * alpha
          renderPose.vehHeadingRad += shortestAngleDiff(renderPose.vehHeadingRad, targetPose.vehHeadingRad) * alpha
          renderPose.camHeadingRad += shortestAngleDiff(renderPose.camHeadingRad, targetPose.camHeadingRad) * alpha
          renderPose.speedKph += (targetPose.speedKph - renderPose.speedKph) * alpha
        }

        updateRoundMinimapSvg()
        rafId = window.requestAnimationFrame(rafStep)
      }

      function syncRafLoop () {
        var want = !!(scope.nav && scope.nav.enabled && !scope.hidden && scope.nav.navDesign === 'round_minimap')
        if (want && !rafId) {
          lastRafMs = 0
          rafId = window.requestAnimationFrame(rafStep)
        } else if (!want && rafId) {
          window.cancelAnimationFrame(rafId)
          rafId = null
        }
      }

      function recomputeMapSize () {
        var nav = scope.nav
        var pref = Math.max(180, Math.min(320, Math.round(Number(nav && nav.minimapSize) || 236)))
        var diam = pref
        if (mmBodyW > 24 && mmBodyH > 24) {
          // The circle always fits inside the flexible minimap body: min(availableWidth, availableHeight)
          diam = Math.floor(Math.min(mmBodyW, mmBodyH)) - 8
        } else if (boxW > 80 && boxH > 80) {
          var overhead = (nav && nav.active) ? 132 : 84
          diam = Math.min(boxW - 12, boxH - overhead)
        }
        scope.mapDiameter = Math.max(120, Math.min(360, Math.round(diam)))
        scope.headerWidth = Math.max(220, Math.min(360, scope.mapDiameter + 16))
      }

      function syncMinimapBodyObserver () {
        var el = element && element[0]
        var body = (el && el.querySelector) ? el.querySelector('.bng-nav-mm-body') : null
        if (body === mmBodyEl) return
        if (mmBodyResizeObs) {
          try { mmBodyResizeObs.disconnect() } catch (e) {}
          mmBodyResizeObs = null
        }
        mmBodyEl = body
        if (!body) {
          mmBodyW = 0
          mmBodyH = 0
          return
        }
        try {
          if (typeof window.ResizeObserver === 'function') {
            mmBodyResizeObs = new window.ResizeObserver(function (entries) {
              if (!entries || !entries.length) return
              var cr = entries[0].contentRect
              if (!cr) return
              var nw = Math.round(cr.width)
              var nh = Math.round(cr.height)
              if (nw !== mmBodyW || nh !== mmBodyH) {
                mmBodyW = nw
                mmBodyH = nh
                if (!scope.$$destroyed) scope.$evalAsync(function () { recomputeMapSize() })
              }
            })
            mmBodyResizeObs.observe(body)
          }
          var rect = body.getBoundingClientRect ? body.getBoundingClientRect() : null
          if (rect) {
            mmBodyW = Math.round(rect.width)
            mmBodyH = Math.round(rect.height)
          }
        } catch (e) {}
      }

      function scheduleMinimapBodySync () {
        if (bodySyncTimer) clearTimeout(bodySyncTimer)
        bodySyncTimer = setTimeout(function () {
          bodySyncTimer = null
          if (scope.$$destroyed) return
          syncMinimapBodyObserver()
          scope.$evalAsync(function () { recomputeMapSize() })
        }, 0)
      }

      function applyNav (nav) {
        scope.nav = nav || null
        if (!nav) {
          syncRafLoop()
          return
        }

        var design = nav.navDesign || 'gmaps_card'
        scope.designBadge = design === 'gmaps_card' ? '1/3' : (design === 'round_minimap' ? '2/3' : '3/3')
        if (design === 'round_minimap' && prevDesign !== 'round_minimap') {
          fetchRoadsNow()
        }
        prevDesign = design

        // Dark-First by default (inspired by vanilla BeamNG radar), independent of full-screen mapTheme/daytime.
        var useLight = nav.hudTheme === 'light'
        scope.isLightTheme = useLight
        scope.mmTheme = useLight ? MM_THEMES.light : MM_THEMES.dark
        recomputeMapSize()

        scope.distText = formatDist(nav.distToTurnM, nav.units)
        scope.remText = formatDist(nav.remainingM, nav.units)
        scope.etaText = formatEta(nav.etaSec)
        scope.arrivalClock = formatArrival(nav.etaSec)
        scope.progressPct = Math.max(0, Math.min(100, Math.round((Number(nav.approachProgress) || 0) * 100)))

        var fallbackAction = ACTION_LABELS[nav.maneuver] || 'Continue'
        scope.primaryTitle = nav.streetName || nav.destName || fallbackAction
        scope.nextActionLabel = ACTION_LABELS[nav.nextManeuver] || ''

        scope.cruiseTitle = nav.currentStreet || nav.currentPlace || nav.coordsLabel || 'Free Drive'
        if (nav.currentStreet && nav.currentPlace) {
          scope.cruiseSub = nav.currentPlace
        } else if (nav.coordsLabel) {
          scope.cruiseSub = nav.coordsLabel
        } else {
          scope.cruiseSub = 'Set a destination on Map'
        }

        if (!poseInitialized && nav.playerX != null && nav.playerY != null) {
          poseInitialized = true
          targetPose.x = renderPose.x = Number(nav.playerX) || 0
          targetPose.y = renderPose.y = Number(nav.playerY) || 0
          var vr = Number(nav.vehHeadingRad != null ? nav.vehHeadingRad : nav.headingRad)
          if (isNaN(vr)) vr = ((Number(nav.headingDeg) || 0) * Math.PI) / 180
          var cr = Number(nav.camHeadingRad != null ? nav.camHeadingRad : vr)
          if (isNaN(cr)) cr = vr
          targetPose.vehHeadingRad = renderPose.vehHeadingRad = vr
          targetPose.camHeadingRad = renderPose.camHeadingRad = cr
          targetPose.speedKph = renderPose.speedKph = Number(nav.speedKph) || 0
        }

        formatHeadingFields(nav.headingDeg, nav.speedKph, nav.units)

        // Crisp SVG speed-limit colors
        if (nav.speedLimitUnlimited) {
          scope.limitBadgeText = '///'
          scope.limitSvgFill = '#e5e7eb'
          scope.limitSvgStroke = '#4b5563'
          scope.limitSvgText = '#374151'
        } else if (nav.speedLimitKph != null && nav.speedLimitKph > 0) {
          var dispLim = nav.units === 'imperial'
            ? Math.round(nav.speedLimitKph * 0.621371)
            : Math.round(nav.speedLimitKph)
          scope.limitBadgeText = String(dispLim)
          scope.limitSvgFill = '#ffffff'
          scope.limitSvgStroke = '#d92d20'
          scope.limitSvgText = '#111827'
        } else {
          scope.limitBadgeText = ''
          scope.limitSvgFill = useLight ? '#e2e8f0' : '#262b33'
          scope.limitSvgStroke = useLight ? '#94a3b8' : '#48515e'
          scope.limitSvgText = useLight ? '#475569' : '#9aa2b0'
        }

        // TSR sign + overspeed, upcoming camera, trip A computer
        var tsrState = nav.tsr || null
        var sign = tsrState && tsrState.sign ? tsrState.sign : null
        scope.tsrKind = sign ? (sign.kind || '') : ''
        scope.tsrLabel = sign
          ? (sign.unlimited ? 'Autobahn ∞' : (sign.label != null ? String(sign.label) : ''))
          : ''
        scope.overspeed = !!(tsrState && tsrState.overspeed && tsrState.overspeed.alert)

        var ca = nav.cameraAlert || null
        if (ca && ca.dist != null) {
          var caDist = Math.round((Number(ca.dist) || 0) / 25) * 25
          scope.cameraAlertText = (ca.kind === 'roadworks' ? 'Baustelle' : 'Blitzer') + ' ' + caDist + ' m'
        } else {
          scope.cameraAlertText = ''
        }

        var trip = nav.trip || null
        var evKind = !!(trip && trip.kind === 'ev')
        var consumptionUnit = evKind ? ' kWh/100km' : ' L/100km'
        var inst = trip ? Number(trip.instant) || 0 : 0
        scope.tripInstant = inst > 0 ? inst.toFixed(1) + consumptionUnit : '--' + consumptionUnit
        var avg = trip ? Number(trip.avg) || 0 : 0
        scope.tripAvg = avg > 0 ? avg.toFixed(1) + consumptionUnit : '--' + consumptionUnit
        var tripDist = trip && trip.a ? Number(trip.a.distKm) || 0 : 0
        scope.tripDistText = tripDist.toFixed(1) + ' km'
        scope.rangeText = (trip && trip.rangeKm != null) ? 'Range ' + Math.round(Number(trip.rangeKm) || 0) + ' km' : ''

        var seq = Number(nav.chimeSeq) || 0
        if (lastChimeSeq >= 0 && seq > lastChimeSeq && nav.chimeEnabled) {
          playChime(nav.chimeKind)
        }
        lastChimeSeq = seq

        syncRafLoop()
        scheduleMinimapBodySync()
      }

      scope.cycleDesign = function ($event) {
        if ($event && $event.stopPropagation) $event.stopPropagation()
        bngApi.engineLua('if beamngEarth_turnByTurn then beamngEarth_turnByTurn.cycleDesign() end')
      }

      scope.toggleChime = function ($event) {
        if ($event && $event.stopPropagation) $event.stopPropagation()
        var nextVal = (scope.nav && scope.nav.chimeEnabled) ? 'false' : 'true'
        bngApi.engineLua('if beamngEarth_turnByTurn then beamngEarth_turnByTurn.setChimeEnabled(' + nextVal + ') end')
      }

      unclip()
      if (typeof window.ResizeObserver === 'function' && element && element[0]) {
        try {
          resizeObs = new window.ResizeObserver(function (entries) {
            if (!entries || !entries.length) return
            var cr = entries[0].contentRect
            if (!cr) return
            var nw = Math.round(cr.width)
            var nh = Math.round(cr.height)
            if (nw !== boxW || nh !== boxH) {
              boxW = nw
              boxH = nh
              scope.$evalAsync(function () { recomputeMapSize() })
            }
          })
          resizeObs.observe(element[0])
        } catch (e) {}
      }
      bngApi.engineLua('if beamngEarth_core then beamngEarth_core.hudApp("nav", true) end')
      bngApi.engineLua('beamngEarth_turnByTurn and beamngEarth_turnByTurn.uiState and beamngEarth_turnByTurn.uiState() or nil', function (st) {
        if (st && typeof st === 'object') {
          scope.$evalAsync(function () { applyNav(st) })
        }
      })
      fetchRoadsNow()

      // Instant full-coverage road geometry push from Lua (0-frame lag on new tiles or > 35 m movement)
      scope.$on('BeamNGEarthNavRoads', function (_, msg) {
        if (!msg || !Array.isArray(msg.roads)) return
        applyRoadSnapshot(msg.seq, msg.roads)
      })

      scope.$on('BeamNGEarthHud', function (_, data) {
        if (!data) return
        scope.$evalAsync(function () {
          scope.hidden = !!data.hidden
          applyNav(data.nav)
        })
      })

      scope.$on('BeamNGEarthNavPose', function (_, pose) {
        if (!pose) return
        targetPose.x = Number(pose.x) || 0
        targetPose.y = Number(pose.y) || 0
        var vr = Number(pose.vehHeadingRad != null ? pose.vehHeadingRad : pose.headingRad) || 0
        var cr = Number(pose.camHeadingRad != null ? pose.camHeadingRad : vr)
        if (isNaN(cr)) cr = vr
        targetPose.vehHeadingRad = vr
        targetPose.camHeadingRad = cr
        targetPose.speedKph = Number(pose.speedKph) || 0
        if (!poseInitialized) {
          poseInitialized = true
          renderPose.x = targetPose.x
          renderPose.y = targetPose.y
          renderPose.vehHeadingRad = targetPose.vehHeadingRad
          renderPose.camHeadingRad = targetPose.camHeadingRad
          renderPose.speedKph = targetPose.speedKph
        }
        var now = Date.now()
        if (scope.nav && (now - lastHudTextPoseMs) >= 80) {
          lastHudTextPoseMs = now
          scope.$evalAsync(function () {
            formatHeadingFields(pose.headingDeg, pose.speedKph, scope.nav && scope.nav.units)
          })
        }
      })

      scope.$on('$destroy', function () {
        if (resizeObs) {
          try { resizeObs.disconnect() } catch (e) {}
          resizeObs = null
        }
        if (mmBodyResizeObs) {
          try { mmBodyResizeObs.disconnect() } catch (e) {}
          mmBodyResizeObs = null
        }
        if (bodySyncTimer) {
          clearTimeout(bodySyncTimer)
          bodySyncTimer = null
        }
        if (rafId) {
          window.cancelAnimationFrame(rafId)
          rafId = null
        }
        bngApi.engineLua('if beamngEarth_core then beamngEarth_core.hudApp("nav", false) end')
        if (audioCtx && audioCtx.close) {
          try { audioCtx.close() } catch (e) {}
        }
      })
    }
  }
}])
