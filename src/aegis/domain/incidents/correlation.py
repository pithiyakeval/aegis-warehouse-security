"""Incident manager: many rule hits -> ONE incident -> only useful notifications.

Problem it solves: a person standing at the gate for 6 minutes makes rule 2 fire
on every frame. The owner must get ONE alert, not four.

How:
  - Every hit has an `incident_key` ("what, where"), e.g. "person:Gate A".
  - A hit whose key already has an OPEN incident joins it instead of creating a
    new alert.
  - The owner is notified only when something NEW is learned:
        NEW        the incident opens
        ESCALATED  it became more serious (e.g. HIGH -> CRITICAL)
        UPDATED    a different rule now also applies (new information)
    The same rule firing again on the next frame is silent (just counted).
  - An incident CLOSES after a quiet spell with no hits. Hazards (smoke/fire)
    wait much longer, because a drone that patrols away from smoke has not
    proven the smoke is gone.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from aegis.domain.incidents.entities import Incident, Notification
from aegis.domain.security_rules.entities import Level, RuleHit


class IncidentManager:
    def __init__(self, close_after_minutes: int = 10,
                 hazard_close_after_minutes: int = 60):
        self.close_after = timedelta(minutes=close_after_minutes)
        self.hazard_close_after = timedelta(minutes=hazard_close_after_minutes)
        self.incidents: list[Incident] = []
        self._open: dict[str, Incident] = {}
        self._next_id = 1

    # ------------------------------------------------------------------
    def _gap_for(self, key: str) -> timedelta:
        return self.hazard_close_after if key.startswith("hazard:") else self.close_after

    def _close_stale(self, now: datetime) -> None:
        for key, inc in list(self._open.items()):
            if now - inc.last_seen > self._gap_for(key):
                inc.status = "closed"
                inc.closed_at = now
                del self._open[key]

    def process(self, hits: list[RuleHit], now: datetime) -> list[Notification]:
        """Feed ONE frame's hits (maybe none). Returns notifications to send."""
        self._close_stale(now)

        groups: dict[str, list[RuleHit]] = {}
        for h in hits:
            groups.setdefault(h.incident_key, []).append(h)

        notes: list[Notification] = []
        for key, group in groups.items():
            group.sort(key=lambda h: (-int(h.level), h.rule_id))   # most serious first
            top = group[0]
            inc = self._open.get(key)

            if inc is None:                                         # ---- NEW
                inc = Incident(
                    id=self._next_id, key=key, location=top.location,
                    level=top.level, title=top.title, reason=top.reason,
                    recommendation=top.recommendation,
                    opened_at=now, last_seen=now,
                    rules={h.rule_id for h in group},
                )
                self._next_id += 1
                self.incidents.append(inc)
                self._open[key] = inc
                inc.timeline.append(f"{now:%H:%M} opened: {top.title}")
                self._add_evidence(inc, group)
                notes.append(self._note("NEW", inc, now, top))
                continue

            inc.observations += 1
            inc.last_seen = now
            self._add_evidence(inc, group)
            new_rules = {h.rule_id for h in group} - inc.rules

            if top.level > inc.level:                               # ---- ESCALATED
                inc.level = top.level
                inc.title, inc.reason = top.title, top.reason
                inc.recommendation = top.recommendation
                inc.timeline.append(f"{now:%H:%M} escalated to {top.level.name}: {top.title}")
                notes.append(self._note("ESCALATED", inc, now, top))
            elif new_rules:                                         # ---- UPDATED
                newest = next(h for h in group if h.rule_id in new_rules)
                inc.timeline.append(f"{now:%H:%M} update: {newest.title}")
                notes.append(self._note("UPDATED", inc, now, newest))
            # else: same rule again -> silent, just counted

            inc.rules |= {h.rule_id for h in group}
        return notes

    @staticmethod
    def _add_evidence(inc: Incident, group: list[RuleHit]) -> None:
        for h in group:
            if h.frame_id is not None and h.frame_id not in inc.evidence_frame_ids:
                inc.evidence_frame_ids.append(h.frame_id)

    @staticmethod
    def _note(kind: str, inc: Incident, now: datetime, hit: RuleHit) -> Notification:
        return Notification(kind, inc.id, now, inc.level,
                            hit.title, hit.reason, hit.recommendation, hit.frame_id, trigger=hit)

    # ------------------------------------------------------------------
    def open_incidents(self) -> list[Incident]:
        return [i for i in self.incidents if i.status == "open"]

    def search(self, location: str | None = None, min_level: Level | None = None,
               start: datetime | None = None, end: datetime | None = None,
               status: str | None = None) -> list[Incident]:
        """'Any suspicious activity near Gate A?' -> search(location='Gate A', min_level=Level.HIGH)"""
        found = []
        for inc in self.incidents:
            if location and inc.location != location:
                continue
            if min_level and inc.level < min_level:
                continue
            if start and inc.last_seen < start:
                continue
            if end and inc.opened_at > end:
                continue
            if status and inc.status != status:
                continue
            found.append(inc)
        return found
