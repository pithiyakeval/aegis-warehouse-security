"""UI-1 foundations without a browser: design tokens, primitives, the cached evidence reader,
the Incident Intelligence view models and the session-only simulation review."""
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aegis.core.exceptions import AegisError, EvidenceNotFoundError
from aegis.domain.incidents.review import ReviewStatus
from aegis.interfaces.dashboard.components import primitives
from aegis.interfaces.dashboard.evidence_reader import DOSSIER_CACHE, EvidenceReader
from aegis.interfaces.dashboard.incident_views import (
    MAX_PER_COLUMN,
    IncidentFilter,
    apply_filter,
    coverage,
    evidence_graph,
    filter_options,
    incident_rows,
    queue_key,
    summarise,
    timeline,
)
from aegis.interfaces.dashboard.session_review import SessionReview, SessionReviewError
from aegis.interfaces.dashboard.styles import stylesheet
from aegis.interfaces.dashboard.styles.tokens import (
    CHART_CATEGORICAL,
    COLOR,
    SEVERITY_COLOR,
    SEVERITY_GLYPH,
    contrast,
)

DASHBOARD = Path(__file__).resolve().parents[2] / "src" / "aegis" / "interfaces" / "dashboard"
SURFACES = ("bg", "surface-1", "surface-2")


# ---------------------------------------------------------------- tokens
@pytest.mark.parametrize("text", ["text-primary", "text-secondary", "text-tertiary", "accent-text"])
@pytest.mark.parametrize("surface", SURFACES)
def test_text_tokens_meet_wcag_aa_on_every_surface(text, surface):
    assert contrast(COLOR[text], COLOR[surface]) >= 4.5


@pytest.mark.parametrize("token", ["sev-critical", "sev-high", "sev-medium", "sev-low", "state-ok",
                                   "state-attention", "state-error", "state-offline", "prov-simulated",
                                   "prov-model", "accent", "focus"])
@pytest.mark.parametrize("surface", SURFACES)
def test_markers_and_focus_meet_the_non_text_contrast_minimum(token, surface):
    assert contrast(COLOR[token], COLOR[surface]) >= 3.0


def test_primary_button_text_is_readable_on_amber():
    assert contrast(COLOR["on-accent"], COLOR["accent"]) >= 4.5


def test_amber_is_for_interaction_only():
    amber = {COLOR[k].upper() for k in ("accent", "accent-hover", "accent-text", "focus")}
    assert not amber & {c.upper() for c in SEVERITY_COLOR.values()}
    assert not amber & {c.upper() for c in CHART_CATEGORICAL}
    assert not amber & {COLOR[k].upper() for k in COLOR if k.startswith(("state-", "prov-"))}


def test_every_severity_has_a_distinct_glyph_and_colour():
    assert set(SEVERITY_GLYPH) == set(SEVERITY_COLOR) == {"CRITICAL", "HIGH", "MEDIUM", "LOW"}
    assert len(set(SEVERITY_GLYPH.values())) == len(set(SEVERITY_COLOR.values())) == 4


def test_the_stylesheet_uses_tokens_not_raw_colours():
    css = (DASHBOARD / "styles" / "aegis.css").read_text(encoding="utf-8")
    body = css.split("/* ---- INTERIM", 1)[0]          # interim Streamlit overrides are listed apart
    assert not re.findall(r"#[0-9A-Fa-f]{6}\b", body)
    assert stylesheet().startswith(":root{--bg:")


def test_fonts_are_self_hosted_with_their_licences():
    fonts = DASHBOARD / "static" / "fonts"
    assert {p.name for p in fonts.glob("*.txt")} == {"OFL-Inter.txt", "OFL-JetBrainsMono.txt"}
    assert len(list(fonts.glob("inter-*.woff2"))) == 3
    assert len(list(fonts.glob("jetbrains-mono-*.woff2"))) == 3


# ---------------------------------------------------------------- primitives
def test_primitives_escape_untrusted_text():
    hostile = '<img src=x onerror=alert(1)>"'
    for html in (primitives.id_ref(hostile), primitives.state_badge(hostile), primitives.prov_tag(hostile),
                 primitives.kv_html([(hostile, primitives.esc(hostile))]), primitives.limits_html([hostile])):
        assert "<img" not in html and "&lt;img" in html


def test_severity_badge_carries_glyph_and_label():
    html = primitives.severity_badge("CRITICAL")
    assert "◆" in html and "CRITICAL" in html and 'aria-hidden="true"' in html


# ---------------------------------------------------------------- evidence reader
class FakeSource:
    def __init__(self, fleet):
        self.fleet, self.calls = fleet, []
        self.fail_next = False

    def fleet_incidents(self):
        self.calls.append(("fleet",))
        return self.fleet

    def incident_dossier(self, incident_id, max_frames=50):
        self.calls.append(("dossier", incident_id))
        if self.fail_next:
            self.fail_next = False
            raise EvidenceNotFoundError(incident_id)
        return f"dossier {incident_id}"

    def frame_evidence(self, frame_id):
        self.calls.append(("frame", frame_id))
        return f"frame {frame_id}"


def test_the_reader_reads_each_key_once_until_invalidated():
    clock = iter([datetime(2026, 12, 15, 9, tzinfo=UTC), datetime(2026, 12, 15, 10, tzinfo=UTC)])
    source = FakeSource("fleet")
    reader = EvidenceReader(source, clock=lambda: next(clock))
    assert reader.read_at is None and not reader.has_fleet
    for _ in range(3):
        reader.fleet(), reader.dossier("I1"), reader.frame("F1")
    assert source.calls == [("fleet",), ("dossier", "I1"), ("frame", "F1")]
    assert reader.read_at == datetime(2026, 12, 15, 9, tzinfo=UTC)
    reader.invalidate()
    assert reader.read_at is None
    reader.fleet(), reader.dossier("I1")
    assert source.calls[3:] == [("fleet",), ("dossier", "I1")]
    assert reader.read_at == datetime(2026, 12, 15, 10, tzinfo=UTC)


def test_the_reader_never_caches_an_error_and_bounds_its_caches():
    source = FakeSource("fleet")
    reader = EvidenceReader(source)
    source.fail_next = True
    with pytest.raises(AegisError):
        reader.dossier("I1")
    assert reader.dossier("I1") == "dossier I1"                    # read again, not a cached failure
    for n in range(DOSSIER_CACHE + 5):
        reader.dossier(f"X{n}")
    before = len(source.calls)
    reader.dossier("I1")                                           # evicted (least recently used)
    assert len(source.calls) == before + 1


def test_the_reader_exposes_no_write_method():
    public = {n for n in dir(EvidenceReader) if not n.startswith("_")}
    assert public == {"dossier", "fleet", "frame", "has_fleet", "invalidate", "read_at"}


# ---------------------------------------------------------------- view models over the seeded fleet
@pytest.fixture(scope="module")
def fleet_service(fleet_template, tmp_path_factory):
    import shutil

    from aegis.bootstrap.container import build_evidence_service, build_video_intelligence
    from aegis.core.config import Settings
    path = tmp_path_factory.mktemp("views") / "fleet.db"
    shutil.copyfile(fleet_template, path)
    store = build_video_intelligence(Settings(), database_path=str(path))
    yield build_evidence_service(store)
    store.close()


def test_queue_rows_cover_every_stored_incident_in_review_then_severity_order(fleet_service):
    fleet = fleet_service.fleet_incidents()
    rows = incident_rows(fleet)
    assert len(rows) == sum(len(m.incidents) for m in fleet.missions) == 50
    assert [queue_key(r) for r in rows] == sorted(queue_key(r) for r in rows)
    ranks = [{"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1}[r.level] for r in rows]
    assert ranks == sorted(ranks, reverse=True)                    # every review is NEW in the seed
    assert summarise(rows).by_level == {"CRITICAL": 19, "HIGH": 17, "MEDIUM": 11, "LOW": 3}


def test_filters_combine_and_text_search_covers_ids_and_reason(fleet_service):
    fleet = fleet_service.fleet_incidents()
    rows = incident_rows(fleet)
    critical_gate = apply_filter(rows, IncidentFilter(levels=frozenset({"CRITICAL"}), text="gate a"))
    assert critical_gate and all(r.level == "CRITICAL" and "gate a" in
                                 f"{r.title} {r.reason} {r.location}".lower() for r in critical_gate)
    assert apply_filter(rows, IncidentFilter(text="SYN-010-I003"))[0].incident_id == "AEGIS-SYN-010-I003"
    assert apply_filter(rows, IncidentFilter(source="RECORDED")) == []          # everything here is simulated
    assert not IncidentFilter().active and IncidentFilter(text=" x ").active
    opts = filter_options(fleet, rows)
    assert "AEGIS-SYN-001" in opts.missions            # a mission with no incident is still a choice
    assert apply_filter(rows, IncidentFilter(missions=frozenset({"AEGIS-SYN-001"}))) == []


def test_coverage_states_zero_incident_and_failed_missions(fleet_service):
    items = {c.mission_id: c for c in coverage(fleet_service.fleet_incidents())}
    assert items["AEGIS-SYN-001"].incidents == 0 and "no incident" in items["AEGIS-SYN-001"].note
    assert items["AEGIS-SYN-007"].status == "FAILED" and "FAILED" in items["AEGIS-SYN-007"].note


def test_timeline_is_site_time_ordered_and_complete(fleet_service):
    d = fleet_service.incident_dossier("AEGIS-SYN-006-I005")
    events = timeline(d)
    assert [e.at for e in events] == sorted(e.at for e in events)
    assert events[0].kind == "OPENED" and events[0].at == d.incident.opened_at
    assert {e.subject_id for e in events if e.kind == "RULE HIT"} == {h.hit_id for h in d.hits}
    notified = {e.subject_id for e in events if e.kind == "NOTIFICATION"}
    assert notified == {n.notification_id for n in d.notifications}


def test_the_evidence_graph_uses_only_ids_of_the_dossier(fleet_service):
    d = fleet_service.incident_dossier("AEGIS-SYN-006-I005")
    graph = evidence_graph(d)
    real = {n.id for n in graph.nodes if n.kind not in ("rule", "more")}
    assert real <= set(d.allowed_ids)
    ids = {n.id for n in graph.nodes}
    assert all(a in ids and b in ids for a, b in graph.edges)
    assert {n.id for n in graph.nodes if n.kind == "hit"} == {h.hit_id for h in d.hits}
    per_column = [sum(1 for n in graph.nodes if n.col == c and n.kind != "more") for c in range(4)]
    assert max(per_column) <= MAX_PER_COLUMN


# ---------------------------------------------------------------- session-only simulation review
def test_the_simulation_review_follows_the_stored_transition_rules():
    review = SessionReview("AEGIS-SYN-002-I001", ReviewStatus.NEW)
    assert review.choices()[0] is ReviewStatus.NEW and ReviewStatus.RESOLVED not in review.choices()
    with pytest.raises(AegisError):
        review.record("Kev", ReviewStatus.RESOLVED)                # NEW cannot jump to RESOLVED
    with pytest.raises(SessionReviewError):
        review.record("  ", ReviewStatus.ACKNOWLEDGED)
    with pytest.raises(SessionReviewError):
        review.record("Kev", ReviewStatus.NEW)                     # nothing to record
    review.record("Kev", ReviewStatus.ACKNOWLEDGED, assignee="Night shift", note="Checked the gate camera")
    review.record("Kev", ReviewStatus.ACKNOWLEDGED, note="Second look")
    assert review.status is ReviewStatus.ACKNOWLEDGED and review.assignee == "Night shift"
    assert len(review.steps) == 2 and review.stored_status is ReviewStatus.NEW
