"""Dec 18, 2026 (owner: learn from why most candidates never go live): every research test reports where it stands on
the own-record A+ route, and the daily research plan says what goes live and which ideas are one check away.
Made-up trades only."""
import pathlib
import sys

import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import research as RS  # noqa: E402


def _trades(win_train, win_oos, days_oos, per_day=10, cond="bear_calm"):
    rows, rng = [], np.random.default_rng(7)
    for per, (start, days, w) in {"a": ("2010-01-04", 120, win_train), "b": ("2022-01-03", days_oos, win_oos)}.items():
        dates = pd.bdate_range(start, periods=days * 5)[::5][:days]
        for d in dates:
            for k in range(per_day):
                rows.append({"signal_date": d, "filled": True, "ret": 0.02 if rng.random() < w else -0.02, "condition": cond,
                             "spy_above200": 0.0, "vix_ratio": 1.0, "spy_ret5": 0.0, "ticker": f"T{k}"})
    return pd.DataFrame(rows)


def test_a_record_one_check_short_says_which_check():
    st = RS.aplus_route_status(_trades(0.85, 0.85, 20, per_day=20), "2022-01-01")
    assert not st["ok"] and st["n_missed"] == 1 and st["missed"][0]["key"] == "oos_days" and st["missed"][0]["value"] == 20
    assert "misses 1 check: signal days 2022-now 20 (needs >= 40)" in st["sentence"] and "quiet bear" in st["sentence"]
    ok = RS.aplus_route_status(_trades(0.85, 0.85, 60), "2022-01-01")
    assert ok["ok"] and "passes every check" in ok["sentence"]
    none = RS.aplus_route_status(_trades(0.6, 0.6, 60), "2022-01-01")
    assert not none["ok"] and "only go live through the pooled model" in none["sentence"]


def test_the_daily_plan_names_ideas_one_check_away():
    latest = {"A": {"idea_id": "A", "label": "Alpha", "verdict": "candidate", "tested_at": "2026-12-18T15:20:00-08:00",
                    "aplus_route": {"ok": False, "n_missed": 1, "missed": [{"key": "oos_days", "label": "Signal days 2022-now", "value": 18, "need": ">= 40"}]}},
              "B": {"idea_id": "B", "label": "Beta", "verdict": "rejected", "tested_at": "2026-12-18T15:25:00-08:00",
                    "aplus_route": {"ok": False, "n_missed": 1, "missed": [{"key": "oos_win", "label": "Win rate 2022-now", "value": 0.7, "need": ">= 75%"}]}},
              "C": {"idea_id": "C", "label": "Gamma", "verdict": "watch", "tested_at": "2026-12-17T15:25:00-08:00",
                    "aplus_route": {"ok": False, "n_missed": 3, "missed": []}},
              "D": {"idea_id": "D", "label": "Delta", "verdict": "candidate", "tested_at": "2026-12-10T15:25:00-08:00"}}
    les = RS.design_lesson(latest)
    assert [x["id"] for x in les["one_check_from_aplus"]] == ["A"]          # rejected and 3-check ideas are not listed
    assert "2 ideas have passed research as candidates" in les["sentence"] and "Alpha (signal days 2022-now)" in les["sentence"]
