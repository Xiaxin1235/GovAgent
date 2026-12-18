"""One dataset per process. Keep run files separate from data and source."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "output" / "govagent"
_LOCK = threading.RLock()


def safe_output(path):
    raw = Path(path).absolute()
    dest = raw.resolve()
    allowed = ROOT / "output"
    if allowed.is_symlink() or allowed.resolve() != allowed:
        raise ValueError("Output directory must be local to the checkout")
    if raw.is_relative_to(allowed) and not dest.is_relative_to(allowed):
        raise ValueError("Output must not leave the checkout through a link")
    if (raw.is_relative_to(ROOT) or dest.is_relative_to(ROOT)) and not dest.is_relative_to(allowed):
        raise ValueError("Run directories cannot overwrite sources or data")
    return dest


@contextmanager
def chart_scope(charts):
    """The shared renderer reads this environment variable at call time."""
    key = "TEACHER_EVAL_CHARTS_DIR"
    with _LOCK:
        original = os.environ.get(key)
        os.environ[key] = str(charts)
        try:
            yield
        finally:
            if original is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = original


def _absolute_config(source, target):
    """Resolve each user-specified path relative to the configuration file."""
    source = Path(source).expanduser().resolve(strict=True)
    config = json.loads(source.read_text(encoding="utf-8-sig"))

    def resolve(value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Invalid dataset path")
        return str((source.parent / Path(value).expanduser()).resolve(strict=True))

    if not isinstance(config, dict) or not isinstance(config.get("data"), dict):
        raise ValueError("Invalid dataset configuration")
    if set(config["data"]) != {"source", "base_v1", "mapping_v5"}:
        raise ValueError("Register source, base_v1 and mapping_v5")
    for item in config["data"].values():
        if not isinstance(item, dict) or not isinstance(item.get("SHA256"), str):
            raise ValueError("Every registered input requires SHA256")
        item["path"] = resolve(item["path"])
    config["registry"] = resolve(config["registry"])
    if config.get("uncollected_items"):
        config["uncollected_items"] = resolve(config["uncollected_items"])
    target.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    return target


def _clear_registration_caches():
    from packages.core import research_data

    from .contracts import (
        corps_scope_names,
        filter_types,
        historical_region_counts,
        region_metadata,
    )

    for func in (
        region_metadata,
        historical_region_counts,
        corps_scope_names,
        filter_types,
        research_data._load,
    ):
        func.cache_clear()


@contextmanager
def dataset(config=None):
    """A fresh synthetic overlay is the only implicit data source."""
    from packages.core import research_data
    from scripts.generate_synthetic_data import generate

    with tempfile.TemporaryDirectory(prefix="govagent-data-") as temp:
        if config is None:
            path = Path(generate(Path(temp) / "demo", with_overlay=True)["overlay_config"])
        else:
            path = _absolute_config(config, Path(temp) / "resolved.json")
        names = (
            "TEACHER_EVAL_RESEARCH_CONFIG",
            "TEACHER_EVAL_RESEARCH_DISABLE",
            "TEACHER_EVAL_DATA_DB",
        )
        saved = {name: os.environ.pop(name, None) for name in names}
        _clear_registration_caches()
        os.environ[names[0]] = str(path)
        try:
            if not research_data.enabled():
                raise ValueError("Research overlay is unavailable")
            identity = research_data.identity()
            if not {"source", "base_v1", "mapping_v5"} <= identity.keys():
                raise ValueError("The registered school-year overlay requires three inputs")
            registry = research_data.registry()
            if not isinstance(registry.get("provinces"), list) or not all(
                isinstance(registry.get(k), dict)
                for k in (
                    "name_candidates",
                    "province_aliases",
                    "parent_by_city",
                    "city_aliases",
                    "district_parents",
                    "city_parent_ties",
                )
            ):
                raise ValueError(
                    "Incomplete geography registry. Regenerate the overlay or update the registry."
                )
            if research_data.config().get("uncollected_items"):
                from packages.core.item_collection import rules

                values = rules().get("items_by_year")
                if not isinstance(values, dict) or not all(
                    year in registry["application_years"]
                    and isinstance(ids, list)
                    and all(type(i) is int and 1 <= i <= 83 for i in ids)
                    and len(ids) == len(set(ids))
                    for year, ids in values.items()
                ):
                    raise ValueError("Invalid annual item availability list")
            yield identity
        finally:
            _clear_registration_caches()
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
