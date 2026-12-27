"""Public programmatic Python API for ScienceExtreme.

Provides a clean, researcher-friendly interface for querying all 11 integrated
tourism and hospitality data platforms directly from Python scripts and Jupyter
Notebooks without launching the desktop GUI.

Examples:
    ```python
    import scienceextreme as se

    se.list_connectors()
    info = se.describe_connector("eurostat_tourism")
    df = se.fetch(
        "eurostat_tourism",
        destinations=["BG", "BG341"],
        start_year=2022,
        end_year=2025,
    )
    ```
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import tempfile
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Union

import pandas as pd

from connectors.registry import CONNECTOR_REGISTRY, get_connector, list_connectors
from core.engine import ScienceExtremeEngine
from core.geo_scope import parse_destination_line


DestinationInput = Union[str, Dict[str, Any]]
DestinationsArg = Optional[Union[DestinationInput, Sequence[DestinationInput]]]


# Exact mapping from connector_id -> ScienceExtremeEngine config section and defaults
_CONNECTOR_SPECS: Dict[str, Dict[str, Any]] = {
    "booking": {
        "config_section": "filters",
        "requires_browser": True,
        "supports_year_range": False,
        "defaults": {
            "property_types": ["hotels"],
            "no_dates": False,
            "checkin": None,
            "checkout": None,
            "adults": 2,
            "currency": "EUR",
            "site_lang": "en-us",
            "max_pages": 2,
            "sort_order": "stars_desc",
            "geo_scope_mode": "strict",
            "geo_enforce": True,
            "geo_allowlist_text": "",
            "auto_split_subqueries": True,
        },
        "table_map": {
            "csv": "data",
            "reviews_csv": "reviews",
        },
    },
    "google_maps": {
        "config_section": "filters",
        "requires_browser": True,
        "supports_year_range": False,
        "defaults": {
            "property_types": ["hotels"],
            "no_dates": True,
            "site_lang": "en-us",
            "max_pages": 2,
            "geo_scope_mode": "strict",
            "geo_enforce": True,
            "geo_allowlist_text": "",
            "auto_split_subqueries": True,
        },
        "table_map": {
            "csv": "data",
            "reviews_csv": "reviews",
        },
    },
    "eurostat_aviation": {
        "config_section": "eurostat",
        "requires_browser": False,
        "supports_year_range": True,
        "defaults": {
            "start_year": 2015,
            "end_year": 2026,
            "include_avia_tf_apal": True,
            "include_avia_paoa": True,
        },
        "table_map": {
            "csv": "monthly",
            "annual_csv": "annual",
            "long_csv": "long",
        },
    },
    "eurostat_tourism": {
        "config_section": "eurostat_tourism",
        "requires_browser": False,
        "supports_year_range": True,
        "defaults": {
            "start_year": 2018,
            "end_year": 2026,
            "include_monthly": True,
            "include_regional": True,
            "include_platforms": True,
        },
        "table_map": {
            "csv": "monthly",
            "regional_csv": "regional",
            "sci_csv": "sci",
        },
    },
    "eurostat_business": {
        "config_section": "eurostat_business",
        "requires_browser": False,
        "supports_year_range": True,
        "defaults": {
            "start_year": 2018,
            "end_year": 2026,
            "include_bd": True,
            "include_macro": True,
            "include_cities": True,
        },
        "table_map": {
            "csv": "macro",
            "bd_csv": "business_demography",
            "cities_csv": "cities",
        },
    },
    "ntr_bulgaria": {
        "config_section": "ntr",
        "requires_browser": False,
        "supports_year_range": False,
        "defaults": {
            "property_type_val": "",
            "property_type_label": "Всички",
            "star_category": "",
            "settlement": "",
            "keyword": "",
            "beds_from": None,
            "beds_to": None,
            "fetch_details": True,
            "anonymize_persons": True,
            "include_contacts": False,
        },
        "table_map": {
            "csv": "accommodations",
            "mun_csv": "by_municipality",
            "type_star_csv": "by_type_star",
        },
    },
    "nsi_bulgaria": {
        "config_section": "nsi",
        "requires_browser": False,
        "supports_year_range": True,
        "defaults": {
            "start_year": 2018,
            "end_year": 2026,
            "include_tourism": True,
            "include_business": False,
            "include_regional": False,
            "custom_ids": "",
        },
        "table_map": {
            "csv": "tourism_monthly",
            "annual_csv": "tourism_annual",
            "multi_csv": "multi_dataset",
        },
    },
    "oecd_tourism": {
        "config_section": "oecd_tourism",
        "requires_browser": False,
        "supports_year_range": True,
        "defaults": {
            "start_year": 2018,
            "end_year": 2026,
            "include_flows": True,
            "include_economy": True,
            "include_enterprises": True,
        },
        "table_map": {
            "csv": "summary",
            "tidy_csv": "tidy",
        },
    },
    "eu_tourism_dashboard": {
        "config_section": "eu_tourism_dashboard",
        "requires_browser": False,
        "supports_year_range": True,
        "defaults": {
            "start_year": 2019,
            "end_year": 2026,
            "include_green": True,
            "include_digital": True,
            "include_socio_economic": True,
            "include_descriptors": True,
        },
        "table_map": {
            "csv": "wide",
            "tidy_csv": "tidy",
        },
    },
    "nacid_ras": {
        "config_section": "nacid_ras",
        "requires_browser": False,
        "supports_year_range": False,
        "defaults": {
            "habilitated_only": True,
            "max_profiles": 0,
            "delay_min": 0.7,
            "delay_max": 1.5,
            "timeout": 60,
            "verify_ssl": True,
            "nrs_cache_path": "",
            "reprocess_only": False,
            "include_raw": True,
            "page_size": 25,
        },
        "table_map": {
            "csv": "catalog_venues",
            "publications_csv": "publications",
            "area_summary_csv": "area_summary",
            "flags_csv": "error_flags",
        },
    },
    "nacid_nrs": {
        "config_section": "nacid_nrs",
        "requires_browser": False,
        "supports_year_range": False,
        "defaults": {
            "active_only": False,
            "page_size": 100,
            "delay_min": 0.7,
            "delay_max": 1.5,
            "timeout": 45,
            "verify_ssl": True,
            "cache_path": "",
            "probe_before_fetch": True,
            "fallback_to_cache_on_unavailable": True,
            "use_cache_only": False,
            "fail_if_unavailable": False,
        },
        "table_map": {
            "csv": "editions",
            "summary_csv": "summary_by_status",
        },
    },
}

_BROWSER_COMPLIANCE_KEYS = {
    "anonymize",
    "anon_prefix",
    "geo_audit",
    "jitter_min",
    "jitter_max",
    "auto_retry",
    "headless",
    "proxy_server",
    "include_ground_truth",
    "use_persistent_profile",
}

_BROWSER_CLASSIFIER_KEYS = {
    "virtual_reception",
    "urban_vacation_sr",
    "custom_files",
}


def _normalize_connector_id(connector_id: str) -> str:
    """Validate and normalize a connector identifier."""
    if not isinstance(connector_id, str) or not connector_id.strip():
        available = ", ".join(CONNECTOR_REGISTRY.keys())
        raise ValueError(f"connector_id must be a non-empty string. Available: {available}")
    cid = connector_id.lower().strip()
    if cid not in CONNECTOR_REGISTRY:
        available = ", ".join(CONNECTOR_REGISTRY.keys())
        raise ValueError(f"Unknown connector '{connector_id}'. Available: {available}")
    return cid


def _normalize_destinations(destinations: DestinationsArg) -> List[Dict[str, Any]]:
    """Normalize string, dict, or sequence of destinations into engine destination records."""
    if destinations is None:
        return []
    if isinstance(destinations, (str, dict)):
        items: Sequence[DestinationInput] = [destinations]
    else:
        items = list(destinations)

    normalized: List[Dict[str, Any]] = []
    for item in items:
        if isinstance(item, dict):
            if not item.get("name") and not item.get("url"):
                raise ValueError(f"Destination dict must contain 'name' or 'url': {item!r}")
            normalized.append(dict(item))
        elif isinstance(item, str):
            parsed = parse_destination_line(item)
            if parsed:
                normalized.append(parsed)
        else:
            raise TypeError(
                f"Destination items must be str or dict, got {type(item).__name__}: {item!r}"
            )
    return normalized


def _run_coro(coro: Awaitable[Any]) -> Any:
    """Execute an async coroutine safely from both scripts and running event loops (Jupyter)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _read_csv_safe(path: Optional[Path]) -> pd.DataFrame:
    """Read an exported UTF-8-SIG CSV into a DataFrame, returning an empty DataFrame if blank."""
    if path is None:
        return pd.DataFrame()
    p = Path(path)
    if not p.exists() or p.stat().st_size == 0:
        return pd.DataFrame()
    try:
        return pd.read_csv(p, encoding="utf-8-sig")
    except pd.errors.EmptyDataError:
        return pd.DataFrame()


def describe_connector(connector_id: str) -> Dict[str, Any]:
    """Return structured metadata, capabilities, datasets, and options for a connector.

    Args:
        connector_id: Registered connector identifier (see `list_connectors()`).

    Returns:
        Dictionary containing platform metadata, browser requirement, available dataset/dataflow/indicator codes, exported table names, and supported session option defaults.

    Raises:
        ValueError: If `connector_id` is not registered.
    """
    cid = _normalize_connector_id(connector_id)
    conn = get_connector(cid)
    caps = conn.get_capabilities()
    spec = _CONNECTOR_SPECS[cid]

    datasets: List[str] = []
    if "datasets" in caps:
        datasets = list(caps["datasets"])
    elif "dataflows" in caps:
        datasets = list(caps["dataflows"])
    elif cid == "eu_tourism_dashboard":
        catalog = getattr(conn, "catalog", {}) or {}
        datasets = list(catalog.get("indicators", {}).keys())

    return {
        "id": cid,
        "name": conn.platform_name,
        "requires_browser": bool(caps.get("requires_browser", spec["requires_browser"])),
        "supports_dates": bool(caps.get("supports_dates", False)),
        "supports_reviews": bool(caps.get("supports_reviews", False)),
        "config_section": spec["config_section"],
        "tables": list(spec["table_map"].values()),
        "default_options": dict(spec["defaults"]),
        "datasets": datasets,
        "capabilities": dict(caps),
    }


def build_session_config(
    connector_id: str,
    destinations: DestinationsArg = None,
    *,
    start_year: Optional[int] = None,
    end_year: Optional[int] = None,
    output_dir: Optional[Union[str, Path]] = None,
    export_xlsx: bool = True,
    export_csv: bool = True,
    language: str = "en",
    resume_dir: Optional[Union[str, Path]] = None,
    **options: Any,
) -> Dict[str, Any]:
    """Build a validated `ScienceExtremeEngine` session configuration.

    Args:
        connector_id: Registered connector identifier (e.g., `"eurostat_tourism"`, `"nsi_bulgaria"`, `"ntr_bulgaria"`, `"oecd_tourism"`, `"eu_tourism_dashboard"`, `"eurostat_aviation"`, `"eurostat_business"`, `"booking"`, or `"google_maps"`).
        destinations: Single location/code string, sequence of strings, or list of destination dicts. Optional for national/EU-wide connectors such as `ntr_bulgaria`, `nsi_bulgaria`, `oecd_tourism`, and `eu_tourism_dashboard`.
        start_year: Start year for time-series API connectors.
        end_year: End year for time-series API connectors.
        output_dir: Base output directory for exported session folders.
        export_xlsx: Whether to generate the multi-sheet Excel workbook.
        export_csv: Whether to generate UTF-8-SIG CSV tables.
        language: Language for `Methodology_Summary_*.txt` (`"en"` or `"bg"`).
        resume_dir: Optional existing session folder to resume from checkpoints.
        **options: Connector-specific keyword arguments (see `describe_connector(cid)["default_options"]`). For browser connectors (`booking`, `google_maps`), also accepts `selected_fields`, `review_extreme`, `classifiers`, `compliance`, and flat compliance/classifier flags such as `headless=True` or `anonymize=True`.

    Returns:
        Configuration dictionary accepted directly by `ScienceExtremeEngine.run_session`.

    Raises:
        ValueError: If `connector_id` is unknown or an unrecognized option is passed.
    """
    cid = _normalize_connector_id(connector_id)
    spec = _CONNECTOR_SPECS[cid]
    section_name = spec["config_section"]
    section_cfg = dict(spec["defaults"])

    if spec["supports_year_range"]:
        if start_year is not None:
            section_cfg["start_year"] = int(start_year)
        if end_year is not None:
            section_cfg["end_year"] = int(end_year)
    elif start_year is not None or end_year is not None:
        raise ValueError(
            f"Connector '{cid}' does not use start_year/end_year. "
            "Use connector-specific options instead (see describe_connector)."
        )

    config: Dict[str, Any] = {
        "destinations": _normalize_destinations(destinations),
        "output": {
            "base_dir": str(output_dir) if output_dir is not None else "outputs",
            "export_xlsx": bool(export_xlsx),
            "export_csv": bool(export_csv),
            "ui_language": language,
        },
    }
    if resume_dir is not None:
        config["output"]["resume_dir"] = str(resume_dir)

    remaining = dict(options)

    if spec["requires_browser"]:
        if "selected_fields" in remaining:
            config["selected_fields"] = list(remaining.pop("selected_fields"))

        cls_cfg: Dict[str, Any] = {
            "virtual_reception": True,
            "urban_vacation_sr": False,
            "custom_files": [],
        }
        if "classifiers" in remaining:
            cls_cfg.update(remaining.pop("classifiers") or {})
        for k in list(remaining.keys()):
            if k in _BROWSER_CLASSIFIER_KEYS:
                cls_cfg[k] = remaining.pop(k)
        config["classifiers"] = cls_cfg

        comp_cfg: Dict[str, Any] = {
            "anonymize": False,
            "anon_prefix": "OBJ_",
            "geo_audit": True,
            "jitter_min": 2.5,
            "jitter_max": 5.5,
            "auto_retry": True,
            "headless": True,
            "proxy_server": "",
            "include_ground_truth": True,
            "use_persistent_profile": False,
        }
        if "compliance" in remaining:
            comp_cfg.update(remaining.pop("compliance") or {})
        for k in list(remaining.keys()):
            if k in _BROWSER_COMPLIANCE_KEYS:
                comp_cfg[k] = remaining.pop(k)
        config["compliance"] = comp_cfg

        rev_cfg: Dict[str, Any] = {"enabled": False, "max_pages": 0, "text_only": False}
        if "review_extreme" in remaining:
            rev_val = remaining.pop("review_extreme")
            if isinstance(rev_val, bool):
                rev_cfg["enabled"] = rev_val
            elif isinstance(rev_val, dict):
                rev_cfg.update(rev_val)
            else:
                raise TypeError("review_extreme must be a bool or dict")
        config["review_extreme"] = rev_cfg

        if "filters" in remaining:
            section_cfg.update(remaining.pop("filters") or {})

    # Allow passing custom_ids as a sequence for NSI Bulgaria
    if cid == "nsi_bulgaria" and "custom_ids" in remaining:
        raw_cids = remaining["custom_ids"]
        if isinstance(raw_cids, (list, tuple, set)):
            remaining["custom_ids"] = ", ".join(str(x).strip() for x in raw_cids if str(x).strip())

    # Route remaining kwargs into the connector's section, rejecting unknown keys
    unknown: List[str] = []
    for k, v in remaining.items():
        if k in section_cfg:
            section_cfg[k] = v
        else:
            unknown.append(k)

    if unknown:
        valid_keys = sorted(section_cfg.keys())
        raise ValueError(
            f"Unknown option(s) for connector '{cid}': {', '.join(unknown)}. "
            f"Valid options: {', '.join(valid_keys)}"
        )

    config[section_name] = section_cfg
    return config


async def async_export_package(
    connector_id: str,
    destinations: DestinationsArg = None,
    output_dir: Union[str, Path] = "outputs",
    *,
    start_year: Optional[int] = None,
    end_year: Optional[int] = None,
    export_xlsx: bool = True,
    export_csv: bool = True,
    language: str = "en",
    resume_dir: Optional[Union[str, Path]] = None,
    log_callback: Optional[Callable[[str], None]] = None,
    **options: Any,
) -> Dict[str, Optional[Path]]:
    """Asynchronously execute a session and export the complete scientific output package.

    Generates the standardized multi-sheet Excel workbook (with Codebook and
    Audit_Log), UTF-8-SIG CSV files, and `Methodology_Summary_*.txt`.

    Args:
        connector_id: Registered connector identifier.
        destinations: Target destinations, regions, airports, countries, or URLs.
        output_dir: Directory where the timestamped session folder will be created.
        start_year: Optional start year for time-series API connectors.
        end_year: Optional end year for time-series API connectors.
        export_xlsx: Whether to export `Dataset_Unified_*.xlsx`.
        export_csv: Whether to export UTF-8-SIG CSV files.
        language: Methodology summary language (`"en"` or `"bg"`).
        resume_dir: Optional existing session folder to resume from.
        log_callback: Optional callback receiving progress log lines. Defaults to a silent no-op for clean programmatic usage.
        **options: Additional connector-specific options.

    Returns:
        Dictionary mapping artifact keys (`"xlsx"`, `"csv"`, `"methodology"`, `"session_dir"`, and connector-specific CSV keys) to `pathlib.Path`.
    """
    cid = _normalize_connector_id(connector_id)
    config = build_session_config(
        cid,
        destinations=destinations,
        start_year=start_year,
        end_year=end_year,
        output_dir=output_dir,
        export_xlsx=export_xlsx,
        export_csv=export_csv,
        language=language,
        resume_dir=resume_dir,
        **options,
    )
    engine = ScienceExtremeEngine(
        connector_id=cid,
        log_callback=log_callback or (lambda _msg: None),
    )
    return await engine.run_session(config)


def export_package(
    connector_id: str,
    destinations: DestinationsArg = None,
    output_dir: Union[str, Path] = "outputs",
    *,
    start_year: Optional[int] = None,
    end_year: Optional[int] = None,
    export_xlsx: bool = True,
    export_csv: bool = True,
    language: str = "en",
    resume_dir: Optional[Union[str, Path]] = None,
    log_callback: Optional[Callable[[str], None]] = None,
    **options: Any,
) -> Dict[str, Optional[Path]]:
    """Execute a session synchronously and export the complete scientific output package.

    Safe to call from both standard Python scripts and Jupyter Notebooks.
    See `async_export_package()` for full parameter documentation.
    """
    return _run_coro(
        async_export_package(
            connector_id,
            destinations=destinations,
            output_dir=output_dir,
            start_year=start_year,
            end_year=end_year,
            export_xlsx=export_xlsx,
            export_csv=export_csv,
            language=language,
            resume_dir=resume_dir,
            log_callback=log_callback,
            **options,
        )
    )


async def async_fetch(
    connector_id: str,
    destinations: DestinationsArg = None,
    *,
    start_year: Optional[int] = None,
    end_year: Optional[int] = None,
    return_all_tables: bool = False,
    keep_files: bool = False,
    output_dir: Optional[Union[str, Path]] = None,
    language: str = "en",
    log_callback: Optional[Callable[[str], None]] = None,
    **options: Any,
) -> Union[pd.DataFrame, Dict[str, pd.DataFrame]]:
    """Asynchronously fetch data from any integrated connector directly into pandas.

    By default runs in a temporary working directory (exporting only lightweight
    CSV tables) and cleans up temporary files after loading them into memory.

    Args:
        connector_id: Registered connector identifier (e.g., `"eurostat_tourism"`).
        destinations: Target destinations, NUTS codes, airports, countries, or URLs.
        start_year: Optional start year for time-series API connectors.
        end_year: Optional end year for time-series API connectors.
        return_all_tables: If `False` (default), returns the primary `pandas.DataFrame` (falling back to the first non-empty table when the primary block is disabled). If `True`, returns a dictionary mapping logical table names (see `describe_connector(connector_id)["tables"]`) to DataFrames.
        keep_files: If `True` (or if `output_dir` is provided), persists the full scientific output package on disk instead of deleting temp files.
        output_dir: Optional destination directory when persisting exported files.
        language: Language for `Methodology_Summary_*.txt` when files are kept.
        log_callback: Optional callback receiving progress log messages.
        **options: Connector-specific keyword arguments.

    Returns:
        A single `pandas.DataFrame` when `return_all_tables=False`, or a `dict[str, pandas.DataFrame]` when `return_all_tables=True`.
    """
    cid = _normalize_connector_id(connector_id)
    table_map = _CONNECTOR_SPECS[cid]["table_map"]
    persist = bool(keep_files or output_dir is not None)

    def _load_tables(exported: Dict[str, Optional[Path]]) -> Union[pd.DataFrame, Dict[str, pd.DataFrame]]:
        tables: Dict[str, pd.DataFrame] = {}
        for export_key, logical_name in table_map.items():
            if export_key in exported:
                tables[logical_name] = _read_csv_safe(exported.get(export_key))

        if return_all_tables:
            return tables

        primary_name = table_map["csv"]
        primary_df = tables.get(primary_name, pd.DataFrame())
        if not primary_df.empty or len(primary_df.columns) > 0:
            return primary_df
        for df in tables.values():
            if not df.empty or len(df.columns) > 0:
                return df
        return primary_df

    if persist:
        exported = await async_export_package(
            cid,
            destinations=destinations,
            output_dir=output_dir or "outputs",
            start_year=start_year,
            end_year=end_year,
            export_xlsx=True,
            export_csv=True,
            language=language,
            log_callback=log_callback,
            **options,
        )
        return _load_tables(exported)

    with tempfile.TemporaryDirectory(prefix=f"scienceextreme_{cid}_") as tmp_dir:
        exported = await async_export_package(
            cid,
            destinations=destinations,
            output_dir=tmp_dir,
            start_year=start_year,
            end_year=end_year,
            export_xlsx=False,
            export_csv=True,
            language=language,
            log_callback=log_callback,
            **options,
        )
        return _load_tables(exported)


def fetch(
    connector_id: str,
    destinations: DestinationsArg = None,
    *,
    start_year: Optional[int] = None,
    end_year: Optional[int] = None,
    return_all_tables: bool = False,
    keep_files: bool = False,
    output_dir: Optional[Union[str, Path]] = None,
    language: str = "en",
    log_callback: Optional[Callable[[str], None]] = None,
    **options: Any,
) -> Union[pd.DataFrame, Dict[str, pd.DataFrame]]:
    """Fetch data synchronously from any integrated connector directly into pandas.

    Safe to call from both standard Python scripts and Jupyter Notebooks.
    See `async_fetch()` for full parameter documentation.
    """
    return _run_coro(
        async_fetch(
            connector_id,
            destinations=destinations,
            start_year=start_year,
            end_year=end_year,
            return_all_tables=return_all_tables,
            keep_files=keep_files,
            output_dir=output_dir,
            language=language,
            log_callback=log_callback,
            **options,
        )
    )


__all__ = [
    "CONNECTOR_REGISTRY",
    "list_connectors",
    "get_connector",
    "describe_connector",
    "build_session_config",
    "fetch",
    "async_fetch",
    "export_package",
    "async_export_package",
]
