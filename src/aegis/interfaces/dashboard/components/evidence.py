"""Evidence components for Incident Intelligence: relationship graph, evidence chain,
frame record, record inspector and provenance panel.

All of them take records (never a service), so they cannot read or write anything
themselves. Stored text (frame descriptions, reasons, facts) is escaped and shown verbatim.

The graph is a build-free Streamlit component (inline SVG). Labels are set with
``textContent`` only, never parsed as HTML. A click or Enter on a node returns its
evidence ID; the "Inspect evidence" select box beside it is the equivalent control
for keyboard-only use, screen readers and headless tests.
"""
from __future__ import annotations

import json
from collections.abc import Sequence

import streamlit as st

from aegis.application.evidence import FrameRecord, IncidentDossier
from aegis.domain.incidents.records import HitBasisRecord, IncidentNotificationRecord, RuleHitRecord
from aegis.domain.telemetry import TelemetryRecord
from aegis.interfaces.dashboard.components.primitives import (
    esc,
    id_ref,
    kv_html,
    limits_html,
    prov_tags,
    provenance_kinds,
    severity_badge,
    state_badge,
)
from aegis.interfaces.dashboard.formatting import ts_seconds, utc
from aegis.interfaces.dashboard.incident_views import EvidenceGraph

# ---------------------------------------------------------------- relationship graph
NODE_W, NODE_H, COL_W, ROW_H, TOP = 136, 26, 156, 34, 30

GRAPH_JS = """
export default function(component) {
  const { parentElement, data, setTriggerValue } = component;
  let root = parentElement.querySelector('.eg');
  if (!root) { root = document.createElement('div'); root.className = 'eg'; parentElement.appendChild(root); }
  root.replaceChildren();
  const g = data || {}; const nodes = g.nodes || []; const edges = g.edges || []; const cols = g.columns || [];
  const W = g.node_w, H = g.node_h, CW = g.col_w, RH = g.row_h, TOP = g.top;
  const NS = 'http://www.w3.org/2000/svg';
  const per = {}; const pos = {};
  nodes.forEach(n => { const i = (per[n.col] = (per[n.col] || 0) + 1) - 1; pos[n.id] = [8 + n.col * CW, TOP + i * RH]; });
  const rows = Math.max(1, ...Object.values(per));
  const width = 8 + cols.length * CW, height = TOP + rows * RH + 4;
  const svg = document.createElementNS(NS, 'svg');     // scales down to the pane, never above natural size
  svg.setAttribute('width', '100%'); svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
  svg.style.maxWidth = `${width}px`; svg.style.minWidth = `${Math.round(width * 0.72)}px`;
  svg.setAttribute('role', 'group'); svg.setAttribute('aria-label', g.label || 'Evidence relationships');
  cols.forEach((c, i) => {
    const t = document.createElementNS(NS, 'text'); t.setAttribute('class', 'colhead');
    const last = i === cols.length - 1;                // the last heading ends at its nodes' right edge
    t.setAttribute('x', 8 + i * CW + (last ? W : 0)); t.setAttribute('text-anchor', last ? 'end' : 'start');
    t.setAttribute('y', 14); t.textContent = c; svg.appendChild(t);
  });
  edges.forEach(([a, b]) => {
    if (!pos[a] || !pos[b]) return;
    const p = document.createElementNS(NS, 'path');
    const x1 = pos[a][0] + W, y1 = pos[a][1] + H / 2, x2 = pos[b][0], y2 = pos[b][1] + H / 2, m = (x1 + x2) / 2;
    p.setAttribute('d', `M${x1},${y1} C${m},${y1} ${m},${y2} ${x2},${y2}`);
    p.setAttribute('class', 'edge' + ((a === g.selected || b === g.selected) ? ' on' : '')); svg.appendChild(p);
  });
  const glyph = { CRITICAL: '\\u25C6 ', HIGH: '\\u25B2 ', MEDIUM: '\\u25CF ', LOW: '\\u25CB ' };
  nodes.forEach(n => {
    const el = document.createElementNS(NS, 'g');
    el.setAttribute('class', `node k-${n.kind}` + (n.id === g.selected ? ' sel' : '') + (n.level ? ` lv-${n.level}` : ''));
    const r = document.createElementNS(NS, 'rect');
    r.setAttribute('x', pos[n.id][0]); r.setAttribute('y', pos[n.id][1]); r.setAttribute('width', W); r.setAttribute('height', H);
    r.setAttribute('rx', 3);
    const t = document.createElementNS(NS, 'text');
    t.setAttribute('x', pos[n.id][0] + 8); t.setAttribute('y', pos[n.id][1] + 17);
    const label = (n.level ? (glyph[n.level] || '') : '') + n.label;
    t.textContent = label.length > 22 ? label.slice(0, 21) + '\\u2026' : label;   // textContent only
    const tip = document.createElementNS(NS, 'title'); tip.textContent = `${n.kind} ${n.id}`;
    el.appendChild(tip); el.appendChild(r); el.appendChild(t);
    if (n.kind !== 'more') {
      el.setAttribute('tabindex', '0'); el.setAttribute('role', 'button');
      el.setAttribute('aria-label', `Inspect ${n.kind} ${n.id}`); el.setAttribute('data-id', n.id);
      const pick = () => setTriggerValue('node', n.id);
      el.addEventListener('click', pick);
      el.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } });
    }
    svg.appendChild(el);
  });
  root.appendChild(svg);
}
"""

GRAPH_CSS = """
.eg { overflow-x: auto; padding: 4px 0 2px; }
.eg svg { display: block; }
.colhead { fill: var(--text-tertiary, #8E897F); font: 600 10px Inter, system-ui, sans-serif; letter-spacing: .12em;
           text-transform: uppercase; }
.edge { fill: none; stroke: var(--border-strong, #3A3D42); stroke-width: 1; }
.edge.on { stroke: var(--accent, #C9A45C); }
.node rect { fill: var(--surface-1, #141518); stroke: var(--border-strong, #3A3D42); }
.node text { fill: var(--text-primary, #ECE8E1); font: 11.5px 'JetBrains Mono', ui-monospace, monospace; }
.node.k-rule text, .node.k-more text { font-family: Inter, system-ui, sans-serif; }
.node.k-more rect { fill: transparent; stroke-dasharray: 3 3; }
.node.k-more text { fill: var(--text-tertiary, #8E897F); }
.node.k-telemetry rect, .node.k-frame rect { fill: var(--surface-2, #1A1C1F); }
.node.lv-CRITICAL text { fill: var(--sev-critical, #EC625A); } .node.lv-HIGH text { fill: var(--sev-high, #E07A45); }
.node.lv-MEDIUM text { fill: var(--sev-medium, #D6CF64); } .node.lv-LOW text { fill: var(--sev-low, #8C9AAB); }
.node[role=button] { cursor: pointer; }
.node[role=button]:hover rect { stroke: var(--accent, #C9A45C); }
.node:focus { outline: none; }
.node:focus rect { stroke: var(--focus, #E3C27E); stroke-width: 2; }
.node.sel rect { stroke: var(--accent, #C9A45C); stroke-width: 1.5; fill: var(--accent-subtle, #2A241A); }
"""

_graph_component = st.components.v2.component("aegis_evidence_graph", js=GRAPH_JS, css=GRAPH_CSS,
                                              isolate_styles=True)


def evidence_graph_view(graph: EvidenceGraph, *, selected: str | None, key: str, label: str) -> str | None:
    """Render the graph; return the evidence ID of a node the operator just activated (or None)."""
    data = {**graph.payload(), "selected": selected, "label": label, "node_w": NODE_W, "node_h": NODE_H,
            "col_w": COL_W, "row_h": ROW_H, "top": TOP}
    result = _graph_component(key=key, data=data, on_node_change=lambda: None)
    node = getattr(result, "node", None) if result is not None else None
    return node if isinstance(node, str) else None


def graph_summary_html(graph: EvidenceGraph) -> str:
    hidden = "; ".join(f"{n} not drawn in {col.lower()}" for col, n in graph.hidden.items())
    more = f" Listed in full below ({hidden})." if hidden else ""
    return (f'<div class="queue-meta">{len(graph.nodes)} node(s) · {len(graph.edges)} link(s), all from stored '
            f'evidence IDs.{esc(more)}</div>')


# ---------------------------------------------------------------- records
def _facts(b: HitBasisRecord) -> str:
    return esc(json.dumps(b.facts, sort_keys=True, ensure_ascii=False, default=str))


def basis_html(items: Sequence[HitBasisRecord]) -> str:
    if not items:
        return '<span class="muted">No basis records stored for this hit.</span>'
    rows = []
    for b in items:
        ref = b.telemetry_id or (f"{b.frame_id} · detection {b.detection_ordinal}" if b.detection_ordinal
                                 else b.frame_id)
        rows.append(f'<div class="row">{state_badge(b.kind.value)} {id_ref(ref)}</div>'
                    f'<div class="facts">{_facts(b)}</div>')
    return "".join(rows)


def hit_html(h: RuleHitRecord, basis: Sequence[HitBasisRecord]) -> str:
    return (f'<div class="row">{severity_badge(h.level.name)} {id_ref(h.hit_id, "rule hit")} '
            f'<span>Rule {h.rule_id} · {esc(h.rule_name)}</span> '
            f'<span class="muted mono">· {esc(ts_seconds(h.timestamp))}</span></div>'
            f'<div><b>{esc(h.title)}</b></div><div class="muted">{esc(h.reason)}</div>'
            f'<div class="row muted">Frame {id_ref(h.frame_id, "frame")} · {esc(h.location)}</div>'
            f'{basis_html(basis)}')


def evidence_chain_html(d: IncidentDossier) -> str:
    """Rule → hit → basis → frame → telemetry → notification, one step per stored record type."""
    by_hit: dict[str, list[HitBasisRecord]] = {}
    for b in d.basis:
        by_hit.setdefault(b.hit_id, []).append(b)
    i = d.incident
    rules = "".join(f'<div class="row">Rule {r} · {esc(next((h.rule_name for h in d.hits if h.rule_id == r), ""))}'
                    "</div>" for r in i.rule_ids)
    hits = "".join(f'<div style="margin-bottom:10px">{hit_html(h, by_hit.get(h.hit_id, ()))}</div>' for h in d.hits)
    frames = "".join(
        f'<div class="row">{id_ref(f.frame.frame_id, "frame")}<span class="muted mono">'
        f'{esc(ts_seconds(f.frame.timestamp))}</span><span>{esc(f.frame.location_id or "location not reported")}'
        f'</span><span class="muted">{len(f.detections)} detection(s)</span></div>' for f in d.frames)
    tel = "".join(f'<div class="row">{id_ref(t.telemetry_id, "telemetry")}<span class="muted mono">'
                  f'{esc(ts_seconds(t.timestamp))}</span><span class="muted">{esc(_tel_brief(t))}</span></div>'
                  for t in dict((t.telemetry_id, t) for f in d.frames for t in f.telemetry).values())
    notes = "".join(f'<div class="row">{id_ref(n.notification_id, "notification")}{severity_badge(n.level.name)}'
                    f'<span>{esc(n.kind.value)}: {esc(n.title)}</span><span class="muted">from {id_ref(n.hit_id)}'
                    "</span></div>" for n in d.notifications)
    none = '<span class="muted">None stored.</span>'
    steps = [("Rules", rules), (f"Rule hits ({len(d.hits)})", hits or none),
             (f"Frames ({len(d.frames)})", frames or none), ("Telemetry", tel or none),
             (f"Notifications ({len(d.notifications)})", notes or none)]
    return '<div class="chain">' + "".join(
        f'<div class="step"><div class="lbl">{esc(lbl)}</div><div class="body">{body}</div></div>'
        for lbl, body in steps) + "</div>"


def _tel_brief(t: TelemetryRecord) -> str:
    parts = [f"battery {t.battery_pct:.0f}%" if t.battery_pct is not None else "battery not recorded",
             f"altitude {t.altitude_m:.0f} m" if t.altitude_m is not None else "altitude not recorded",
             f"over {t.location_id}" if t.location_id else "zone not reported"]
    return " · ".join(parts)


def telemetry_html(t: TelemetryRecord) -> str:
    def num(v: float | None, unit: str) -> str:
        return f"{v:g}{unit}" if v is not None else "not recorded"
    return kv_html([("Telemetry", id_ref(t.telemetry_id, "telemetry")), ("Time (site)", esc(ts_seconds(t.timestamp))),
                    ("Sequence", esc(t.sequence)), ("Drone", esc(t.drone_id)),
                    ("Zone", esc(t.location_id or "not reported")),
                    ("Position", esc(f"{t.latitude:.5f}, {t.longitude:.5f}" if t.latitude is not None
                                     and t.longitude is not None else "not recorded")),
                    ("Altitude", esc(num(t.altitude_m, " m"))), ("Heading", esc(num(t.heading_deg, "°"))),
                    ("Speed", esc(num(t.speed_mps, " m/s"))), ("Battery", esc(num(t.battery_pct, "%")))], columns=2)


def frame_record_html(r: FrameRecord) -> str:
    """A stored frame: identity, time, correlation and detections (the description is shown separately)."""
    f = r.frame
    link = r.telemetry_link
    corr = (f"{state_badge(link.quality.value)} {id_ref(link.telemetry_id) if link.telemetry_id else ''} "
            f'<span class="muted">{esc(link.note)}</span>' if link else '<span class="muted">Not correlated.</span>')
    dets = ", ".join(f"{esc(d.detection.name)}{' (' + esc(d.detection.activity) + ')' if d.detection.activity else ''}"
                     f"{' · unidentified' if d.detection.unidentified else ''} {id_ref(d.detection_id)}"
                     for d in r.detections) or '<span class="muted">No detection read from this frame.</span>'
    image = esc(f.image_reference) if f.image_reference else "No image stored (text description only)"
    return (kv_html([("Frame", id_ref(f.frame_id, "frame")), ("Time (site)", esc(ts_seconds(f.timestamp))),
                     ("Frame no.", esc(f.frame_number)), ("Location", esc(f.location_id or "not reported")),
                     ("Source", esc(f.source_id)), ("Image", image), ("Telemetry", corr),
                     ("Detections", dets)], columns=1) + limits_html(r.limitations))


def notification_html(n: IncidentNotificationRecord) -> str:
    return kv_html([("Notification", id_ref(n.notification_id)), ("Kind", esc(n.kind.value)),
                    ("Level", severity_badge(n.level.name)), ("Time (site)", esc(ts_seconds(n.timestamp))),
                    ("Title", esc(n.title)), ("Recommendation", esc(n.recommendation)),
                    ("From hit", id_ref(n.hit_id)), ("Frame", id_ref(n.frame_id))])


def provenance_html(d: IncidentDossier) -> str:
    p, a = d.provenance, d.analysis
    rows = [("Tags", prov_tags(provenance_kinds(p))), ("Source", esc(p.source.value)),
            ("Producer", esc(p.producer)),
            ("Perception", esc(f"{p.perception_method} · {p.perception_modality.value}" if p.perception_method
                               and p.perception_modality else "none")),
            ("Analysis", esc(f"version {a.analysis_version} · analysed {utc(a.analysed_at)}")),
            ("Analysis counts", esc(f"{a.frame_count} frames · {a.detection_count} detections · {a.hit_count} hits "
                                    f"· {a.incident_count} incidents · {a.notification_count} notifications")),
            ("Settings fingerprint", f'<span class="facts">{esc(a.config_fingerprint)}</span>'),
            ("Evidence fingerprint", f'<span class="facts">{esc(a.evidence_fingerprint)}</span>'),
            ("Dossier fingerprint", f'<span class="facts">{esc(d.fingerprint)}</span>'),
            ("Evidence IDs", esc(f"{len(d.allowed_ids)} in this dossier")),
            ("Complete", esc("No: truncated (see limitations)" if d.truncated else "Yes"))]
    return kv_html(rows) + '<div class="eyebrow" style="margin-top:10px">Limitations</div>' + limits_html(d.limitations)
