"""
Structured-workout templates and training-calendar entries, in the shapes the
Zepp app (10.7.3) sends to `PUT /users/training/templates` and
`PUT /users/{uid}/training/calendar`. Reverse-engineered from captured app
traffic; field meanings below are what was observed, not documented.

A template is a tree: a PARENT root whose children are NODE steps or CIRCLE
repeat blocks (CIRCLE children are NODEs). Each NODE's `trainingInterval`:
- intervalType: 0 warm-up, 1 work, 2 rest, 3 recovery, 4 cool-down
- intervalUnit + intervalUnitValue (both strings): "0" distance in metres,
  "1" time in seconds, "8" until the lap button is pressed (value "8").
  From app-made templates: "2" calories (kcal), "4" a heart-rate threshold
  in bpm (reach it / drop to it - which one is unknown; "3" is presumably
  the other), "6" pool lengths (pool swimming), "10" repetitions (strength).
- alertRule + alertRuleDetail: "0" / "0-0" none; "1" / "<fast>-<slow>" pace
  range in seconds per km (e.g. "220-270" = 3:40-4:30/km); "2" / "<lo>-<hi>"
  step cadence in steps/min (the watch shows it as cadence - "2" only exists
  for running/walking sports); "3" / "<lo>-<hi>" heart-rate range in bpm
  ("3" is the only target strength/core/indoor-cycling support, per
  `supportAlertRules` in /users/training/types) - the app also sends "3"
  with a single number, taken to be a heart-rate zone; "4" / "<lo>-<hi>"
  speed in km/h (cycling, inferred); "-1" for pool swimming, which has no
  alerts; "9" / "<max>-<lo>-<hi>" HR range as % of max HR (unverified)

Strength NODEs also name an exercise from the catalog at
`GET /sport/config/muscle`: `actionType` (its id there), `actionName`,
`selfWeightType` (1 = bodyweight), `mainPositions` / `subPositions` (muscle
ids), copied from the catalog entry. Any strength NODE can carry a load in
`strengthWeight`, "<tenths of a kg>-<mode>": "800-1" is 80 kg, "0-1" no
load, and "0-5" is what the app sent for steps set to body weight.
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
    "track_run": 22,
}
_SPORT_NAMES = {v: k for k, v in SPORTS.items()}
_RUNS = {SPORTS["outdoor_run"], SPORTS["treadmill"], SPORTS["track_run"]}
_STRENGTH, _SWIM = SPORTS["strength"], SPORTS["pool_swim"]
# Which sports take distance steps (`supportIntervalUnits` in /users/training/types).
_DISTANCE = {SPORTS["outdoor_run"], SPORTS["track_run"], SPORTS["outdoor_cycling"]}

# "work" is the same step as "run", for sports where "run" reads oddly.
STEP_TYPES = {"warmup": "0", "run": "1", "work": "1", "rest": "2", "recovery": "3", "cooldown": "4"}
_STEP_NAMES = {"0": "warmup", "1": "run", "2": "rest", "3": "recovery", "4": "cooldown"}

_UNIT_DISTANCE, _UNIT_TIME, _UNIT_CALORIES, _UNIT_LENGTHS, _UNIT_LAP, _UNIT_REPS = "0", "1", "2", "6", "8", "10"
_ALERT_NONE, _ALERT_PACE, _ALERT_CADENCE, _ALERT_HR, _ALERT_SPEED = "0", "1", "2", "3", "4"
_ALERT_SWIM = "-1"
_WEIGHT_KG, _WEIGHT_BODY = "1", "5"  # the <mode> of strengthWeight
_EXERCISE_KEYS = ("actionType", "actionName", "selfWeightType", "mainPositions", "subPositions")

_PACE_RE = re.compile(r"^\s*(\d+):([0-5]\d)\s*$")
_HR_RE = re.compile(r"^\s*(\d{2,3})\s*-\s*(\d{2,3})\s*$")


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
    m = _HR_RE.match(hr)
    if not m:
        raise TemplateError(f"Invalid heart-rate range {hr!r}; use e.g. 120-145")
    a, b = int(m.group(1)), int(m.group(2))
    return min(a, b), max(a, b)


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


def _amount(step: dict, sport_id: int) -> tuple[str, int]:
    given = [k for k in ("distance_m", "duration_s", "reps", "lengths") if step.get(k)]
    if len(given) > 1:
        raise TemplateError(f"A step takes one of {', '.join(given)}, not several")
    if not given:
        return _UNIT_LAP, 8
    key = given[0]
    sport = _SPORT_NAMES[sport_id]
    if key == "distance_m" and sport_id not in _DISTANCE:
        raise TemplateError(f"{sport} steps can't use distance_m")
    if key == "reps" and sport_id != _STRENGTH:
        raise TemplateError("reps are only for strength steps")
    if key == "lengths" and sport_id != _SWIM:
        raise TemplateError("lengths are only for pool_swim steps")
    unit = {"distance_m": _UNIT_DISTANCE, "duration_s": _UNIT_TIME, "reps": _UNIT_REPS, "lengths": _UNIT_LENGTHS}[key]
    value = int(step[key])
    if value <= 0:
        raise TemplateError(f"{key} must be positive")
    return unit, value


def _node(step: dict, sport_id: int, catalog: list[dict] | None = None) -> dict:
    kind = step.get("type")
    if kind not in STEP_TYPES:
        raise TemplateError(f"Step type must be one of {sorted(STEP_TYPES)}, got {kind!r}")
    unit, value = _amount(step, sport_id)

    alert, detail, desc = _ALERT_NONE, "0-0", step.get("note") or None
    if sport_id == _SWIM:
        alert = _ALERT_SWIM
    if step.get("pace") and step.get("hr"):
        raise TemplateError("A step takes a pace or an hr alert, not both")
    if step.get("pace") and sport_id not in _RUNS:
        raise TemplateError("pace alerts are only for running sports")
    if step.get("hr") and sport_id == _SWIM:
        raise TemplateError("pool_swim steps don't support alerts")
    if step.get("hr"):
        lo, hi = parse_hr_range(step["hr"])
        alert, detail = _ALERT_HR, f"{lo}-{hi}"
    elif step.get("pace"):
        fast, slow = parse_pace_range(step["pace"])
        alert, detail = _ALERT_PACE, f"{fast}-{slow}"
        desc = desc or f"{_fmt_pace(fast)} - {_fmt_pace(slow)}"

    action = dict.fromkeys(_EXERCISE_KEYS)
    weight = None
    if step.get("weight_kg") is not None:
        if sport_id != _STRENGTH:
            raise TemplateError("weight_kg is only for strength steps")
        tenths = round(float(step["weight_kg"]) * 10)
        if tenths < 0 or abs(tenths - float(step["weight_kg"]) * 10) > 1e-6:
            raise TemplateError("weight_kg must be non-negative, in steps of 0.1 kg")
        weight = f"{tenths}-{_WEIGHT_KG}"
    if step.get("exercise") is not None:
        if sport_id != _STRENGTH:
            raise TemplateError("exercise is only for strength steps")
        if catalog is None:
            raise TemplateError("Naming an exercise needs the Zepp exercise catalog")
        entry = find_exercise(catalog, step["exercise"])
        action = {k: entry.get(k) for k in _EXERCISE_KEYS}
        if weight is None:
            weight = f"0-{_WEIGHT_BODY if entry.get('selfWeightType') == 1 else _WEIGHT_KG}"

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


# ---- reading back -------------------------------------------------------


def _describe_node(ti: dict, work: str = "run") -> str:
    kind = _STEP_NAMES.get(str(ti.get("intervalType")), f"type {ti.get('intervalType')}")
    kind = work if kind == "run" else kind
    unit, value = str(ti.get("intervalUnit")), ti.get("intervalUnitValue")
    if unit == _UNIT_DISTANCE:
        v = int(value)
        amount = f"{v / 1000:g} km" if v >= 1000 else f"{v} m"
    elif unit == _UNIT_TIME:
        m, s = divmod(int(value), 60)
        amount = f"{m} min" + (f" {s} s" if s else "") if m else f"{s} s"
    elif unit == _UNIT_LAP:
        amount = "until lap press"
    elif unit == _UNIT_REPS:
        amount = f"{value} reps"
    elif unit == _UNIT_LENGTHS:
        amount = f"{value} lengths"
    elif unit == _UNIT_CALORIES:
        amount = f"{value} kcal"
    else:
        amount = f"unit {unit}={value}"
    out = f"{kind} {amount}"
    if ti.get("actionName"):
        out = f"{kind} {ti['actionName']} {amount}"
    tenths, _, mode = str(ti.get("strengthWeight") or "").partition("-")
    if mode == _WEIGHT_KG and tenths.isdigit() and int(tenths):
        out += f" @ {int(tenths) / 10:g} kg"
    rule, parts = str(ti.get("alertRule")), str(ti.get("alertRuleDetail", "")).split("-")
    numeric = all(p.isdigit() for p in parts)
    if rule == _ALERT_PACE and len(parts) == 2 and numeric:
        out += f" @ {_fmt_pace(int(parts[0]))}-{_fmt_pace(int(parts[1]))}/km"
    elif rule == _ALERT_HR and len(parts) == 2 and numeric:
        out += f" @ HR {parts[0]}-{parts[1]} bpm"
    elif rule == _ALERT_CADENCE and len(parts) == 2 and numeric:
        out += f" @ cadence {parts[0]}-{parts[1]} spm"
    elif rule == "9" and len(parts) == 3 and numeric:
        out += f" @ HR {parts[1]}-{parts[2]}% of max {parts[0]}"
    elif rule == _ALERT_HR and len(parts) == 1 and numeric:
        out += f" @ HR zone {parts[0]}"
    elif rule == _ALERT_SPEED and len(parts) == 2 and numeric:
        out += f" @ {parts[0]}-{parts[1]} km/h"
    elif rule not in ("0", "-1", "None"):
        out += f" (alert {rule}: {ti.get('alertRuleDetail')})"
    if ti.get("intervalDesc"):
        out += f" - {ti['intervalDesc']}"
    return out


def describe_steps(root: dict | None, work: str = "run") -> list[str]:
    """Steps as text. `work` names the main step type ("run" or "work")."""
    out = []
    for c in (root or {}).get("children") or []:
        if c.get("type") == "CIRCLE":
            inner = ", ".join(_describe_node(n.get("trainingInterval") or {}, work) for n in c.get("children") or [])
            out.append(f"{c.get('circleTimes')}x [{inner}]")
        elif c.get("type") == "NODE":
            out.append(_describe_node(c.get("trainingInterval") or {}, work))
    return out


def template_summary(t: dict) -> dict:
    sport_id = t.get("trainingTypeId")
    return {
        "id": t.get("id"),
        "title": t.get("title"),
        "description": t.get("description") or None,
        "sport": _SPORT_NAMES.get(sport_id, f"type {sport_id}"),
        "calendar_copy": t.get("sourceType") == 1,
        "steps": describe_steps(
            t.get("trainingIntervals") or t.get("trainingInterval"), "run" if sport_id in _RUNS else "work"
        ),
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
