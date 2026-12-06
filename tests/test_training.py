from datetime import date, time
from zoneinfo import ZoneInfo

import pytest

import training as T

LISBON = ZoneInfo("Europe/Lisbon")


def _nodes(body):
    return body["trainingInterval"]["children"]


def test_matches_captured_app_encoding():
    # "test alerts" template as saved by the Zepp app: lap-press warm-up,
    # 3 km @ 3:40-4:30/km, lap-press cool-down.
    body = T.build_template(
        "test alerts",
        [{"type": "warmup"}, {"type": "run", "distance_m": 3000, "pace": "3:40-4:30"}, {"type": "cooldown"}],
    )
    got = [
        {k: v for k, v in n["trainingInterval"].items() if v is not None and k != "lengthUnit"} for n in _nodes(body)
    ]
    assert got == [
        {
            "intervalType": "0",
            "intervalUnit": "8",
            "intervalUnitValue": "8",
            "alertRule": "0",
            "alertRuleDetail": "0-0",
        },
        {
            "intervalType": "1",
            "intervalUnit": "0",
            "intervalUnitValue": "3000",
            "alertRule": "1",
            "alertRuleDetail": "220-270",
            "intervalDesc": "3:40 - 4:30",
        },
        {
            "intervalType": "4",
            "intervalUnit": "8",
            "intervalUnitValue": "8",
            "alertRule": "0",
            "alertRuleDetail": "0-0",
        },
    ]
    assert body["trainingTypeId"] == 1 and body["sourceType"] is None
    assert body["trainingInterval"]["childrenRoot"] == _nodes(body)


def test_repeat_block_and_time_steps():
    body = T.build_template(
        "8x400",
        [
            {"type": "warmup", "distance_m": 2000},
            {
                "repeat": 8,
                "steps": [
                    {"type": "run", "distance_m": 400, "pace": "3:45-3:35"},
                    {"type": "recovery", "duration_s": 75},
                ],
            },
        ],
        calendar_copy=True,
    )
    circle = _nodes(body)[1]
    assert circle["type"] == "CIRCLE" and circle["circleTimes"] == 8
    run, rec = (n["trainingInterval"] for n in circle["children"])
    assert run["alertRuleDetail"] == "215-225"  # reversed range is normalised
    assert (rec["intervalType"], rec["intervalUnit"], rec["intervalUnitValue"]) == ("3", "1", "75")
    assert body["sourceType"] == 1


def test_single_pace_gets_window():
    assert T.parse_pace_range("3:40") == (215, 225)


@pytest.mark.parametrize(
    "steps,sport",
    [
        ([{"type": "sprint", "distance_m": 400}], "outdoor_run"),
        ([{"type": "run", "distance_m": 400, "duration_s": 60}], "outdoor_run"),
        ([{"type": "run", "distance_m": 400}], "treadmill"),
        ([{"type": "run", "pace": "fast"}], "outdoor_run"),
        ([{"repeat": 2, "steps": [{"repeat": 2, "steps": [{"type": "run"}]}]}], "outdoor_run"),
        ([{"repeat": 0, "steps": [{"type": "run"}]}], "outdoor_run"),
        ([{"type": "run"}], "swim"),
        ([{"type": "run", "pace": "4:00", "hr": "140-150"}], "outdoor_run"),
        ([{"type": "run", "hr": "fast"}], "outdoor_run"),
        ([{"type": "work", "distance_m": 400}], "strength"),
        ([{"type": "work", "reps": 8}], "core"),
        ([{"type": "work", "lengths": 8}], "strength"),
        ([{"type": "work", "reps": 8, "duration_s": 30}], "strength"),
        ([{"type": "work", "pace": "4:00"}], "indoor_cycling"),
        ([{"type": "work", "lengths": 8, "hr": "120-140"}], "pool_swim"),
        ([{"type": "work", "exercise": "Bench Press"}], "core"),
        ([{"type": "work", "weight_kg": 20}], "core"),
        ([{"type": "work", "reps": 8, "weight_kg": 20.25}], "strength"),
        ([{"type": "work", "reps": 8, "exercise": "Bench Press"}], "strength"),  # no catalog given
    ],
)
def test_rejects_invalid(steps, sport):
    with pytest.raises(T.TemplateError):
        T.build_template("x", steps, sport=sport)


def test_reads_the_newer_interval_detail_info_name():
    root = {
        "type": "PARENT",
        "children": [
            {
                "type": "NODE",
                "intervalDetailInfo": {
                    "intervalType": "1",
                    "intervalUnit": "0",
                    "intervalUnitValue": "5000",
                    "alertRule": "3",
                    "alertRuleDetail": "120-145",
                },
            }
        ],
    }
    assert T.describe_steps(root) == ["run 5 km @ HR 120-145 bpm"]


def test_calendar_entry_shape():
    e = T.build_calendar_entry("Speed 8x400m", date(2026, 9, 29), 1790508973871184, LISBON, time(18, 30), 60)
    assert e["timezone"] == "Europe/Lisbon" and e["provider"] == "USER_CUSTOM" and e["id"] == ""
    assert e["scheduledEndAt"] - e["scheduledStartAt"] == 3_600_000
    assert "DTSTART;VALUE=DATE:20260929\n" in e["icalendarData"]
    assert "X-TRAINING-TEMPLATE-ID:1790508973871184\n" in e["icalendarData"]
    s = T.calendar_entry_summary(e, LISBON)
    assert (s["date"], s["template_id"]) == ("2026-09-29", 1790508973871184)
    assert s["start"] == "2026-09-29T18:30:00+01:00"


def test_describe_round_trips():
    body = T.build_template(
        "x",
        [
            {"type": "warmup"},
            {
                "repeat": 5,
                "steps": [
                    {"type": "run", "distance_m": 1000, "pace": "3:45-3:50"},
                    {"type": "recovery", "duration_s": 120},
                ],
            },
            {"type": "cooldown", "distance_m": 1500},
        ],
    )
    assert T.describe_steps(body["trainingInterval"]) == [
        "warmup until lap press",
        "5x [run 1 km @ 3:45-3:50/km - 3:45 - 3:50, recovery 2 min]",
        "cooldown 1.5 km",
    ]


def test_hr_alert_encoding_and_description():
    body = T.build_template("easy", [{"type": "run", "distance_m": 6000, "hr": "145-120"}])
    ti = _nodes(body)[0]["trainingInterval"]
    assert (ti["alertRule"], ti["alertRuleDetail"]) == ("3", "120-145")
    assert T.describe_steps(body["trainingInterval"]) == ["run 6 km @ HR 120-145 bpm"]


def test_cadence_alert_is_described_as_cadence_not_hr():
    # Rule "2" is step cadence on the watch; templates built before the fix used it for HR.
    ti = {
        "intervalType": "1",
        "intervalUnit": "0",
        "intervalUnitValue": "6000",
        "alertRule": "2",
        "alertRuleDetail": "120-145",
    }
    assert T._describe_node(ti) == "run 6 km @ cadence 120-145 spm"


def test_calendar_summary_reads_timed_entries():
    # Entries scheduled in the app with a time use a TZID date-time.
    e = {"icalendarData": "BEGIN:VEVENT\nDTSTART;TZID=Europe/Lisbon:20261001T124900\nX-TRAINING-TEMPLATE-ID:9\n"}
    assert T.calendar_entry_summary(e, LISBON)["date"] == "2026-10-01"


# Three entries of GET /sport/config/muscle, as the app receives them.
CATALOG = [
    {
        "id": 1,
        "actionType": 0,
        "actionName": "Choose a workout",
        "selfWeightType": 0,
        "mainPositions": [],
        "subPositions": [],
    },
    {
        "id": 6,
        "actionType": 5,
        "actionName": "Bent Over Row",
        "selfWeightType": 0,
        "mainPositions": [19, 20],
        "subPositions": [10, 11],
    },
    {
        "id": 65,
        "actionType": 64,
        "actionName": "Pull Up",
        "selfWeightType": 1,
        "mainPositions": [19, 20],
        "subPositions": [10, 11],
    },
]


def test_strength_step_matches_captured_app_encoding():
    # Work step of the "strenght" template saved by the Zepp app: 8 reps of
    # Bent Over Row. (The app's step also had an HR-zone alert and was set to
    # body weight, "0-5"; neither is reproduced.)
    body = T.build_template(
        "s", [{"type": "work", "reps": 8, "exercise": "bent over row"}], sport="strength", exercises=CATALOG
    )
    assert body["trainingTypeId"] == 10
    assert _nodes(body)[0]["trainingInterval"] == {
        "intervalType": "1",
        "intervalUnit": "10",
        "intervalUnitValue": "8",
        "alertRule": "0",
        "alertRuleDetail": "0-0",
        "lengthUnit": 0,
        "intervalDesc": None,
        "strengthWeight": "0-1",
        "actionType": 5,
        "actionName": "Bent Over Row",
        "selfWeightType": 0,
        "mainPositions": [19, 20],
        "subPositions": [10, 11],
        "intervalGuide": None,
    }


def test_strength_sets_with_rest_round_trip():
    steps = [
        {"repeat": 4, "steps": [{"type": "work", "reps": 8, "exercise": 64}, {"type": "rest", "duration_s": 90}]},
        {"type": "work", "reps": 10, "exercise": "Bent Over Row", "weight_kg": 42.5},
    ]
    assert T.uses_exercises(steps) and not T.uses_exercises([{"type": "work", "reps": 8}])
    body = T.build_template("s", steps, sport="strength", exercises=CATALOG)
    rest = _nodes(body)[0]["children"][1]["trainingInterval"]
    assert rest["actionType"] is None and rest["strengthWeight"] is None
    assert _nodes(body)[0]["children"][0]["trainingInterval"]["strengthWeight"] == "0-5"  # Pull Up: body weight
    assert _nodes(body)[1]["trainingInterval"]["strengthWeight"] == "425-1"
    assert T.describe_steps(body["trainingInterval"], "work") == [
        "4x [work Pull Up 8 reps, rest 1 min 30 s]",
        "work Bent Over Row 10 reps @ 42.5 kg",
    ]


def test_weights_match_captured_app_encoding():
    # "50Kg warm up , 80Kg train , 10kg rest" as saved by the app: loads without an exercise.
    body = T.build_template(
        "w",
        [
            {"type": "warmup", "weight_kg": 50},
            {"type": "work", "reps": 8, "weight_kg": 80},
            {"type": "cooldown", "weight_kg": 10},
        ],
        sport="strength",
    )
    assert [n["trainingInterval"]["strengthWeight"] for n in _nodes(body)] == ["500-1", "800-1", "100-1"]
    assert T.describe_steps(body["trainingInterval"], "work")[1] == "work 8 reps @ 80 kg"


def test_unknown_exercise_suggests_names():
    with pytest.raises(T.TemplateError, match="Bent Over Row"):
        T.find_exercise(CATALOG, "row bent")
    with pytest.raises(T.TemplateError):
        T.find_exercise(CATALOG, 0)  # the "Choose a workout" placeholder


def test_pool_swim_matches_captured_app_encoding():
    body = T.build_template(
        "swim", [{"type": "work", "lengths": 23}, {"type": "cooldown", "duration_s": 180}], sport="pool_swim"
    )
    got = [
        {
            k: n["trainingInterval"][k]
            for k in ("intervalType", "intervalUnit", "intervalUnitValue", "alertRule", "alertRuleDetail")
        }
        for n in _nodes(body)
    ]
    assert got == [
        {
            "intervalType": "1",
            "intervalUnit": "6",
            "intervalUnitValue": "23",
            "alertRule": "-1",
            "alertRuleDetail": "0-0",
        },
        {
            "intervalType": "4",
            "intervalUnit": "1",
            "intervalUnitValue": "180",
            "alertRule": "-1",
            "alertRuleDetail": "0-0",
        },
    ]
    assert T.template_summary({**body, "id": 1})["steps"] == ["work 23 lengths", "cooldown 3 min"]


def test_describes_app_made_steps_it_cannot_build():
    # From the app-made cycling templates: an HR-threshold step, an HR-zone
    # alert, a kcal step and a speed alert. Units 3/4 mean "until HR drops
    # below" / "rises above", per the app's IntervalDurType enum.
    node = {
        "intervalType": "0",
        "intervalUnit": "4",
        "intervalUnitValue": "132",
        "alertRule": "3",
        "alertRuleDetail": "4",
    }
    assert T._describe_node(node) == "warmup until HR > 132 @ HR zone 4"
    node = {"intervalType": "1", "intervalUnit": "3", "intervalUnitValue": "120"}
    assert T._describe_node(node) == "run until HR < 120"
    node = {
        "intervalType": "4",
        "intervalUnit": "2",
        "intervalUnitValue": "50",
        "alertRule": "4",
        "alertRuleDetail": "15-25",
    }
    assert T._describe_node(node) == "cooldown 50 kcal @ 15-25 km/h"


def test_hr_threshold_units_build():
    body = T.build_template(
        "thresholds",
        [{"type": "warmup", "hr_above": 120}, {"type": "work", "hr_below": 160}],
        sport="outdoor_cycling",
    )
    a, b = (n["trainingInterval"] for n in _nodes(body))
    assert (a["intervalUnit"], a["intervalUnitValue"]) == ("4", "120")
    assert (b["intervalUnit"], b["intervalUnitValue"]) == ("3", "160")
    assert T.describe_steps(body["trainingInterval"], "work") == [
        "warmup until HR > 120",
        "work until HR < 160",
    ]


def test_calories_strokes_jumps_laps():
    cases = [
        ("outdoor_run", {"calories": 500}, ("2", "500"), "run 500 kcal"),
        ("rowing", {"strokes": 250}, ("5", "250"), "work 250 strokes"),
        ("jump_rope", {"jumps": 1000}, ("7", "1000"), "work 1000 jumps"),
        ("track_run", {"laps": 8}, ("9", "8"), "run 8 laps"),
    ]
    for sport, step, (unit, value), text in cases:
        body = T.build_template("x", [{"type": "work", **step}], sport=sport)
        ti = _nodes(body)[0]["trainingInterval"]
        assert (ti["intervalUnit"], ti["intervalUnitValue"]) == (unit, value)
        work = "run" if sport in ("outdoor_run", "treadmill", "track_run") else "work"
        assert T.describe_steps(body["trainingInterval"], work) == [text]


def test_alerts_5_to_10_build():
    cases = [
        ("rowing", "rowing_spm", "20-35", "5", "20-35", "work 5 min @ 20-35 strokes/min"),
        ("e_bike", "power", "150-250", "6", "150-250", "work 5 min @ 150-250 W"),
        ("outdoor_run", "pct_max_hr", "185-70-80", "9", "185-70-80", "run 1 km @ 70-80% of max HR 185"),
        ("outdoor_run", "pct_lthr", "170-95-105", "7", "170-95-105", "run 1 km @ 95-105% of lactate-threshold HR 170"),
        (
            "outdoor_run",
            "pct_lt_pace",
            "272-95-105",
            "8",
            "272-95-105",
            "run 1 km @ 95-105% of lactate-threshold pace 4:32/km",
        ),
        ("outdoor_run", "pct_reserve_hr", "130-70-80", "10", "130-70-80", "run 1 km @ 70-80% of HR reserve 130"),
        ("outdoor_cycling", "speed", "15-25", "4", "15-25", "work 5 min @ 15-25 km/h"),
        ("outdoor_run", "cadence", "170-180", "2", "170-180", "run 1 km @ cadence 170-180 spm"),
        ("indoor_cycling", "hr_zone", 4, "3", "4", "work 5 min @ HR zone 4"),
    ]
    for sport, field, value, rule, detail, text in cases:
        step = {"type": "run" if sport == "outdoor_run" else "work", field: value}
        if sport == "outdoor_run":
            step["distance_m"] = 1000
        else:
            step["duration_s"] = 300
        body = T.build_template("x", [step], sport=sport)
        ti = _nodes(body)[0]["trainingInterval"]
        assert (ti["alertRule"], ti["alertRuleDetail"]) == (rule, detail), (sport, field)
        work = "run" if sport == "outdoor_run" else "work"
        assert T.describe_steps(body["trainingInterval"], work) == [text], (sport, field)


def test_rejects_alerts_a_sport_doesnt_support():
    # Runs take no speed/power alerts; rowing takes no pace alert; pool takes none at all.
    with pytest.raises(T.TemplateError):
        T.build_template("x", [{"type": "run", "distance_m": 1000, "speed": "15-25"}])
    with pytest.raises(T.TemplateError):
        T.build_template("x", [{"type": "run", "distance_m": 1000, "power": "150-250"}])
    with pytest.raises(T.TemplateError):
        T.build_template("x", [{"type": "work", "duration_s": 300, "pace": "2:00"}], sport="rowing")
    with pytest.raises(T.TemplateError):
        T.build_template("x", [{"type": "work", "duration_s": 300, "power": "150-250"}], sport="outdoor_run")
    for bad in ("180-71", "180-71-x", "0-71-80"):
        with pytest.raises(T.TemplateError):
            T.build_template("x", [{"type": "run", "distance_m": 1000, "pct_max_hr": bad}])


def test_pct_lt_pace_accepts_a_pace_anchor():
    body = T.build_template("x", [{"type": "run", "distance_m": 1000, "pct_lt_pace": "4:32-95-105"}])
    assert _nodes(body)[0]["trainingInterval"]["alertRuleDetail"] == "272-95-105"


def test_new_sports_accept_their_units():
    body = T.build_template("walk", [{"type": "work", "distance_m": 5000, "pace": "6:00-6:30"}], sport="race_walking")
    assert body["trainingTypeId"] == 21
    body = T.build_template("mtb", [{"type": "work", "distance_m": 20000, "speed": "15-25"}], sport="mountain_biking")
    assert body["trainingTypeId"] == 19
    body = T.build_template("stairs", [{"type": "work", "duration_s": 600}], sport="stair_climbing")
    assert body["trainingTypeId"] == 17
    with pytest.raises(T.TemplateError):
        T.build_template("x", [{"type": "work", "distance_m": 1000}], sport="treadmill")


def test_weight_modes():
    body = T.build_template(
        "w",
        [
            {"type": "work", "reps": 8, "weight_kg": 42.5},
            {"type": "work", "reps": 8, "weight_lb": 100},
            {"type": "work", "reps": 8, "weight_rm": 8},
            {"type": "work", "reps": 8, "weight_rpe": 8},
            {"type": "work", "reps": 8, "bodyweight": True},
        ],
        sport="strength",
    )
    assert [n["trainingInterval"]["strengthWeight"] for n in _nodes(body)] == [
        "425-1",
        "1000-2",
        "80-3",
        "0-4",
        "0-5",
    ]
    assert T.describe_steps(body["trainingInterval"], "work") == [
        "work 8 reps @ 42.5 kg",
        "work 8 reps @ 100 lb",
        "work 8 reps @ 8 RM",
        "work 8 reps @ RPE",
        "work 8 reps",
    ]
    with pytest.raises(T.TemplateError):
        T.build_template("x", [{"type": "work", "reps": 8, "weight_kg": 10, "weight_lb": 20}], sport="strength")
    with pytest.raises(T.TemplateError):
        T.build_template("x", [{"type": "work", "reps": 8, "weight_rm": 8.25}], sport="strength")


def test_sport_capabilities_table():
    caps = {c["sport"]: c for c in T.sport_capabilities()}
    assert caps["outdoor_run"]["step_amounts"] == [
        "lap press",
        "calories",
        "distance_m",
        "duration_s",
        "hr_above",
        "hr_below",
    ]
    assert "laps" in caps["track_run"]["step_amounts"]
    assert "lengths" in caps["pool_swim"]["step_amounts"]
    assert caps["rowing"]["alerts"] == ["hr / hr_zone", "rowing_spm"]
    assert caps["e_bike"]["alerts"] == ["hr / hr_zone", "power", "speed"]
    assert caps["strength"]["step_amounts"].count("reps") == 1


def test_block_summary_reads_hyrox_shape():
    t = {
        "id": 9,
        "title": "HYROX sim",
        "trainingTypeId": 32,
        "blockWorkout": {
            "templateType": "2",
            "hyroxType": 1,
            "blocks": [
                {
                    "subTrainingTypeId": 3,
                    "rounds": 8,
                    "exercises": [
                        {
                            "actionName": "SkiErg",
                            "actionType": 10001,
                            "durationType": 3,
                            "durationValue": 1000.0,
                            "targetValue": "4:00",
                            "equipment": "SkiErg",
                        }
                    ],
                }
            ],
        },
    }
    s = T.template_summary(t)
    assert s["sport"] == "hyrox_simulation" and s["steps"] == []
    assert s["blocks"] == ["block 1 (type 3) 8 rounds", "  SkiErg 1000 (duration type 3), target 4:00 [SkiErg]"]
