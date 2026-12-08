"""Pure visit/presence policy: no database involved."""
from datetime import datetime, timedelta

from aegis.domain.observations import Detection
from aegis.domain.sightings import PriorSighting, decide_presence_start, decide_visit, entity_key

GAP = timedelta(minutes=30)
T0 = datetime(2026, 12, 6, 10, 0)


def test_entity_key_is_type_label_colour():
    assert entity_key(Detection(object_type="vehicle", label="truck", colour="blue")) == "vehicle:truck:blue"
    assert entity_key(Detection(object_type="person", label="person")) == "person:person:"


def test_first_sighting_starts_visit_one():
    v = decide_visit(T0, None, highest_visit_today=0, gap=GAP)
    assert (v.visit_no, v.visit_start, v.is_new_visit) == (1, T0, True)


def test_sighting_within_gap_continues_the_visit():
    prev = PriorSighting(T0, visit_no=2, visit_start=T0 - timedelta(minutes=5))
    v = decide_visit(T0 + GAP, prev, highest_visit_today=2, gap=GAP)      # exactly on the gap
    assert (v.visit_no, v.visit_start, v.is_new_visit) == (2, prev.visit_start, False)


def test_sighting_after_gap_starts_the_next_visit():
    prev = PriorSighting(T0, visit_no=1, visit_start=T0)
    later = T0 + GAP + timedelta(seconds=1)
    v = decide_visit(later, prev, highest_visit_today=3, gap=GAP)
    assert (v.visit_no, v.visit_start, v.is_new_visit) == (4, later, True)


def test_presence_continues_only_within_gap():
    start = T0 - timedelta(minutes=4)
    assert decide_presence_start(T0, (T0 - timedelta(minutes=1), start), GAP) == start
    assert decide_presence_start(T0, (T0 - timedelta(minutes=31), start), GAP) == T0
    assert decide_presence_start(T0, None, GAP) == T0
