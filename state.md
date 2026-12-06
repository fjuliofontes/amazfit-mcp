# State of the structured-workout ("training") support

Snapshot: 2026-12-05. Zepp app 10.7.3-play (Android, versionCode 151942), watch Amazfit Balance 2.

This file records what is known about Zepp's structured-workout API, how it was learned, and what is still open. It is the starting point for extending `training.py` and the workout tools in `server.py`. Everything here was reverse-engineered from captured app traffic and from the app's own decompiled code; nothing is documented by Zepp. Each fact is marked:

- **verified**: seen in app traffic and the owner confirmed its meaning, or the app/watch showed our output correctly
- **observed**: seen in app traffic, meaning inferred
- **decompiled**: read directly from the app's Kotlin enums / converters in `apk/` (10.7.3); the code is authoritative for what the app can write, but says nothing about which values the server accepts
- **assumed**: our guess, never seen

## Where things are

| Path | What |
|---|---|
| `training.py` | Builds template and calendar request bodies; renders stored templates as text. Module docstring has the field reference. |
| `server.py` | MCP tools: `create_workout_template`, `update_workout_template`, `schedule_workout`, `unschedule_workout`, `list_workout_templates`, `get_workout_template`, `delete_workout_template`, `list_scheduled_workouts`, `list_workout_sports`, `search_exercises` |
| `zepp_client.py` | HTTP client: `training_templates`, `save_training_template`, `update_training_template`, `delete_training_template`, `training_calendar`, `add_calendar_entry`, `delete_calendar_entry`, `strength_exercises` |
| `tests/test_training.py` | Encoding tests; several compare against captured app bodies |
| `captures/` | Raw bodies from the app capture (account ids removed): six app-made template PUTs, `/users/training/types`, the exercise catalog, the HYROX action list, muscle-group names |
| `apk/` | The installed APK pulled from the emulator (`base.apk` + arm64 split), git-ignored. Decompiled with jadx 1.5.7; see "How new facts are obtained". |

## Endpoints

Host is the account's regional data host (`api-mifit*.zepp.com`); auth is the `apptoken` header (see `zepp_client.py`).

| Call | Purpose | Status |
|---|---|---|
| `GET /users/training/templates?size=100` | Library templates (`sourceType` 0) | verified |
| `GET /users/training/templates?workoutIds=a,b` | Templates by id, including calendar copies (`sourceType` 1), which are not listed otherwise | verified |
| `GET /users/training/templates/{id}` | Fetch one template directly (the app's edit path uses this) | decompiled |
| `GET /users/training/templates?startTime&endTime` | Templates scheduled in a window (used by the app's calendar view) | decompiled |
| `GET /users/training/templates?trainingTypeId=33&status=AVAILABLE&workoutIds=...` | Sent by the app; type 33 is "HYROX Race Strategy" | observed, unused |
| `PUT /users/training/templates` | Create a template; returns it with `id`. Stored shape renames `trainingInterval` to `trainingIntervals` and drops null fields | verified |
| `POST /users/training/templates/{id}` | Update a template in place, same body as create. (Update is POST on the item; create is PUT on the collection.) | decompiled, not yet exercised with our output |
| `DELETE /users/training/templates/{id}` | Delete; 200 with empty body. The app treats 404 as success | verified |
| `GET /users/training/types?size=100` | Sport types with supported step units and alert rules | verified |
| `GET /users/{uid}/training/calendar?startTime&endTime&limit` | Calendar entries (epoch ms) | verified |
| `PUT /users/{uid}/training/calendar` | Add an entry; iCalendar body with `X-TRAINING-TEMPLATE-ID` | verified |
| `DELETE /users/{uid}/training/calendar/{entryId}` | Remove an entry (not its template copy) | verified |
| `GET /sport/config/muscle` | Strength exercise catalog, 1123 entries | verified |
| `GET /sport/config/hyrox/actions` | 195 HYROX/hybrid actions and 20 equipment ids | observed, unused |
| `GET https://fe-cdn.zepp.com/locale/sport-service-strength-training-up-level-names/en-US.json` | Muscle-group names, each with its `actionType` list | observed, unused |
| `GET /users/training/plan/schedules?startDate&endDate` | Training plans | observed, unused |
| `GET /workout/official/list?page=1&size=150&order=latest`, `GET /workout/official/filter` | Zepp's official workouts. The live account currently lists only 17 run templates and `filter` advertises `trainingTypes: [1]`; the 44 HYROX examples once reported are not reachable with `trainingTypeId`/`sportType` params tried so far | observed, unused |

The server occasionally answers 502 on template GET and PUT; the app hit one too. Writes are not retried, to avoid duplicates.

## Template body

A tree: a `PARENT` root whose `children` are `NODE` steps or `CIRCLE` repeat blocks (`circleTimes` = repeats; children are NODEs). **decompiled:** `CircleTrainingInterval` holds `List<NodeTrainingInterval>` only, so repeat blocks cannot nest. `childrenRoot` repeats `children`. `sourceType` is null for library templates and 1 for the copy a calendar entry runs. (In the create body the app names the field `sourceType` but fills it from its internal `visibility`; 1 means calendar/training-plan.)

**decompiled (10.7.3 serialization):** `NodeTrainingInterval` has both `trainingInterval` (optional, legacy) and `intervalDetailInfo` (required) fields; the current app writes the step under `intervalDetailInfo`. Our captured PUTs use `trainingInterval` and the server has accepted them for months, so both work — keep the legacy name unless a reason to change appears.

Each NODE's `trainingInterval` / `intervalDetailInfo`:

**`intervalType`** (verified): `0` warm-up, `1` work, `2` rest, `3` recovery, `4` cool-down. (decompiled in `TrainingIntervalType`: warm-up 0, train 1, rest 2, recovery 3, warm-down 4.)

**`intervalUnit` + `intervalUnitValue`** (strings). **decompiled** from `IntervalDurType`; limits/defaults are the app's input validation, not necessarily server limits:

| Unit | Enum | Meaning | Input limit / step / default |
|---|---|---|---|
| `0` | DIST | distance, stored in metres; UI enters km | 0.10–99.99 km / 0.01 / 1.00 |
| `1` | TIME | time, seconds | 00:00:30–09:59:55 / 1 s / 3 min |
| `2` | CONSUME | calories, kcal | 5–995 / 5 / 50 |
| `3` | HEART_RATE | until HR **drops below** value, bpm | / 1 / current max-ish |
| `4` | HEART_RATE | until HR **rises above** value, bpm | / 1 / current max-ish |
| `5` | ROWING_TIMES | strokes (rowing machine) | 5–1000 / 5 / 100 |
| `6` | TRIPS | pool lengths ("trips") | 1–99 / 1 / 5 |
| `7` | TIMES | count (jump rope jumps) | 50–5000 / 50 / 200 |
| `8` | CLICK_SKIP | until lap button | — |
| `9` | CIRCLE | track laps ("circles") | 1–99 / 1 / 1 |
| `10` | STRENGTH_TIMES | repetitions | 1–999 / 1 / 8 |

The 3/4 split is in `TrainingTemplateForCreateConvertor.formatDurTypeValue`: a value entered as `"0"+n` becomes unit 3, `"1"+n` becomes unit 4 (the `0`/`1` prefix is stripped). `IntervalDurType.Companion` defines `HEART_RATE_LOWER_THAN = 0`, `HEART_RATE_HIGHER_THAN = 1`.

**`alertRule` + `alertRuleDetail`**. **decompiled** from `TrainingReminder` (`formatRemindRangeValue` builds the detail):

| Rule | Enum | Detail | Meaning | Input limit / default |
|---|---|---|---|---|
| `0` | NO_REMINDER | `0-0` | none | — |
| `-1` | (swim) | `0-0` | none, as sent for pool swimming | — |
| `1` | PACE | `<fast>-<slow>` | pace, seconds per km | 2:00–14:59/km, step 1 s, default 5:30-6:30 |
| `2` | STEP_FREQUENCY | `<lo>-<hi>` | step cadence, steps/min (runs and walks only) | 120–240, default 174-185 |
| `3` | HEART_RATE | `<lo>-<hi>` **or** `<zone>` | HR range in bpm, or a single HR zone (1–5) | default zone 2 |
| `4` | SPEED | `<lo>-<hi>` | speed, km/h (cycling) | 5–100, default 15-25 |
| `5` | ROWING_FREQUENCY | `<lo>-<hi>` | stroke rate, strokes/min (rowing) | 15–80, default 20-35 |
| `6` | POWER | `<lo>-<hi>` | power, watts (e-bike and newer cycling types) | 0–2000, default 100-200 |
| `7` | LACTATE_THRESHOLD_HR_PERCENT | `<lt_hr>-<lo>-<hi>` | % of lactate-threshold HR | default `<lt_hr>-70-80` |
| `8` | LACTATE_THRESHOLD_PACE_PERCENT | `<lt_pace_s>-<lo>-<hi>` | % of lactate-threshold pace (anchor in s/km) | anchor default 272 s, default 272-70-80, upper limit 118 |
| `9` | MAX_HR_PERCENT | `<max_hr>-<lo>-<hi>` | % of max HR, e.g. `180-71-80` (seen on official runs) | default 180-70-80 |
| `10` | RESERVE_HR_PERCENT | `<reserve_hr>-<lo>-<hi>` | % of heart-rate reserve | default 180-70-80, 0–100 |

The percentage rules write the anchor first because the watch resolves the percentages without asking the phone. The app's defaults come from `TrainingReminderConstants`: max HR 180, resting 50, reserve 180, lactate-threshold HR 180 (falls back to default), lactate-threshold pace 272 s/km (4:32). Real accounts get their own values through `init(...)`; our tools therefore take the anchor explicitly.

**Strength fields** (sport type 10):

- `actionType`, `actionName`, `selfWeightType` (1 = bodyweight exercise), `mainPositions`, `subPositions` (muscle ids): copied from the catalog entry. **verified** (the app showed our exercises correctly).
- A NODE can have no exercise (all five null), including rest steps inside repeats. **verified**.
- `strengthWeight` = `"<value>-<mode>"`. **decompiled** from `StrengthWeightUnit`:

  | Mode | Enum | Value |
  |---|---|---|
  | `0` | — | none / no weight (`0-0` was accepted and shown as none) |
  | `1` | KG | tenths of a kg (`800-1` = 80 kg) |
  | `2` | LB | tenths of a lb |
  | `3` | RM | tenths of the RM number (`80-3` = 8 RM) |
  | `4` | RPE | no number (`0-4`) |
  | `5` | SELF_WEIGHT | no number (`0-5`, body weight) |

  Modes 1–3 are formatted by dividing the stored value by 10. A load without an exercise is valid. The app defaults an exercise to `0-5` when `selfWeightType == 1`, otherwise `0-1`.
- `intervalDesc`: free text shown with the step (we use it for notes). Length limit unknown.
- The catalog is English-only from the server, whatever `LANGUAGE` is sent; the app (PT-PT) presumably translates names by `actionType`.

Unused NODE fields: `intervalGuide` (free text + `intervalGuideI18nKey`, used by official workouts; e.g. "Jogging"/"10070"). Unused root fields: `subTrainingTypeId`, `duration`, `round`, `restingTime`, `templateType`; top level: `target`, `difficulty`, `officialId`, `blockWorkout`, `modalities`, `totalTime`. These belong to block-style templates (below).

## Block-style workouts (HIIT / cross-training / Hyrox / Hybrid)

**decompiled** shape, from `BlockWorkoutDto`, `WorkoutBlockDto`, `BlockExerciseDto` and `BlockWorkoutConvertor`:

```
blockWorkout:
  blocks: [                       # ordered
    { otherLabelId, repeat, repeatRest, duration, timecap, emomInterval,
      work, intervalRest, rounds, subTrainingTypeId,
      exercises: [
        { actionName, actionType, durationType, durationValue (double),
          targetType, targetValue (string), weightValue, exerciseRest,
          equipmentId, equipment, exerciseCategory, unit }
      ] }
  ]
  templateType: string            # e.g. "2"; HYROX default "2"
  hyroxType: int
```

- `subTrainingTypeId` is the block kind. For HIIT (`templateType` 1) the app's `HIITSubType` enum is **AMRAP 1, TABATA 2, EMOM 3**, matching `/users/training/types` `supportSubTrainingTypes [1,2,3]`. HYROX (`templateType` 2) advertises sub-types 1–7 but their labels are not in the APK; they are probably warm-up/stations/roxzone blocks.
- `durationType` and `targetType` are small ints passed through untouched to the watch (`HyroxTemplateBleConvertor`). `/sport/config/hyrox/actions` declares which each action allows: most actions `durationTypes [1,3,4]`, machine/carry actions `[2,3,4]`, all four for Burpee Broad Jumps and Sandbag Lunges; `targetTypes` is `[3]` for almost every action, `[3,5]` for carries/sleds/Running, and `[1,2,3,4]` only for SkiErg/Rowing (plus 5 for "Free"). **The meaning of these numbers is still unknown** — they are not named in the APK, and the strength/HYROX editor appears to be the React Native layer (`RNWorkoutConvertor`, `ExerciseLibraryRNBridge`) rather than native Kotlin.
- `templateType` for HYROX defaults to `"2"`; blocks are what the watch syncs (`HyroxTemplateBleEntity` mirrors these fields almost one-to-one).
- Our tools can read/describe block templates (`template_summary` → `blocks`), but cannot build them yet.

## Sport types

From `captures/training_types.json` (`id` is the template's `trainingTypeId`; `sportType` is the workout-history type; units/alerts are the IDs above).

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
| 16 | 21 | Jump rope | 7,1,2,3,4,8 | 3,0 | `jump_rope` |
| 17 | 108 | Stair climbing | 1,2,3,4,8 | 3,0 | `stair_climbing` |
| 18 | 23 | Rowing machine | 5,1,2,3,4,8 | 3,5,0 | `rowing` |
| 19 | 47 | Mountain biking | 0,1,2,3,4,8 | 4,3,0 | `mountain_biking` |
| 20 | 48 | BMX | 0,1,2,3,4,8 | 4,3,0 | `bmx` |
| 21 | 131 | Race walking | 0,1,2,3,4,8 | 1,3,2,0 | `race_walking` |
| 22 | 192 | Track run | 0,9,1,2,3,4,8 | 1,3,2,0,7,8,9,10 | `track_run` |
| 26 | 206 | E-bike | 0,1,2,3,4,8 | 4,6,3,0 | `e_bike` |
| 27 | 207 | E-MTB | 0,1,2,3,4,8 | 4,6,3,0 | `e_mountain_bike` |
| 28 | 208 | Gravel bike | 0,1,2,3,4,8 | 4,6,3,0 | `gravel_cycling` |
| 29 | 211 | Road cycling | 0,1,2,3,4,8 | 4,6,3,0 | `road_cycling` |
| 30 | 212 | Trail cycling | 0,1,2,3,4,8 | 4,6,3,0 | `trail_cycling` |
| 23 | 49 | HIIT | none; `templateType` 1, sub-types 1–3 | | no (block only) |
| 24 | 130 | Cross-training | none; `templateType` 1, sub-types 1–3 | | no (block only) |
| 25 | 222 | Hyrox | none; `templateType` 1, sub-types 1–3 | | no (block only) |
| 31 | 226 | Hybrid | none; `templateType` 1, sub-types 1–3 | | no (block only) |
| 32 | 222 | HYROX | none; `templateType` 2, sub-types 1–7 | | no (block only) |
| 33 | 214 | HYROX Race Strategy | no unit or alert lists at all | | no |

`list_workout_sports` exposes this table to the agent from `training.py`.

## What the tools can build today

- Every interval sport above: all units in its row (distance/time/calories/HR thresholds/strokes/lengths/jumps/laps/reps) and all alerts in its row, with validation before any write.
- Strength: time, reps or lap-press steps; exercise + weight in kg, lb, RM, RPE or bodyweight; repeats with rest steps.
- Percentage alerts (`7`–`10`) take the anchor explicitly, e.g. `"pct_max_hr": "185-70-80"`; `pct_lt_pace` accepts the anchor as `M:SS` or seconds per km (`"4:32-95-105"` / `"272-95-105"`).
- Scheduling any buildable sport on the calendar goes through the same code path as runs; only runs, strength and cycling have actually been exercised live.
- Reading (`template_summary`) describes every unit and alert above, strength weights in all modes, and block-workout templates (`blocks`).
- `update_workout_template` uses the app's POST-on-item update; **not yet tested against the server or watch** (exercise it on a scratch template first).

## Not built yet

1. Block-style templates (HIIT, cross-training, Hyrox, Hybrid): the body shape is known (above) and reading is implemented, but `durationType`, `targetType`, `unit` and HYROX `subTrainingTypeId` values are undecoded, and no user-made block template has been captured. Needs either an RN-bundle capture or one app-made template per kind.
2. Open-water swimming: no template type exists in `/types`.
3. Training plans (`/users/training/plan/schedules`) and official workouts: read-only tools would help planning; endpoint params not fully worked out.
4. Verifying in-place editing on the server/watch.
5. Watch-side limits: max steps per template, title/description/`intervalDesc` lengths, and whether the watch accepts the full unit/alert list for every sport.
6. `intervalGuide` + `intervalGuideI18nKey` rendering (official workouts use them for stretch/instruction names).

## Resolved questions (were open in the previous snapshot)

- Units 3 vs 4: 3 = HR **lower than** (drop to), 4 = HR **higher than** (rise to). **decompiled**.
- Circle nesting: not possible; a circle's children are nodes only. **decompiled**.
- Weight modes: 1 kg, 2 lb, 3 RM, 4 RPE, 5 bodyweight, 0 none. **decompiled**.
- Alert rules 5–10: rowing stroke rate, power, and four percentage schemes (LT HR, LT pace, max HR, HR reserve). **decompiled**.
- Update endpoint: `POST /users/training/templates/{id}`. **decompiled**.

## Still open questions

- What a strength rest step looks like when made in the app (ours has all strength fields null and works).
- How the watch counts sets: we model "3 sets" as a 3× repeat of [work, rest].
- Length limits for `title`, `description`, `intervalDesc`.
- Whether the server enforces the app's input limits (distance 0.10–99.99 km, 30 s–9:59:55, etc.); our tools only check positivity and sport support.
- Meaning of block `durationType` / `targetType` / `unit` and HYROX sub-training-type labels 1–7.

## How new facts are obtained

1. Run the Zepp app in an Android emulator with HTTP Toolkit intercepting it.
2. Make the thing in the app (one template per variation, with distinctive values such as 132 or 26000 so fields are easy to match).
3. Read the capture. HTTP Toolkit ships a stdio MCP server (`httptoolkit-server mcp`) with `events_list`, `events_get-request-body`, `events_get-response-body`; the free tier caps body reads at 100 per session and 100,000 characters per call.
4. Add a test in `tests/test_training.py` that reproduces the captured body, then the builder code.
5. Push one test template and have the owner check it in the app and on the watch before creating more.

The APK in `apk/` is the other source, and this round it settled most of the "assumed" rows without new captures:

- `jadx --show-bad-code --no-res --output-dir OUT apk/zepp-10.7.3-play-base.apk` decompiles the whole app (about 25 dex files; jadx 1.5.7 takes ~10 minutes and reports ~970 classes it could not decompile — the training classes are fine). Use `--single-class <full.name>` for a quick targeted look.
- Useful classes: `com.huami.trainingtemplate.core.local.entity.IntervalDurType`, `…reminder.TrainingReminder`, `…reminder.*PercentReminderValues`, `…local.entity.TrainingIntervalType`, `…local.entity.HyroxTemplateBlock`, `…remote.entity.BlockWorkoutDto`, `…convertor.TrainingTemplateForCreateConvertor`, `…convertor.TrainingTemplateDomainConvertor`, `…ui.detail.intervaldetail.StrengthWeightUnit`.
- Resource strings (`tt_used_*`, `tt_higher_than`, etc.) are readable with `aapt2 dump resources apk/zepp-10.7.3-play-base.apk`.
- The block/HYROX editor's duration and target types are **not** native; they come from the React Native layer, so the APK alone may not label them.

## Working rules for this repo

- Do not commit; the owner reviews the diff.
- Tools that write to the account say so in their docstring. Validate the whole template before the first write.
- The owner's app is in PT-PT: titles, descriptions and step notes for their workouts are written in European Portuguese.
- Keep account ids, tokens and personal data out of `captures/` and this file.
