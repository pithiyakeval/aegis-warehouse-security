"""The rule catalogue shown in the dashboard matches the rules the engine actually raises."""
from aegis.bootstrap.container import build_demo_pipeline, demo_observations
from aegis.domain.security_rules.engine import FRAME_RULES, RULE_CATALOGUE, SIGHTING_RULES


def test_one_catalogue_entry_per_rule_function():
    assert len(RULE_CATALOGUE) == len(SIGHTING_RULES) + len(FRAME_RULES)
    assert sorted(r.rule_id for r in RULE_CATALOGUE) == list(range(1, len(RULE_CATALOGUE) + 1))


def test_every_hit_of_the_demo_day_matches_its_catalogue_entry():
    p = build_demo_pipeline()
    p.run(demo_observations())
    catalogue = {r.rule_id: r for r in RULE_CATALOGUE}
    hits = [h for f in p.frames for h in f.hits]
    assert hits
    for h in hits:
        assert (h.rule_name, h.level) == (catalogue[h.rule_id].name, catalogue[h.rule_id].level)
