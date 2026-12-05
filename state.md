# State of the structured-workout ("training") support

Snapshot: 2026-12-05. Zepp app 10.7.3-play (Android, versionCode 151942), watch Amazfit Balance 2.

This file records what is known about Zepp's structured-workout API, how it was learned, and what is still open. It is the starting point for extending `training.py` and the workout tools in `server.py`. Everything here was reverse-engineered from captured app traffic; nothing is documented by Zepp. Each fact is marked:

- **verified**: seen in app traffic and the owner confirmed its meaning, or the app/watch showed our output correctly
- **observed**: seen in app traffic, meaning inferred
- **assumed**: our guess, never seen

## Where things are

| Path | What |
|---|---|
| `training.py` | Builds template and calendar request bodies; renders stored templates as text. Module docstring has the field reference. |
| `server.py` | MCP tools: `create_workout_template`, `schedule_workout`, `unschedule_workout`, `list_workout_templates`, `get_workout_template`, `delete_workout_template`, `list_scheduled_workouts`, `search_exercises` |
| `zepp_client.py` | HTTP client: `training_templates`, `save_training_template`, `delete_training_template`, `training_calendar`, `add_calendar_entry`, `delete_calendar_entry`, `strength_exercises` |
| `tests/test_training.py` | Encoding tests; several compare against captured app bodies |
| `captures/` | Raw bodies from the app capture (account ids removed): six app-made template PUTs, `/users/training/types`, the exercise catalog, the HYROX action list, muscle-group names |
| `apk/` | The installed APK pulled from the emulator (`base.apk` + arm64 split), git-ignored. Not yet decompiled. |

## Endpoints

Host is the account's regional data host (`api-mifit*.zepp.com`); auth is the `apptoken` header (see `zepp_client.py`).

| Call | Purpose | Status |
|---|---|---|
| `GET /users/training/templates?size=100` | Library templates (`sourceType` 0) | verified |
| `GET /users/training/templates?workoutIds=a,b` | Templates by id, including calendar copies (`sourceType` 1), which are not listed otherwise | verified |
| `GET /users/training/templates?trainingTypeId=33&status=AVAILABLE&workoutIds=...` | Sent by the app; type 33 is "HYROX Race Strategy" | observed, unused |
| `PUT /users/training/templates` | Create a template; returns it with `id`. Stored shape renames `trainingInterval` to `trainingIntervals` and drops null fields | verified |
| `DELETE /users/training/templates/{id}` | Delete; 200 with empty body | verified |
| `GET /users/training/types?size=100` | Sport types with supported step units and alert rules | verified |
| `GET /users/{uid}/training/calendar?startTime&endTime&limit` | Calendar entries (epoch ms) | verified |
| `PUT /users/{uid}/training/calendar` | Add an entry; iCalendar body with `X-TRAINING-TEMPLATE-ID` | verified |
| `DELETE /users/{uid}/training/calendar/{entryId}` | Remove an entry (not its template copy) | verified |
| `GET /sport/config/muscle` | Strength exercise catalog, 1123 entries | verified |
| `GET /sport/config/hyrox/actions` | 195 HYROX/hybrid actions and 20 equipment ids | observed, unused |
| `GET https://fe-cdn.zepp.com/locale/sport-service-strength-training-up-level-names/en-US.json` | Muscle-group names, each with its `actionType` list | observed, unused |
| `GET /users/training/plan/schedules?startDate&endDate` | Training plans | observed, unused |
| `GET /workout/official/list?page=1&size=150&order=latest`, `GET /workout/official/filter` | Zepp's official workouts (61: 44 HYROX, 17 runs) | observed, unused |

The server occasionally answers 502 on template GET and PUT; the app hit one too. Writes are not retried, to avoid duplicates.

## Template body

A tree: a `PARENT` root whose `children` are `NODE` steps or `CIRCLE` repeat blocks (`circleTimes` = repeats; children are NODEs; not nestable, **assumed** from the app UI). `childrenRoot` repeats `children`. `sourceType` is null for library templates and 1 for the copy a calendar entry runs.

Each NODE's `trainingInterval`:

**`intervalType`** (verified): `0` warm-up, `1` work, `2` rest, `3` recovery, `4` cool-down.

**`intervalUnit` + `intervalUnitValue`** (strings):

| Unit | Meaning | Status |
|---|---|---|
| `0` | distance, metres | verified |
| `1` | time, seconds | verified |
| `2` | calories, kcal | verified (owner confirmed) |
| `3` | heart-rate threshold, presumably the opposite direction of `4` | assumed |
| `4` | heart-rate threshold in bpm; whether "rise to" or "drop to" is unknown | observed |
| `5` | rowing machine only; probably strokes | assumed |
| `6` | pool lengths (pool swimming) | verified (owner confirmed) |
| `7` | jump rope only; probably jumps | assumed |
| `8` | until lap button; value `8` | verified |
| `9` | track run only; probably track laps | assumed |
| `10` | repetitions (strength). Not in the `/types` list for strength, but the app sends it | verified |

**`alertRule` + `alertRuleDetail`**:

| Rule | Detail | Meaning | Status |
|---|---|---|---|
| `0` | `0-0` | none | verified |
| `-1` | `0-0` | none, as sent for pool swimming | observed |
| `1` | `<fast>-<slow>` | pace range, seconds per km | verified |
| `2` | `<lo>-<hi>` | step cadence, steps/min (runs and walks only). Was once mistaken for HR | verified |
| `3` | `<lo>-<hi>` | heart-rate range, bpm | verified |
| `3` | `<n>` | heart-rate zone n | observed |
| `4` | `<lo>-<hi>` | speed range, km/h (cycling) | observed |
| `5` | ? | rowing machine only; probably stroke rate | assumed |
| `6` | ? | newer cycling types only; probably power or cadence | assumed |
| `7`, `8`, `10` | ? | running types only | unknown |
| `9` | `<max>-<lo>-<hi>` | HR range as % of max HR, used by official run workouts (e.g. `180-71-80`) | observed |

**Strength fields** (sport type 10):

- `actionType`, `actionName`, `selfWeightType` (1 = bodyweight exercise), `mainPositions`, `subPositions` (muscle ids): copied from the catalog entry. **verified** (the app showed our exercises correctly).
- A NODE can have no exercise (all five null), including rest steps inside repeats. **verified**.
- `strengthWeight` = `"<tenths of a kg>-<mode>"`. `800-1` = 80 kg, `0-1` = no load, `0-5` = body weight selected. Mode `1` = kg and `5` = body weight are **observed**; other modes (lb?) unknown. A load without an exercise is valid. `0-0` was also accepted and shown as no weight.
- `intervalDesc`: free text shown with the step (we use it for notes). Length limit unknown.
- The catalog is English-only from the server, whatever `LANGUAGE` is sent; the app (PT-PT) presumably translates names by `actionType`.

Unused NODE fields, always null so far: `intervalGuide`. Unused root fields: `subTrainingTypeId`, `duration`, `round`, `restingTime`, `templateType`; top level: `target`, `difficulty`, `officialId`, `blockWorkout`, `modalities`, `totalTime`. These are likely how HIIT / cross-training / HYROX templates work (see below).

## Sport types

From `captures/training_types.json` (`id` is the template's `trainingTypeId`; `sportType` is the workout-history type).

| id | sportType | Sport | Units | Alerts | In `SPORTS` |
|---|---|---|---|---|---|
| 1 | 1 | Outdoor run | 0,1,2,3,4,8 | 1,3,2,0,7,8,9,10 | `outdoor_run` |
| 2 | 8 | Treadmill | 1,2,3,4,8 | 1,3,2,0,7,8,9,10 | `treadmill` |
| 3 | 9 | Outdoor cycling | 0,1,2,3,4,8 | 4,3,0 | `outdoor_cycling` |
| 4 | 10 | Indoor cycling | 1,2,3,4,8 | 3,0 | `indoor_cycling` |
| 8 | 24 | Indoor fitness | 1,2,3,4,8 | 3,0 | `indoor_fitness` |
| 10 | 52 | Strength | 1,2,3,4,8 (+10) | 3,0 | `strength` |
| 12 | 50 | Core | 1,2,3,4,8 | 3,0 | `core` |
| 15 | 14 | Pool swimming | 6,1,8 | none | `pool_swim` |
| 16 | 21 | Jump rope | 7,1,2,3,4,8 | 3,0 | no |
| 17 | 108 | Stair climbing | 1,2,3,4,8 | 3,0 | no |
| 18 | 23 | Rowing machine | 5,1,2,3,4,8 | 3,5,0 | no |
| 19 | 47 | Mountain biking | 0,1,2,3,4,8 | 4,3,0 | no |
| 20 | 48 | BMX | 0,1,2,3,4,8 | 4,3,0 | no |
| 21 | 131 | Race walking | 0,1,2,3,4,8 | 1,3,2,0 | no |
| 22 | 192 | Track run | 0,9,1,2,3,4,8 | 1,3,2,0,7,8,9,10 | `track_run` |
| 26–30 | 206, 207, 208, 211, 212 | E-bike, e-MTB, gravel, road, trail cycling | 0,1,2,3,4,8 | 4,6,3,0 | no |
| 23, 24, 25, 31 | 49, 130, 222, 226 | HIIT, cross-training, Hyrox, Hybrid | none; `templateType` 1, sub-types 1–3 | | no |
| 32 | 222 | HYROX | none; `templateType` 2, sub-types 1–7 | | no |
| 33 | 214 | HYROX Race Strategy | no unit or alert lists at all | | no |

## What the tools can build today

- Runs (outdoor, treadmill, track): distance, time or lap-press steps; pace or HR-range alerts; repeats. In real use for months.
- Outdoor cycling: distance or time steps; HR-range alert.
- Indoor cycling, indoor fitness, core: time steps; HR-range alert.
- Strength: time, reps or lap-press steps; `exercise` (catalog name or id) and `weight_kg` (0.1 kg steps); repeats with rest steps.
- Pool swimming: `lengths` or time steps; no alerts.
- Scheduling any of these on the calendar goes through the same code path as runs, but has only been exercised with runs.

Reading (`template_summary`) describes everything above plus kcal steps, HR-zone alerts and speed alerts; unknown units show as `unit N=value`.

## Not built yet

1. Step amounts: calories (unit 2, meaning known), HR thresholds (3/4, direction unknown), rowing strokes (5), jumps (7), track laps (9).
2. Alerts: HR zone (`3` with one number), speed (`4`), `%max HR` (`9`), and rules 5, 6, 7, 8, 10.
3. Remaining interval sports: jump rope, stairs, rowing machine, MTB, BMX, race walking, the five newer cycling types. Probably only an entry in `SPORTS` plus their unit rules, but none has been captured.
4. Block-style sports (HIIT, cross-training, Hyrox, Hybrid): a different template shape (`templateType`, `subTrainingTypeId`, `round`, `restingTime`, `blockWorkout`, `modalities`) with actions from `/sport/config/hyrox/actions`. No user-made capture yet; `/workout/official/list` has 44 official HYROX examples to read the shape from.
5. Open-water swimming: no template type exists in `/types`.
6. Strength weight in units other than kg.
7. Training plans (`/users/training/plan/schedules`) and official workouts.
8. Editing a template in place (the app's update request has not been captured; today the tools delete and recreate).

## Open questions to settle with one capture each

- Units 3 vs 4: make a step "until HR above X" and one "until HR below X".
- What a strength rest step looks like when made in the app (ours has all strength fields null and works).
- Whether CIRCLE blocks can be nested.
- How the watch counts sets: we model "3 sets" as a 3× repeat of [work, rest].
- Length limits for `title`, `description`, `intervalDesc`.

## How new facts are obtained

1. Run the Zepp app in an Android emulator with HTTP Toolkit intercepting it.
2. Make the thing in the app (one template per variation, with distinctive values such as 132 or 26000 so fields are easy to match).
3. Read the capture. HTTP Toolkit ships a stdio MCP server (`httptoolkit-server mcp`) with `events_list`, `events_get-request-body`, `events_get-response-body`; the free tier caps body reads at 100 per session and 100,000 characters per call.
4. Add a test in `tests/test_training.py` that reproduces the captured body, then the builder code.
5. Push one test template and have the owner check it in the app and on the watch before creating more.

The APK in `apk/` is the other source: decompiling it (e.g. with jadx) should give the enum names behind the unit, alert-rule and weight-mode numbers, which would settle most of the "assumed" rows without more captures. This has not been tried.

## Working rules for this repo

- Do not commit; the owner reviews the diff.
- Tools that write to the account say so in their docstring. Validate the whole template before the first write.
- The owner's app is in PT-PT: titles, descriptions and step notes for their workouts are written in European Portuguese.
- Keep account ids, tokens and personal data out of `captures/` and this file.
