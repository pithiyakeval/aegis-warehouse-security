"""Rule basis over the whole scripted day: every hit has a basis, every notification
names a hit of its own frame, and the day's results are unchanged."""
from aegis.domain.incidents.correlation import IncidentManager
from aegis.domain.security_rules.basis import BASIS_KINDS, rule_basis
from aegis.domain.security_rules.engine import evaluate
from aegis.domain.security_rules.entities import DEFAULT
from aegis.infrastructure.database.sqlite.observation_repository import SQLiteObservationRepository
from aegis.infrastructure.perception.keyword_reader import read_observation
from aegis.infrastructure.simulation.demo_scenario import build_day_story


def test_every_hit_and_notification_of_the_scripted_day_has_its_provenance():
    memory, manager = SQLiteObservationRepository(), IncidentManager()
    hits_seen = notes_seen = 0
    for obs in build_day_story():
        parsed = read_observation(obs)
        frame_id, sightings = memory.save_frame(parsed)
        hits = evaluate(parsed, sightings, DEFAULT, frame_id=frame_id)
        for hit in hits:
            basis = rule_basis(hit, parsed, sightings, DEFAULT)
            assert tuple(item.kind for item in basis) == BASIS_KINDS[hit.rule_id]
            for item in basis:
                if (i := item.detection_index) is not None:
                    assert sightings[i].detection == parsed.detections[i]
        for note in manager.process(hits, parsed.timestamp):
            assert any(note.trigger is h for h in hits)
            assert note.trigger is not None and note.frame_id == note.trigger.frame_id == frame_id
            assert (note.title, note.reason) == (note.trigger.title, note.trigger.reason)
            notes_seen += 1
        hits_seen += len(hits)
    assert (hits_seen, notes_seen, len(manager.incidents)) == (9, 6, 5)    # the documented day
