from datetime import UTC

import normalize as N


def test_hr_minutes_decodes_sentinels():
    raw = bytes([60, 0, 254, 255, 120] + [70] * 1435)
    out = N.hr_minutes({"date": "2026-10-21", "hr_bytes": raw})
    assert len(out["hr"]) == 1440
    assert out["hr"][:5] == [60, None, None, None, 120]
    assert out["coverage_min"] == 1437
    assert out["min_hr"] == 60 and out["max_hr"] == 120


def test_hr_minutes_pads_short_days():
    out = N.hr_minutes({"date": "2026-10-21", "hr_bytes": bytes([80] * 600)})
    assert len(out["hr"]) == 1440 and out["coverage_min"] == 600 and out["hr"][-1] is None


def test_hrv_nights_joins_across_midnight_and_splits_on_gaps():
    tz = UTC
    day = 86_400_000
    d0 = 1796083200000  # 2026-12-01T00:00Z
    items = [
        # evening of Nov 30, stored under Nov 30
        {"start_ms": d0 - 2 * 3_600_000, "samples": [{"s": 0, "hrv": 50}, {"s": 60_000, "hrv": 0}]},
        # Dec 1: rest of that night, then the next evening
        {"start_ms": d0, "samples": [{"s": 60_000, "hrv": 60}, {"s": day - 60_000, "hrv": 70}]},
        {"start_ms": d0 + day, "samples": [{"s": 0, "hrv": 80}]},
    ]
    nights = N.hrv_nights(items, tz)
    assert [(n["date"], n["n"]) for n in nights] == [("2026-12-01", 2), ("2026-12-02", 2)]
    assert nights[0]["start"].startswith("2026-11-30T22:00")
    assert [s["rmssd"] for s in nights[1]["samples"]] == [70, 80]
