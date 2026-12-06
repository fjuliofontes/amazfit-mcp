"""
Structured-workout templates and training-calendar entries, in the shapes the
Zepp app (10.7.3) sends to `PUT /users/training/templates` and
`PUT /users/{uid}/training/calendar`. Reverse-engineered from captured app
traffic and the app's own enums; field meanings below are not documented.

A template is a tree: a PARENT root whose children are NODE steps or CIRCLE
repeat blocks (CIRCLE children are NODEs - the app's CircleTrainingInterval
holds only NodeTrainingInterval, so blocks can't nest). Each NODE's
`trainingInterval`:
- intervalType: 0 warm-up, 1 work, 2 rest, 3 recovery, 4 cool-down
- intervalUnit + intervalUnitValue (both strings):
  "0" distance in metres, "1" time in seconds, "2" calories (kcal),
  "3" until heart rate drops below the value (bpm), "4" until it rises above
  it, "5" strokes (rowing), "6" pool lengths, "7" jumps (jump rope),
  "8" until the lap button is pressed (value "8"), "9" track laps,
  "10" repetitions (strength).
- alertRule + alertRuleDetail:
  "0" / "0-0" none; "1" / "<fast>-<slow>" pace in seconds per km;
  "2" / "<lo>-<hi>" step cadence in steps/min; "3" / "<lo>-<hi>" heart-rate
  range in bpm, or "3" / "<zone>" a single heart-rate zone;
  "4" / "<lo>-<hi>" speed in km/h; "5" rowing stroke rate;
  "6" power in watts; "7"-"10" percentage ranges written
  "<anchor>-<lo>-<hi>", where the anchor is the lactate-threshold HR (7),
  lactate-threshold pace in s/km (8), max HR (9) or HR reserve (10);
  "-1" / "0-0" for pool swimming, which has no alerts.

Strength NODEs also name an exercise from the catalog at
`GET /sport/config/muscle`: `actionType` (its id there), `actionName`,
`selfWeightType` (1 = bodyweight), `mainPositions` / `subPositions` (muscle
ids), copied from the catalog entry. Any strength NODE can carry a load in
`strengthWeight`, "<tenths>-<mode>": mode 1 kg, 2 lb, 3 RM (all store tenths,
so "800-1" is 80 kg and "80-3" is 8 RM), 4 RPE and 5 body weight (no number).

HIIT / cross-training / Hyrox / Hybrid templates carry a `blockWorkout`
instead of a step tree; its shape is described by `describe_blocks`.
"""

from __future__ import annotations

import difflib
import re
from datetime import UTC, date, datetime, time, timedelta, tzinfo

SPORTS = {
    "outdoor_run": 1,
    "treadmill": 2,
    "outdoor_cycling": 3,
    "indoor_cycling": 4,
    "indoor_fitness": 8,
    "strength": 10,
    "core": 12,
    "pool_swim": 15,
    "jump_rope": 16,
    "stair_climbing": 17,
    "rowing": 18,
    "mountain_biking": 19,
    "bmx": 20,
    "race_walking": 21,
    "track_run": 22,
    "e_bike": 26,
    "e_mountain_bike": 27,
    "gravel_cycling": 28,
    "road_cycling": 29,
    "trail_cycling": 30,
}
_SPORT_NAMES = {v: k for k, v in SPORTS.items()}
# Block-style sports can be read (not built); name them so templates show a
# sport rather than "type N".
_SPORT_NAMES.update(
    {23: "hiit", 24: "cross_training", 25: "hyrox", 31: "hybrid", 32: "hyrox_simulation", 33: "hyrox_race_strategy"}
)
_RUNS = {SPORTS["outdoor_run"], SPORTS["treadmill"], SPORTS["track_run"]}
_STRENGTH, _SWIM = SPORTS["strength"], SPORTS["pool_swim"]

# "work" is the same step as "run", for sports where "run" reads oddly.
STEP_TYPES = {"warmup": "0", "run": "1", "work": "1", "rest": "2", "recovery": "3", "cooldown": "4"}
_STEP_NAMES = {"0": "warmup", "1": "run", "2": "rest", "3": "recovery", "4": "cooldown"}

# `intervalUnit` values. The names and direction of 3/4 come from the app's
# IntervalDurType enum (10.7.3): "0"+value serialises as unit 3 (lower than),
# "1"+value as unit 4 (higher than).
_UNIT_DISTANCE, _UNIT_TIME, _UNIT_CALORIES = "0", "1", "2"
_UNIT_HR_DROP, _UNIT_HR_RISE = "3", "4"
_UNIT_STROKES, _UNIT_LENGTHS, _UNIT_JUMPS = "5", "6", "7"
_UNIT_LAP, _UNIT_LAPS, _UNIT_REPS = "8", "9", "10"

# `alertRule` values (TrainingReminder enum in the app).
_ALERT_NONE, _ALERT_PACE, _ALERT_CADENCE, _ALERT_HR = "0", "1", "2", "3"
_ALERT_SPEED, _ALERT_ROWING, _ALERT_POWER = "4", "5", "6"
_ALERT_PCT_LTHR, _ALERT_PCT_LT_PACE = "7", "8"
_ALERT_PCT_MAX_HR, _ALERT_PCT_RESERVE_HR = "9", "10"
_ALERT_SWIM = "-1"

# `strengthWeight` modes (StrengthWeightUnit enum). 1, 2 and 3 store tenths;
# 4 and 5 carry no number.
_WEIGHT_KG, _WEIGHT_LB, _WEIGHT_RM, _WEIGHT_RPE, _WEIGHT_BODY = "1", "2", "3", "4", "5"
_EXERCISE_KEYS = ("actionType", "actionName", "selfWeightType", "mainPositions", "subPositions")

# Which step amounts and alerts each sport accepts (`supportIntervalUnits` and
# `supportAlertRules` from GET /users/training/types). Strength also takes
# repetitions (unit 10), which that endpoint omits but the app sends.
_UNITS_BY_SPORT = {
    1: {"0", "1", "2", "3", "4", "8"},
    2: {"1", "2", "3", "4", "8"},
    3: {"0", "1", "2", "3", "4", "8"},
    4: {"1", "2", "3", "4", "8"},
    8: {"1", "2", "3", "4", "8"},
    10: {"1", "2", "3", "4", "8", "10"},
    12: {"1", "2", "3", "4", "8"},
    15: {"6", "1", "8"},
    16: {"7", "1", "2", "3", "4", "8"},
    17: {"1", "2", "3", "4", "8"},
    18: {"5", "1", "2", "3", "4", "8"},
    19: {"0", "1", "2", "3", "4", "8"},
    20: {"0", "1", "2", "3", "4", "8"},
    21: {"0", "1", "2", "3", "4", "8"},
    22: {"0", "9", "1", "2", "3", "4", "8"},
    26: {"0", "1", "2", "3", "4", "8"},
    27: {"0", "1", "2", "3", "4", "8"},
    28: {"0", "1", "2", "3", "4", "8"},
    29: {"0", "1", "2", "3", "4", "8"},
    30: {"0", "1", "2", "3", "4", "8"},
}
_ALERTS_BY_SPORT = {
    1: {"1", "3", "2", "0", "7", "8", "9", "10"},
    2: {"1", "3", "2", "0", "7", "8", "9", "10"},
    3: {"4", "3", "0"},
    4: {"3", "0"},
    8: {"3", "0"},
    10: {"3", "0"},
    12: {"3", "0"},
    15: {"-1"},
    16: {"3", "0"},
    17: {"3", "0"},
    18: {"3", "5", "0"},
    19: {"4", "3", "0"},
    20: {"4", "3", "0"},
    21: {"1", "3", "2", "0"},
    22: {"1", "3", "2", "0", "7", "8", "9", "10"},
    26: {"4", "6", "3", "0"},
    27: {"4", "6", "3", "0"},
    28: {"4", "6", "3", "0"},
    29: {"4", "6", "3", "0"},
    30: {"4", "6", "3", "0"},
}

_PACE_RE = re.compile(r"^\s*(\d+):([0-5]\d)\s*$")
_RANGE_RE = re.compile(r"^\s*(\d+)\s*-\s*(\d+)\s*$")


class TemplateError(ValueError):
    pass


def _pace_s(s: str) -> int:
    m = _PACE_RE.match(s)
    if not m:
        raise TemplateError(f"Invalid pace {s!r}; use M:SS per km, e.g. 3:40")
    return int(m.group(1)) * 60 + int(m.group(2))


def _fmt_pace(sec: int) -> str:
    return f"{sec // 60}:{sec % 60:02d}"


def parse_pace_range(pace: str) -> tuple[int, int]:
    """ "3:35-3:45" -> (215, 225) seconds/km, fastest first. A single pace
    "3:40" becomes a +/-5 s window, since GPS pace wobbles on short reps."""
    parts = pace.split("-")
    if len(parts) == 1:
        p = _pace_s(parts[0])
        return p - 5, p + 5
    if len(parts) != 2:
        raise TemplateError(f"Invalid pace range {pace!r}; use e.g. 3:35-3:45")
    a, b = _pace_s(parts[0]), _pace_s(parts[1])
    return min(a, b), max(a, b)


def parse_hr_range(hr: str) -> tuple[int, int]:
    """ "120-145" -> (120, 145) bpm, lowest first."""
    return parse_int_range(hr, "heart-rate range")


def parse_int_range(text: str, what: str = "range") -> tuple[int, int]:
    """ "120-145" -> (120, 145), smaller first."""
    m = _RANGE_RE.match(text)
    if not m:
        raise TemplateError(f"Invalid {what} {text!r}; use e.g. 120-145")
    a, b = int(m.group(1)), int(m.group(2))
    return min(a, b), max(a, b)


def _pct_range(value: str, what: str) -> tuple[int, int, int]:
    """Three-part percentage detail: "<anchor>-<lo>-<hi>", e.g. "180-71-80"
    for 71-80% of a 180 bpm max HR. The app writes the anchor first so the
    watch can resolve the percentages without asking the phone."""
    parts = [p.strip() for p in str(value).split("-")]
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise TemplateError(f"Invalid {what} {value!r}; use <anchor>-<low>-<high>, e.g. 180-71-80")
    anchor, lo, hi = (int(p) for p in parts)
    if anchor <= 0:
        raise TemplateError(f"{what}: the anchor must be positive")
    return anchor, min(lo, hi), max(lo, hi)


def find_exercise(catalog: list[dict], exercise: int | str) -> dict:
    """The catalog entry for an exercise name (case-insensitive, exact) or
    `actionType` id. The catalog has ~1100 entries, some with repeated
    names; the first match wins."""
    want = str(exercise).strip()
    for e in catalog:
        if e.get("actionType") and (
            str(e["actionType"]) == want or str(e.get("actionName", "")).lower() == want.lower()
        ):
            return e
    names = [str(e.get("actionName")) for e in catalog if e.get("actionType")]
    words = [w for w in re.split(r"\W+", want.lower()) if len(w) > 2]
    near = [n for n in names if words and all(w in n.lower() for w in words)]
    near = near or difflib.get_close_matches(want, names, n=8, cutoff=0.5)
    hint = f"; similar: {', '.join(sorted(set(near))[:8])}" if near else ""
    raise TemplateError(f"No exercise {exercise!r} in the Zepp catalog{hint}")


# step field -> (intervalUnit, what the value means)
_AMOUNTS = {
    "distance_m": _UNIT_DISTANCE,
    "duration_s": _UNIT_TIME,
    "calories": _UNIT_CALORIES,
    "hr_below": _UNIT_HR_DROP,
    "hr_above": _UNIT_HR_RISE,
    "strokes": _UNIT_STROKES,
    "lengths": _UNIT_LENGTHS,
    "jumps": _UNIT_JUMPS,
    "laps": _UNIT_LAPS,
    "reps": _UNIT_REPS,
}


def _amount(step: dict, sport_id: int) -> tuple[str, int]:
    given = [k for k in _AMOUNTS if step.get(k)]
    if len(given) > 1:
        raise TemplateError(f"A step takes one of {', '.join(given)}, not several")
    if not given:
        return _UNIT_LAP, 8
    key = given[0]
    unit = _AMOUNTS[key]
    if unit not in _UNITS_BY_SPORT[sport_id]:
        raise TemplateError(f"{_SPORT_NAMES[sport_id]} steps can't use {key}")
    value = int(step[key])
    if value <= 0:
        raise TemplateError(f"{key} must be positive")
    return unit, value


# step field -> alertRule. Order matters only for the error message.
_ALERTS = {
    "pace": _ALERT_PACE,
    "cadence": _ALERT_CADENCE,
    "hr": _ALERT_HR,
    "hr_zone": _ALERT_HR,
    "speed": _ALERT_SPEED,
    "rowing_spm": _ALERT_ROWING,
    "power": _ALERT_POWER,
    "pct_lthr": _ALERT_PCT_LTHR,
    "pct_lt_pace": _ALERT_PCT_LT_PACE,
    "pct_max_hr": _ALERT_PCT_MAX_HR,
    "pct_reserve_hr": _ALERT_PCT_RESERVE_HR,
}
_PCT_ALERTS = ("pct_lthr", "pct_lt_pace", "pct_max_hr", "pct_reserve_hr")


def _alert(step: dict, sport_id: int) -> tuple[str, str]:
    """(alertRule, alertRuleDetail) for a step."""
    if sport_id == _SWIM:
        if any(step.get(k) for k in _ALERTS):
            raise TemplateError("pool_swim steps don't support alerts")
        return _ALERT_SWIM, "0-0"
    given = [k for k in _ALERTS if step.get(k) is not None and step.get(k) != ""]
    if len(given) > 1:
        raise TemplateError(f"A step takes one alert ({', '.join(given)} given)")
    if not given:
        return _ALERT_NONE, "0-0"
    key = given[0]
    rule = _ALERTS[key]
    if rule not in _ALERTS_BY_SPORT[sport_id]:
        raise TemplateError(f"{_SPORT_NAMES[sport_id]} steps don't support a {key} alert")
    value = step[key]
    if key == "pace":
        fast, slow = parse_pace_range(str(value))
        return rule, f"{fast}-{slow}"
    if key == "hr_zone":
        zone = int(value)
        if not 1 <= zone <= 5:
            raise TemplateError("hr_zone must be 1-5")
        return rule, str(zone)
    if key in _PCT_ALERTS:
        text = str(value)
        if key == "pct_lt_pace":
            # The anchor is a pace: accept M:SS as well as seconds.
            parts = text.split("-")
            if len(parts) == 3 and ":" in parts[0]:
                text = "-".join([str(_pace_s(parts[0])), *parts[1:]])
        anchor, lo, hi = _pct_range(text, f"{key} alert")
        return rule, f"{anchor}-{lo}-{hi}"
    lo, hi = parse_int_range(str(value), f"{key} alert")
    return rule, f"{lo}-{hi}"


_WEIGHTS = {
    "weight_kg": (_WEIGHT_KG, True),
    "weight_lb": (_WEIGHT_LB, True),
    "weight_rm": (_WEIGHT_RM, True),
    "weight_rpe": (_WEIGHT_RPE, False),
}


def _strength_weight(step: dict, entry: dict | None) -> str | None:
    """`strengthWeight` as "<value>-<mode>". Modes 1-3 store tenths of the
    number; 4 (RPE) and 5 (bodyweight) carry no number. With no explicit
    weight, an exercise defaults to bodyweight (0-5) or a bare kg load (0-1)."""
    given = [k for k in _WEIGHTS if step.get(k) is not None] + (["bodyweight"] if step.get("bodyweight") else [])
    if len(given) > 1:
        raise TemplateError(f"A strength step takes one weight ({', '.join(given)} given)")
    if given == ["bodyweight"]:
        return f"0-{_WEIGHT_BODY}"
    if given:
        mode, tenths = _WEIGHTS[given[0]]
        raw = float(step[given[0]])
        if raw < 0:
            raise TemplateError(f"{given[0]} must be non-negative")
        value = round(raw * 10) if tenths else 0
        if tenths and abs(value - raw * 10) > 1e-6:
            raise TemplateError(f"{given[0]} must be in steps of 0.1")
        return f"{value}-{mode}"
    if entry is not None:
        return f"0-{_WEIGHT_BODY if entry.get('selfWeightType') == 1 else _WEIGHT_KG}"
    return None


def _node(step: dict, sport_id: int, catalog: list[dict] | None = None) -> dict:
    kind = step.get("type")
    if kind not in STEP_TYPES:
        raise TemplateError(f"Step type must be one of {sorted(STEP_TYPES)}, got {kind!r}")
    unit, value = _amount(step, sport_id)
    alert, detail = _alert(step, sport_id)
    desc = step.get("note") or None
    if step.get("pace"):
        fast, slow = parse_pace_range(step["pace"])
        desc = desc or f"{_fmt_pace(fast)} - {_fmt_pace(slow)}"

    if (
        any(step.get(k) is not None for k in _WEIGHTS) or step.get("bodyweight") or step.get("exercise") is not None
    ) and (sport_id != _STRENGTH):
        raise TemplateError("exercise and weights are only for strength steps")

    action = dict.fromkeys(_EXERCISE_KEYS)
    entry = None
    if step.get("exercise") is not None:
        if catalog is None:
            raise TemplateError("Naming an exercise needs the Zepp exercise catalog")
        entry = find_exercise(catalog, step["exercise"])
        action = {k: entry.get(k) for k in _EXERCISE_KEYS}

    weight = _strength_weight(step, entry) if sport_id == _STRENGTH else None

    return {
        "children": None,
        "type": "NODE",
        "circleTimes": None,
        "trainingInterval": {
            "intervalType": STEP_TYPES[kind],
            "intervalUnit": unit,
            "intervalUnitValue": str(value),
            "alertRule": alert,
            "alertRuleDetail": detail,
            "lengthUnit": 0,
            "intervalDesc": desc,
            "strengthWeight": weight,
            **action,
            "intervalGuide": None,
        },
    }


def _item(step: dict, sport_id: int, catalog: list[dict] | None = None, nested: bool = False) -> dict:
    if "repeat" not in step:
        return _node(step, sport_id, catalog)
    if nested:
        raise TemplateError("Repeat blocks can't be nested")
    times, inner = step.get("repeat"), step.get("steps") or []
    if not isinstance(times, int) or times < 1:
        raise TemplateError("repeat must be a positive integer")
    if not inner:
        raise TemplateError("A repeat block needs at least one step")
    return {
        "children": [_item(s, sport_id, catalog, nested=True) for s in inner],
        "type": "CIRCLE",
        "circleTimes": times,
        "trainingInterval": None,
    }


def uses_exercises(steps: list[dict]) -> bool:
    """Whether any step names an exercise, i.e. the catalog is needed."""
    return any(
        s.get("exercise") is not None or uses_exercises(s.get("steps") or []) for s in steps if isinstance(s, dict)
    )


def build_template(
    title: str,
    steps: list[dict],
    sport: str = "outdoor_run",
    description: str = "",
    calendar_copy: bool = False,
    exercises: list[dict] | None = None,
) -> dict:
    """Request body for `PUT /users/training/templates`. `calendar_copy`
    marks it as the per-entry copy the app makes when scheduling.
    `exercises` is the catalog strength steps look their exercise up in."""
    if sport not in SPORTS:
        raise TemplateError(f"sport must be one of {sorted(SPORTS)}, got {sport!r}")
    if not title.strip():
        raise TemplateError("title is required")
    if not steps:
        raise TemplateError("steps is empty")
    sport_id = SPORTS[sport]
    children = [_item(s, sport_id, exercises) for s in steps]
    return {
        "trainingTypeId": sport_id,
        "title": title,
        "description": description,
        "trainingInterval": {
            "children": children,
            "type": "PARENT",
            "circleTimes": None,
            "trainingInterval": None,
            "childrenRoot": children,
            "subTrainingTypeId": None,
            "duration": None,
            "round": None,
            "restingTime": None,
            "templateType": None,
        },
        "target": None,
        "difficulty": None,
        "officialId": None,
        "sourceType": 1 if calendar_copy else None,
        "blockWorkout": None,
        "modalities": None,
        "totalTime": None,
    }


def build_calendar_entry(
    title: str, day: date, template_id: int | str, tz: tzinfo, start: time = time(18, 30), duration_min: int = 60
) -> dict:
    """Request body for `PUT /users/{uid}/training/calendar`."""
    start_dt = datetime.combine(day, start, tz)
    end_dt = start_dt + timedelta(minutes=duration_min)
    summary = " ".join(title.split())
    ical = (
        "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Training App//Schedule//EN\nCALSCALE:GREGORIAN\n"
        "BEGIN:VEVENT\nUID:\n"
        f"DTSTAMP:{datetime.now(UTC):%Y%m%dT%H%M%SZ}\n"
        f"DTSTART;VALUE=DATE:{day:%Y%m%d}\n"
        f"DTEND;VALUE=DATE:{day:%Y%m%d}\n"
        f"SUMMARY:{summary}\n"
        f"X-TRAINING-TEMPLATE-ID:{template_id}\n"
        "END:VEVENT\nEND:VCALENDAR\n"
    )
    return {
        "id": "",
        "title": title,
        "scheduledStartAt": int(start_dt.timestamp() * 1000),
        "scheduledEndAt": int(end_dt.timestamp() * 1000),
        "timezone": getattr(tz, "key", None) or str(tz),
        "isRecurring": False,
        "icalendarData": ical,
        "provider": "USER_CUSTOM",
        "status": 1,
    }


# ---- what each sport can encode -----------------------------------------

_AMOUNT_LABELS = {
    _UNIT_DISTANCE: "distance_m",
    _UNIT_TIME: "duration_s",
    _UNIT_CALORIES: "calories",
    _UNIT_HR_DROP: "hr_below",
    _UNIT_HR_RISE: "hr_above",
    _UNIT_STROKES: "strokes",
    _UNIT_LENGTHS: "lengths",
    _UNIT_JUMPS: "jumps",
    _UNIT_LAPS: "laps",
    _UNIT_REPS: "reps",
}
_ALERT_LABELS = {
    "0": None,
    "1": "pace",
    "2": "cadence",
    "3": "hr / hr_zone",
    "4": "speed",
    "5": "rowing_spm",
    "6": "power",
    "7": "pct_lthr",
    "8": "pct_lt_pace",
    "9": "pct_max_hr",
    "10": "pct_reserve_hr",
}


def sport_capabilities() -> list[dict]:
    """The sports this module can build and, per sport, the step amounts and
    alerts its templates accept (from `/users/training/types`, extended with
    the app's own encoding)."""
    out = []
    for name, sid in sorted(SPORTS.items(), key=lambda kv: kv[1]):
        units = _UNITS_BY_SPORT[sid]
        alerts = _ALERTS_BY_SPORT[sid]
        out.append(
            {
                "sport": name,
                "training_type_id": sid,
                "step_amounts": ["lap press"] + sorted(_AMOUNT_LABELS[u] for u in units if u in _AMOUNT_LABELS),
                "alerts": sorted(a for a in (_ALERT_LABELS.get(r) for r in alerts) if a),
            }
        )
    return out


# ---- reading back -------------------------------------------------------


def _amount_text(unit: str, value: str) -> str:
    if unit == _UNIT_DISTANCE:
        v = int(float(value))
        return f"{v / 1000:g} km" if v >= 1000 else f"{v} m"
    if unit == _UNIT_TIME:
        m, s = divmod(int(float(value)), 60)
        return f"{m} min" + (f" {s} s" if s else "") if m else f"{s} s"
    if unit == _UNIT_LAP:
        return "until lap press"
    if unit == _UNIT_CALORIES:
        return f"{value} kcal"
    if unit == _UNIT_HR_DROP:
        return f"until HR < {value}"
    if unit == _UNIT_HR_RISE:
        return f"until HR > {value}"
    if unit == _UNIT_STROKES:
        return f"{value} strokes"
    if unit == _UNIT_LENGTHS:
        return f"{value} lengths"
    if unit == _UNIT_JUMPS:
        return f"{value} jumps"
    if unit == _UNIT_LAPS:
        return f"{value} laps"
    if unit == _UNIT_REPS:
        return f"{value} reps"
    return f"unit {unit}={value}"


def _weight_text(strength_weight) -> str:
    tenths, _, mode = str(strength_weight or "").partition("-")
    numeric = tenths.replace(".", "").isdigit()
    if numeric and float(tenths) and mode in (_WEIGHT_KG, _WEIGHT_LB, _WEIGHT_RM):
        unit = {_WEIGHT_KG: "kg", _WEIGHT_LB: "lb", _WEIGHT_RM: "RM"}[mode]
        return f" @ {float(tenths) / 10:g} {unit}"
    if mode == _WEIGHT_RPE:
        return " @ RPE"
    return ""


def _alert_text(ti: dict) -> str:
    rule = str(ti.get("alertRule"))
    raw = str(ti.get("alertRuleDetail", ""))
    parts = raw.split("-")
    numeric = all(p.isdigit() for p in parts)
    if rule == _ALERT_PACE and len(parts) == 2 and numeric:
        return f" @ {_fmt_pace(int(parts[0]))}-{_fmt_pace(int(parts[1]))}/km"
    if rule == _ALERT_HR and len(parts) == 2 and numeric:
        return f" @ HR {parts[0]}-{parts[1]} bpm"
    if rule == _ALERT_CADENCE and len(parts) == 2 and numeric:
        return f" @ cadence {parts[0]}-{parts[1]} spm"
    if rule == _ALERT_SPEED and len(parts) == 2 and numeric:
        return f" @ {parts[0]}-{parts[1]} km/h"
    if rule == _ALERT_ROWING and len(parts) == 2 and numeric:
        return f" @ {parts[0]}-{parts[1]} strokes/min"
    if rule == _ALERT_POWER and len(parts) == 2 and numeric:
        return f" @ {parts[0]}-{parts[1]} W"
    if (
        rule in (_ALERT_PCT_LTHR, _ALERT_PCT_LT_PACE, _ALERT_PCT_MAX_HR, _ALERT_PCT_RESERVE_HR)
        and len(parts) == 3
        and numeric
    ):
        anchor, lo, hi = int(parts[0]), parts[1], parts[2]
        if rule == _ALERT_PCT_LTHR:
            return f" @ {lo}-{hi}% of lactate-threshold HR {anchor}"
        if rule == _ALERT_PCT_LT_PACE:
            return f" @ {lo}-{hi}% of lactate-threshold pace {_fmt_pace(anchor)}/km"
        if rule == _ALERT_PCT_MAX_HR:
            return f" @ {lo}-{hi}% of max HR {anchor}"
        return f" @ {lo}-{hi}% of HR reserve {anchor}"
    if rule == _ALERT_HR and len(parts) == 1 and numeric:
        return f" @ HR zone {parts[0]}"
    if rule not in ("0", "-1", "None"):
        return f" (alert {rule}: {ti.get('alertRuleDetail')})"
    return ""


def _describe_node(ti: dict, work: str = "run") -> str:
    kind = _STEP_NAMES.get(str(ti.get("intervalType")), f"type {ti.get('intervalType')}")
    kind = work if kind == "run" else kind
    amount = _amount_text(str(ti.get("intervalUnit")), ti.get("intervalUnitValue"))
    out = f"{kind} {ti['actionName']} {amount}" if ti.get("actionName") else f"{kind} {amount}"
    out += _weight_text(ti.get("strengthWeight"))
    out += _alert_text(ti)
    if ti.get("intervalDesc"):
        out += f" - {ti['intervalDesc']}"
    return out


def _detail(node: dict) -> dict:
    """A node's step detail. The app has written both names: older templates
    (and ours) use `trainingInterval`, 10.7.3's serializer uses
    `intervalDetailInfo`."""
    return node.get("trainingInterval") or node.get("intervalDetailInfo") or {}


def describe_steps(root: dict | None, work: str = "run") -> list[str]:
    """Steps as text. `work` names the main step type ("run" or "work")."""
    out = []
    for c in (root or {}).get("children") or []:
        if c.get("type") == "CIRCLE":
            inner = ", ".join(_describe_node(_detail(n), work) for n in c.get("children") or [])
            out.append(f"{c.get('circleTimes')}x [{inner}]")
        elif c.get("type") == "NODE":
            out.append(_describe_node(_detail(c), work))
    return out


def describe_blocks(block_workout: dict | None) -> list[str]:
    """Block-style workouts (HIIT/HYROX/Hybrid) as text. Their per-exercise
    `durationType` / `targetType` numbers are not decoded yet, so they are
    shown raw."""
    out = []
    for i, block in enumerate((block_workout or {}).get("blocks") or [], 1):
        head = f"block {i}"
        if block.get("subTrainingTypeId") is not None:
            head += f" (type {block['subTrainingTypeId']})"
        if block.get("rounds"):
            head += f" {block['rounds']} rounds"
        if block.get("repeat"):
            head += f" repeat {block['repeat']}"
        for key, label in (
            ("work", "work"),
            ("intervalRest", "rest"),
            ("emomInterval", "EMOM"),
            ("duration", "duration"),
            ("timecap", "time cap"),
            ("repeatRest", "repeat rest"),
        ):
            if block.get(key) is not None:
                head += f" {label} {block[key]}s"
        out.append(head)
        for e in block.get("exercises") or []:
            name = e.get("actionName") or f"action {e.get('actionType')}"
            line = f"  {name}"
            if e.get("durationValue") is not None:
                line += f" {e['durationValue']:g} (duration type {e.get('durationType')})"
            if e.get("targetValue") is not None:
                line += f", target {e['targetValue']}"
            if e.get("weightValue") is not None:
                line += f", weight {e['weightValue']}"
            if e.get("exerciseRest") is not None:
                line += f", rest {e['exerciseRest']}s"
            if e.get("equipment"):
                line += f" [{e['equipment']}]"
            out.append(line)
    return out


def template_summary(t: dict) -> dict:
    sport_id = t.get("trainingTypeId")
    blocks = describe_blocks(t.get("blockWorkout"))
    return {
        "id": t.get("id"),
        "title": t.get("title"),
        "description": t.get("description") or None,
        "sport": _SPORT_NAMES.get(sport_id, f"type {sport_id}"),
        "calendar_copy": t.get("sourceType") == 1,
        "steps": describe_steps(
            t.get("trainingIntervals") or t.get("trainingInterval"), "run" if sport_id in _RUNS else "work"
        ),
        "blocks": blocks or None,
    }


# All-day (`DTSTART;VALUE=DATE:20260929`) or timed (`DTSTART;TZID=...:20261001T124900`).
_ICAL_DATE_RE = re.compile(r"DTSTART[^:\n]*:(\d{8})")
_ICAL_TEMPLATE_RE = re.compile(r"X-TRAINING-TEMPLATE-ID:(\d+)")


def calendar_entry_summary(e: dict, tz: tzinfo) -> dict:
    ical = e.get("icalendarData") or ""
    d = _ICAL_DATE_RE.search(ical)
    tpl = _ICAL_TEMPLATE_RE.search(ical)
    start = e.get("scheduledStartAt")
    return {
        "id": e.get("id"),
        "title": e.get("title"),
        "date": date.fromisoformat(d.group(1)).isoformat() if d else None,
        "start": datetime.fromtimestamp(start / 1000, tz).isoformat() if start else None,
        "template_id": int(tpl.group(1)) if tpl else None,
        "provider": e.get("provider"),
    }
