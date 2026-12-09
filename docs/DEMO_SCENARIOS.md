# AI analyst: demonstration scenarios

Four questions demonstrate the analyst. Each was run twice:

- **Real run:** the real local model (`ministral-3:3b` via Ollama 0.40.21), real tools, on a
  scratch copy of the project database holding the simulated mission `AEGIS-DEMO-001`
  (24 frames, 45 telemetry records), analysed by the deterministic pipeline (3 stored incidents:
  I001 HIGH Gate A, I002 CRITICAL Zone C, I003 MEDIUM Zone D). Run on 2026-12-09.
- **Automated test:** `tests/analyst/test_scenarios.py`, with a scripted model that decides
  from the tool results it receives, so the same flow is checked on every test run.

Nothing in the code is specific to these questions. The answers below are copied from the
real run output; "Checked" notes compare them with the stored records.

**Hardware:** a CPU-only laptop (no supported GPU). Prompt processing about 36 tokens/s
uncached, generation about 5.5 tokens/s. `AEGIS_LLM_TIMEOUT_SECONDS=300` was used, because the
first request of a question reads the whole prompt and takes longer than the default 90 s
here. The times below are wall-clock for the whole question.

To reproduce: start Ollama, load and analyse the demo mission (see
[DEPLOYMENT.md](DEPLOYMENT.md)), open **AI analyst**, and press the four example buttons in
order. A, B and C are independent; D is a follow-up and needs an earlier answer in the same
conversation.

---

## A. Gate A investigation

**Question:** "Investigate Gate A. What happened there, when, and how serious was it?"

**Real run:** 369 s, 4 rounds, 6 tool calls by the model.

| Round | Requested by | Tool | Arguments (abridged) | Evidence IDs returned |
|---|---|---|---|---|
| 0 | agent | `get_mission_summary` | — | 9 |
| 1 | model | `search_frames` | query "Gate A", 00:30–00:54 | 2 |
| 2 | model | `search_frames` ×3 | queries "vehicle", "unknown", "person" | 6, 2, 8 |
| 3 | model | `get_incident_details` | `AEGIS-DEMO-001-I001` | 6 |
| 4 | model | `search_telemetry` | around 00:37:00 ± 30 s | 3 |

**Answer:** "An unidentified white van was detected at Gate A at 00:37, triggering a
HIGH-severity incident. The van was parked outside working hours, prompting the rule 'Unknown
vehicle after hours.'"

| Severity | Finding | Time | Evidence |
|---|---|---|---|
| HIGH | Unknown vehicle at Gate A | 2026-12-08T00:37:07 | `…-F012811` (frame), `…-F012811-H01` (rule hit), `…-I001` (incident), `…-T000015` (telemetry) |

Recommendations: check the van against the gate log or delivery schedule; log the incident
and assign a review; consider alerts for vehicles outside operating hours; check telemetry
for location consistency. Removed citations: none. Confidence 0.9. Model notes included
"No visual recognition or license plate data was available; the detection relied solely on
simulated text descriptions."

**Checked:** frame F012811 (00:37:07, Gate A) reads "An unknown white van parked near the
main gate with headlights off"; incident I001 is HIGH, "Unknown vehicle at Gate A, 00:37". All
four cited IDs were retrieved by tools. **One interpretation error:** the finding's
explanation calls 22:00–05:00 the property's "working hours". In AEGIS's rule configuration
that window is the *after-hours* (night) period. The stored incident and every citation are
correct; the model inverted the wording. This is why model text is labelled as
interpretation.

---

## B. Repeated vehicles or people

**Question:** "Were any vehicles or people seen repeatedly during this mission?"

**Real run:** 226 s, 2 rounds, 2 tool calls by the model.

| Round | Requested by | Tool | Arguments (abridged) | Evidence IDs returned |
|---|---|---|---|---|
| 0 | agent | `get_mission_summary` | — | 9 |
| 1 | model | `search_frames` | query "person", 00:30–00:54 | 8 |
| 1 | model | `search_frames` | query "vehicle", 00:30–00:54 | 6 |

The "vehicle" search found the vans only because a category word also searches its labels
(vehicle → van, truck, car …); the descriptions never say "vehicle".

**Answer:** "No repeated vehicles or people were confirmed in the same real-world context
during the mission. Evidence shows overlapping descriptions (e.g., 'person' at Gate B) but no
corroborating telemetry or spatial proximity to confirm the same individual. The van was
detected multiple times at Gate A, but descriptions lack unique identifiers."

| Severity | Finding | Time | Evidence |
|---|---|---|---|
| INFO | Repeated 'person' descriptions at Gate B | 2026-12-08T00:39:30 | `…-F017101`, `…-F019801` |
| INFO | Repeated 'van' descriptions at Gate A | 2026-12-08T00:37:07 | `…-F012811`, `…-F014401`, `…-F024001` |

Removed citations: none. Confidence 0.6. Model notes: "No visual recognition or unique
identifiers (e.g., license plates) confirm real-world entities."

**Checked:** F017101 (00:39:30, "A person walking along the fence near Gate B") and F019801
(00:41:00, "A person standing beside the Gate B barrier"); F012811, F014401 (00:38:00, "A white
van parked near the main gate, engine running") and F024001 (00:43:20, "A white van moving
slowly along the warehouse access road") are all stored at the stated locations. The answer
reports repeated descriptions, not identity. One recommendation ("Track drone telemetry for
spatial proximity to infer repeated entities") leans towards inferring sameness from
telemetry, which the system prompt discourages; it is a suggestion, not a finding.

---

## C. Mission summary

**Question:** "Summarise this mission: the most important events, incidents and their
severity."

**Real run:** 276 s, 4 rounds, 5 tool calls by the model. In round 1 the model replied without
calling a tool and was nudged once (the trace has no round-1 entry).

| Round | Requested by | Tool | Arguments (abridged) | Evidence IDs returned |
|---|---|---|---|---|
| 0 | agent | `get_mission_summary` | — | 9 |
| 2 | model | `search_incidents` | limit 3 | 8 |
| 3 | model | `search_frames` | "person", Zone C, 00:47:00–00:47:30 | 4 |
| 3 | model | `search_frames` | "van", Gate A, 00:37:00–00:37:07 | 2 |
| 3 | model | `search_telemetry` ×2 | around 00:47:00 and 00:37:00 ± 10 s | 1, 1 |

**Answer:** "The mission documented a **CRITICAL** incident of an unidentified person in Zone C
at 00:47, a **HIGH** incident of an unknown white van at Gate A at 00:37, and a **MEDIUM** drone
battery warning in Zone D at 00:53. Telemetry confirmed drone positions aligned with incident
locations but did not identify individuals or vehicles."

Incidents shown (stored records retrieved by the model's tools): I002 CRITICAL, I001 HIGH,
I003 MEDIUM. Removed citations: none. **Findings: none.** The model put the summary in the
answer text but returned an empty `findings` list, so no finding carries evidence IDs. With
no citations the agent caps confidence at 0.5. Model notes: "No facial recognition, license
plate, or RFID data was available."

**Checked:** the three levels, locations and times match the stored incidents (I002 opened
00:47:00, I001 00:37:07, I003 00:53:00). **Shortfall:** the answer is right but not
structured; a reviewer must use the incident table rather than findings. The small model
does not always fill `findings` for broad questions. The automated version of this scenario
checks the structured path.

---

## D. Follow-up on the most serious finding

**Question** (asked after C, in the same conversation): "Which evidence supports your most
serious finding?"

**Real run:** 284 s, 2 rounds, 2 tool calls by the model. The conversation carried C's
answer, so the model went straight to the critical incident's frames.

| Round | Requested by | Tool | Arguments | Evidence IDs returned |
|---|---|---|---|---|
| 0 | agent | `get_mission_summary` | — | 9 |
| 1 | model | `get_frame_details` | `AEGIS-DEMO-001-F030601` | 6 |
| 1 | model | `get_frame_details` | `AEGIS-DEMO-001-F031501` | 5 |

**Answer:** "The most serious finding is an **unidentified person at Zone C** at **00:47**,
detected in two frames (F030601 and F031501) with a critical rule hit."

| Severity | Finding | Time | Evidence |
|---|---|---|---|
| CRITICAL | Unidentified person at Zone C | 2026-12-08T00:47:00 | `…-F030601-H01`, `…-F031501-H01` (rule hits), `…-F030601-D01`, `…-F031501-D01` (detections), `…-I002-N01` (owner notification) |

Incidents shown: I002. Removed citations: none. Confidence 1.0.

**Checked:** F030601 (00:47:00, Zone C, "An unidentified person near the grain storage doors")
and F031501 (00:47:30, Zone C, "A person standing at the grain storage doors") are stored as
stated; I002 is the CRITICAL incident opened at 00:47:00. Every cited ID was returned by
`get_frame_details` in this turn. The first recommendation ("Deploy automated camera
surveillance with facial recognition in Zone C") suggests a capability AEGIS does not have.
It is phrased as a recommendation, not as a claim that the capability exists, but it goes
beyond what the evidence supports.

---

## Summary of the real runs

| Scenario | Time | Rounds | Model tool calls | Findings | Removed citations | Confidence | Assessment |
|---|---|---|---|---|---|---|---|
| A Gate A | 369 s | 4 | 6 | 1 (HIGH) | 0 | 0.9 | Correct and cited; one inverted phrase ("working hours") |
| B Repeated | 226 s | 2 | 2 | 2 (INFO) | 0 | 0.6 | Correct; no identity claimed |
| C Summary | 276 s | 4 | 5 | 0 | 0 | 0.5 | Answer text correct; findings list empty |
| D Follow-up | 284 s | 2 | 2 | 1 (CRITICAL) | 0 | 1.0 | Correct, fully cited from this turn |

This is four single runs on one machine, not an evaluation: the model's output varies between
runs, and no accuracy rate is claimed.

---

## Automated versions

`python -m pytest -q tests/analyst/test_scenarios.py` runs all four with a scripted model
over the real demo evidence:

- **A**: searches Gate A, opens each Gate A incident the search returned, and cites the
  incident and its frames. The test checks that the finding is HIGH at 00:37:07, backed by an
  incident and frames, with no citation removed.
- **B**: searches vehicles and people, groups frames by identical description, and states
  that this is not identity. The test checks that every cited frame has that description.
- **C**: one finding per stored incident, using the incident level. The test checks the
  severities are CRITICAL, HIGH, MEDIUM and match the stored incidents and times.
- **D**: reads the previous turn from the conversation, opens the incident behind the most
  severe finding (I002, CRITICAL), and cites its dossier. The test checks the evidence kinds
  (incident, rule hits, frames) and that the conversation has two turns.
