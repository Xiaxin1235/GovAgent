"""The report, aggregation and item lookup must use one annual availability registry."""

import json
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path

import pytest

from govagent.contracts import frozen_layer
from govagent.storage import dataset
from scripts.generate_synthetic_data import generate
from scripts.school_engine import connect


def fixture(base, ids):
    p = Path(generate(base, with_overlay=True)["overlay_config"])
    cfg = json.loads(p.read_bytes())
    src = Path(cfg["data"]["source"]["path"])
    # Only a private, newly generated fixture is edited before registration.
    with closing(sqlite3.connect(src)) as conn, conn:
        conn.execute("UPDATE answers SET value=0, normalized_value=0 WHERE question_id IN (8,9)")
    cfg["data"]["source"]["SHA256"] = sha256(src.read_bytes()).hexdigest()
    cfg["uncollected_items"] = "availability.json"
    (base / "availability.json").write_text(
        json.dumps({"version": "unit", "items_by_year": {"2023": ids}}), encoding="utf-8"
    )
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return p


def test_missing_is_distinct_from_collected_zero(tmp_path):
    rules = frozen_layer().report_rules
    initial = rules()
    assert "当前配置未指定排除题项" in initial
    with dataset(fixture(tmp_path / "local", [8])) as identity:
        assert "item_collection" in identity
        assert "2023 年未采集题号 8" in rules() and "未指定排除题项" not in rules()
        with closing(connect()) as conn:
            values = conn.execute("""SELECT s.year,a.question_id,count(*),sum(value) FROM answers a
                JOIN schools s ON s.id=a.school_id WHERE a.question_id in (8,9) AND s.year IN ('2022','2023')
                GROUP BY 1,2 ORDER BY 1,2""").fetchall()
            assert [tuple(v) for v in values] == [
                ("2022", 8, 6, 0),
                ("2022", 9, 6, 0),
                ("2023", 9, 6, 0),
            ]
    assert rules() == initial


@pytest.mark.parametrize("invalid", [[1, 1], [-1], [84], [True], ["9"], None])
def test_invalid_annual_lists(tmp_path, invalid):
    with (
        pytest.raises(ValueError, match="availability"),
        dataset(fixture(tmp_path / "local", invalid)),
    ):
        pytest.fail("Invalid annual register accepted")
