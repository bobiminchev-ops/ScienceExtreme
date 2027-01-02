"""ScienceExtreme v1.2 Core Async Playwright Engine (Supply-Side + ReviewExtreme Demand-Side)."""

import asyncio
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
import pandas as pd
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from connectors.registry import get_connector
from core.checkpoint import CheckpointManager
from core.classifiers import ClassifierEngine
from core.compliance import evaluate_geo_audit, jitter_sleep, strip_pii
from core.exporter import ScientificExporter
from core.geo_scope import canonicalize_direct_url, expand_destinations_for_scope, parse_allowlist_text
from core.review_extreme import ReviewCheckpointManager, aggregate_property_reviews


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36"
)


class ScienceExtremeEngine:
    SOFTWARE_VERSION = "2.1.0"

    def __init__(
        self,
        connector_id: str = "booking",
        log_callback: Optional[Callable[[str], None]] = None,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
        stats_callback: Optional[Callable[[Dict[str, int]], None]] = None,
        fraction_callback: Optional[Callable[[float, str], None]] = None,
    ):
        self.connector = get_connector(connector_id)
        self.classifiers = ClassifierEngine()
        self.exporter = ScientificExporter()
        self.log_cb = log_callback or (lambda msg: print(msg))
        self.progress_cb = progress_callback or (lambda cur, tot, stage: None)
        self.stats_cb = stats_callback or (lambda stats: None)
        self.fraction_cb = fraction_callback or (lambda pct, stage: None)

        self._stop_requested = False
        self._pause_event = asyncio.Event()
        self._pause_event.set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def request_pause(self) -> None:
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._pause_event.clear)
        else:
            self._pause_event.clear()
        self.log_cb("[ENGINE] Pause requested. Waiting for current step to finish...")

    def request_resume(self) -> None:
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._pause_event.set)
        else:
            self._pause_event.set()
        self.log_cb("[ENGINE] Resuming session...")

    def request_stop(self) -> None:
        self._stop_requested = True
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._pause_event.set)
        else:
            self._pause_event.set()
        self.log_cb("[ENGINE] Stop requested. Exporting collected records safely...")

    async def _check_pause_stop(self) -> bool:
        await self._pause_event.wait()
        return self._stop_requested

    CHANNEL_PRIORITY: Tuple[Optional[str], ...] = ("chrome", "msedge", None)

    @staticmethod
    def get_default_profile_dir() -> Path:
        if getattr(sys, "frozen", False):
            return Path(sys.executable).resolve().parent / "chrome_profile"
        return Path(__file__).resolve().parent.parent / "chrome_profile"

    @staticmethod
    def get_google_profile_dir() -> Path:
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / ".local" / "share"))
        return base / "ScienceExtreme" / "google_chrome_profile"

    @staticmethod
    def find_google_chrome_binary() -> Optional[str]:
        candidates = []
        if os.name == "nt":
            for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
                root = os.environ.get(var)
                if root:
                    candidates.append(Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe")
        for name in ("google-chrome", "google-chrome-stable", "chrome"):
            path = shutil.which(name)
            if path:
                candidates.append(Path(path))
        return next((str(p) for p in candidates if p.is_file()), None)

    @classmethod
    def open_google_profile_for_login(cls) -> Path:
        target = cls.get_google_profile_dir()
        binary = cls.find_google_chrome_binary()
        if not binary:
            raise RuntimeError("Google Chrome not found / Google Chrome не е намерен.")
        target.mkdir(parents=True, exist_ok=True)
        subprocess.Popen([binary, f"--user-data-dir={target}", "--no-first-run",
                          "--no-default-browser-check", "https://accounts.google.com/"], close_fds=True)
        return target

    @staticmethod
    def find_local_chrome_binary() -> Optional[str]:
        candidates: List[str] = []
        if os.name == "nt":
            for env_var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
                root_dir = os.environ.get(env_var)
                if root_dir:
                    candidates.append(str(Path(root_dir) / "Google" / "Chrome" / "Application" / "chrome.exe"))
        for cmd_name in ("chrome", "google-chrome", "google-chrome-stable", "chromium"):
            found = shutil.which(cmd_name)
            if found:
                candidates.append(found)
        if os.name == "nt":
            for env_var in ("PROGRAMFILES(X86)", "PROGRAMFILES"):
                root_dir = os.environ.get(env_var)
                if root_dir:
                    candidates.append(str(Path(root_dir) / "Microsoft" / "Edge" / "Application" / "msedge.exe"))
        for c in candidates:
            if c and Path(c).exists():
                return c
        return None

    @classmethod
    def open_profile_for_login(cls, profile_dir: Optional[Path] = None) -> Path:
        """Launch native Chrome with a dedicated user-data-dir (no automation flags) for one-time Google Sign-In."""
        target_dir = Path(profile_dir) if profile_dir else cls.get_default_profile_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        chrome_bin = cls.find_local_chrome_binary()
        if not chrome_bin:
            raise RuntimeError("Google Chrome executable was not found on this system.")
        subprocess.Popen(
            [
                chrome_bin,
                f"--user-data-dir={target_dir}",
                "--no-first-run",
                "--no-default-browser-check",
                "https://accounts.google.com/",
            ],
            close_fds=True,
        )
        return target_dir

    async def _attach_route_blocker(self, page: Any) -> None:
        is_gmaps = getattr(self.connector, "platform_id", "") == "google_maps"

        async def block_aggressively(route):
            rtype = route.request.resource_type
            if is_gmaps:
                # Google Maps SPA requires fonts/canvas assets to mount place panels properly
                if rtype == "media":
                    await route.abort()
                else:
                    await route.continue_()
            else:
                if rtype in ["image", "media", "font"]:
                    await route.abort()
                else:
                    await route.continue_()

        await page.route("**/*", block_aggressively)

    async def _open_session_browser(
        self,
        p: Any,
        headless: bool,
        proxy_server: Optional[str],
        use_persistent_profile: bool,
        locale: str,
        accept_language: str,
    ) -> Dict[str, Any]:
        """Initialize Chrome (default) in either Clean-Room isolated mode or Persistent Profile mode."""
        base_kwargs: Dict[str, Any] = {"headless": headless, "chromium_sandbox": True}
        if proxy_server and proxy_server.strip():
            base_kwargs["proxy"] = {"server": proxy_server.strip()}

        if use_persistent_profile and getattr(self.connector, "platform_id", "") == "google_maps":
            profile_dir = self.get_google_profile_dir()
            binary = self.find_google_chrome_binary()
            if not binary:
                raise RuntimeError("Google Chrome not found / Google Chrome не е намерен.")
            profile_dir.mkdir(parents=True, exist_ok=True)
            kw = dict(base_kwargs)
            kw.update(executable_path=binary, headless=False,
                      viewport={"width": 1920, "height": 1080}, locale=locale,
                      extra_http_headers={"Accept-Language": accept_language})
            try:
                ctx = await p.chromium.launch_persistent_context(str(profile_dir), **kw)
            except Exception as exc:
                raise RuntimeError("Close the dedicated Chrome login window and retry. / Затворете прозореца за вход в Chrome и опитайте отново.") from exc
            self.log_cb("[GOOGLE] Dedicated persistent Chrome session; sign-in status not yet verified.")
            return {"browser": None, "persistent_ctx": ctx, "channel": "chrome"}

        if use_persistent_profile:
            profile_dir = self.get_default_profile_dir()
            profile_dir.mkdir(parents=True, exist_ok=True)
            last_err: Optional[Exception] = None
            for channel in (self.CHANNEL_PRIORITY if not use_persistent_profile else ('chrome', 'msedge')):
                try:
                    kw = dict(base_kwargs)
                    if channel:
                        kw["channel"] = channel
                    kw.update({
                        "user_agent": DEFAULT_USER_AGENT,
                        "viewport": {"width": 1920, "height": 1080},
                        "locale": locale,
                        "extra_http_headers": {"Accept-Language": accept_language},
                        "args": ["--disable-blink-features=AutomationControlled"],
                    })
                    if getattr(self.connector, "platform_id", "") == "google_maps":
                        kw.pop("user_agent", None)
                        kw.pop("args", None)
                    p_ctx = await p.chromium.launch_persistent_context(str(profile_dir), **kw)
                    self.log_cb(
                        f"[ENGINE] Persistent profile launched via {channel or 'bundled-chromium'}: {profile_dir}"
                    )
                    return {"browser": None, "persistent_ctx": p_ctx, "channel": channel}
                except Exception as exc:
                    last_err = exc
                    continue
            raise RuntimeError(
                f"Папката chrome_profile е заключена от отворен прозорец на Chrome ({profile_dir}). "
                f"Затворете прозореца на профила на Chrome и натиснете Старт отново."
            )

        for channel in self.CHANNEL_PRIORITY:
            try:
                kw = dict(base_kwargs)
                if channel:
                    kw["channel"] = channel
                browser = await p.chromium.launch(**kw)
                self.log_cb(f"[ENGINE] Clean-Room browser launched via channel: {channel or 'bundled-chromium'}")
                return {"browser": browser, "persistent_ctx": None, "channel": channel}
            except Exception:
                continue
        raise RuntimeError(
            "Unable to launch Chrome, Edge, or Playwright Chromium. "
            "Run 'playwright install chromium' once or ensure Chrome/Edge is installed."
        )

    async def _acquire_page(self, session_handle: Dict[str, Any], locale: str, accept_language: str):
        p_ctx = session_handle.get("persistent_ctx")
        if p_ctx is not None:
            # Reuse existing initial tab if open so Chrome doesn't flicker opening/closing tabs
            existing_pages = [pg for pg in p_ctx.pages if not pg.is_closed()]
            if existing_pages:
                page = existing_pages[0]
                session_handle["reused_primary_page"] = True
            else:
                page = await p_ctx.new_page()
                session_handle["reused_primary_page"] = False
            if not getattr(page, "_se_route_attached", False):
                await self._attach_route_blocker(page)
                page._se_route_attached = True
            return None, page
        browser = session_handle["browser"]
        context_opts = {
            "viewport": {"width": 1920, "height": 1080},
            "locale": locale,
            "extra_http_headers": {"Accept-Language": accept_language},
        }
        if getattr(self.connector, "platform_id", "") != "google_maps":
            context_opts["user_agent"] = DEFAULT_USER_AGENT
        context = await browser.new_context(**context_opts)
        page = await context.new_page()
        await self._attach_route_blocker(page)
        return context, page

    async def _release_page(self, context: Any, page: Any) -> None:
        if context is not None:
            await context.close()

    async def _close_session_browser(self, session_handle: Dict[str, Any]) -> None:
        p_ctx = session_handle.get("persistent_ctx")
        browser = session_handle.get("browser")
        if p_ctx is not None:
            await p_ctx.close()
        if browser is not None:
            await browser.close()

    def _emit_stats(
        self,
        records_by_url: Dict[str, Dict[str, Any]],
        excluded_total: int = 0,
        reviews_total: int = 0,
    ) -> None:
        vals = list(records_by_url.values())
        self.stats_cb({
            "ok": sum(1 for r in vals if r.get("Extraction_Status") == "OK"),
            "partial": sum(1 for r in vals if r.get("Extraction_Status") == "PARTIAL"),
            "error": sum(1 for r in vals if r.get("Extraction_Status") == "EXTRACTION_ERROR"),
            "geo_flag": sum(1 for r in vals if r.get("Geo_Audit_Flag") not in (None, "OK", "DISABLED", "DIRECT_URL", "NAME_SEARCH")),
            "excluded": excluded_total,
            "reviews": reviews_total,
        })

    async def run_session(self, config: Dict[str, Any]) -> Dict[str, Optional[Path]]:
        self._loop = asyncio.get_running_loop()
        self._stop_requested = False
        self._pause_event.set()

        if getattr(self.connector, "platform_id", "") == "eurostat_aviation":
            return await self._run_eurostat_aviation_session(config)
        if getattr(self.connector, "platform_id", "") == "ntr_bulgaria":
            return await self._run_ntr_bulgaria_session(config)
        if getattr(self.connector, "platform_id", "") == "eurostat_tourism":
            return await self._run_eurostat_tourism_session(config)
        if getattr(self.connector, "platform_id", "") == "eurostat_business":
            return await self._run_eurostat_business_session(config)
        if getattr(self.connector, "platform_id", "") == "nsi_bulgaria":
            return await self._run_nsi_bulgaria_session(config)
        if getattr(self.connector, "platform_id", "") == "oecd_tourism":
            return await self._run_oecd_tourism_session(config)
        if getattr(self.connector, "platform_id", "") == "eu_tourism_dashboard":
            return await self._run_eu_tourism_dashboard_session(config)
        if getattr(self.connector, "platform_id", "") == "nacid_ras":
            return await self._run_nacid_ras_session(config)
        if getattr(self.connector, "platform_id", "") == "nacid_nrs":
            return await self._run_nacid_nrs_session(config)

        start_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        filters = dict(config.get("filters", {}))
        selected_fields = config.get("selected_fields", [
            "Property_Name", "Property_Type", "Star_Category",
            "Location_Area", "Distance_Center_km",
            "Overall_Rating_Raw", "Review_Count", "ADR_EUR", "Score_Staff"
        ])
        cls_cfg = config.get("classifiers", {})
        comp_cfg = config.get("compliance", {})
        out_cfg = config.get("output", {})
        rev_cfg = config.get("review_extreme", {"enabled": False, "max_pages": 0, "text_only": False})
        rev_enabled = bool(rev_cfg.get("enabled", False))

        geo_scope_mode = filters.get("geo_scope_mode", "strict")
        geo_enforce = bool(filters.get("geo_enforce", True))
        auto_split = bool(filters.get("auto_split_subqueries", True))
        manual_allow = parse_allowlist_text(filters.get("geo_allowlist_text", ""))
        no_dates = bool(filters.get("no_dates", False))

        from connectors.booking.connector import matches_star_category_filter, normalize_star_categories

        is_booking_run = getattr(self.connector, "platform_id", "") == "booking"
        star_categories = normalize_star_categories(filters.get("star_categories")) if is_booking_run else []
        star_filter_active = bool(star_categories)
        star_filter_display = (
            ", ".join("Unrated (0★)" if c == "0" else f"{c}★" for c in star_categories)
            if star_filter_active
            else "ALL"
        )
        star_excluded_count = 0

        def _is_star_excluded(rec_obj: Dict[str, Any], item_obj: Dict[str, Any]) -> bool:
            if not star_filter_active:
                return False
            if item_obj.get("Direct_URL") or item_obj.get("Property_Name_Search"):
                return False
            if rec_obj.get("Extraction_Status") == "EXTRACTION_ERROR":
                return False
            return not matches_star_category_filter(rec_obj.get("Star_Category"), star_categories)

        for custom_file in cls_cfg.get("custom_files", []):
            loaded = self.classifiers.load_custom_file(Path(custom_file))
            self.log_cb(f"[CLASSIFIERS] Loaded custom dictionaries: {loaded}")

        if out_cfg.get("resume_dir"):
            session_dir = Path(out_cfg["resume_dir"])
        else:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            plat_slug = getattr(self.connector, "platform_id", "data") or "data"
            session_dir = Path(out_cfg.get("base_dir", "outputs")) / f"ScienceExtreme_{plat_slug}_{stamp}"
        session_dir.mkdir(parents=True, exist_ok=True)
        google_run = getattr(self.connector, "platform_id", "") == "google_maps"
        def review_log(message: str) -> None:
            self.log_cb(message)
            if google_run:
                try:
                    with (session_dir / "Google_Review_Diagnostics.txt").open("a", encoding="utf-8") as diag:
                        diag.write(datetime.now(timezone.utc).isoformat(timespec="seconds") + " " + message + "\n")
                except OSError:
                    self.log_cb("[GOOGLE DIAGNOSTICS] Could not write diagnostic file.")
        if google_run and rev_enabled:
            review_log("ScienceExtreme 2.1.0: rendered Google reviews only; no verified completeness or fixed date cutoff.")

        checkpoint = CheckpointManager(session_dir / "_checkpoint.jsonl")
        existing_records = checkpoint.load_all()
        if existing_records:
            self.log_cb(f"[CHECKPOINT] Resuming session with {len(existing_records)} already saved properties.")

        rev_checkpoint = ReviewCheckpointManager(session_dir / "_reviews_checkpoint.jsonl")
        reviews_by_url: Dict[str, List[Dict[str, Any]]] = rev_checkpoint.load_grouped()
        if reviews_by_url:
            existing_rev_cnt = sum(len(v) for v in reviews_by_url.values())
            self.log_cb(f"[REVIEWEXTREME CHECKPOINT] Restored {existing_rev_cnt} reviews across {len(reviews_by_url)} properties.")

        site_lang = filters.get("site_lang", "en-us")
        locale = "bg-BG" if site_lang.lower().startswith("bg") else "en-US"
        accept_lang = "bg-BG,bg;q=0.9,en;q=0.8" if locale == "bg-BG" else "en-US,en;q=0.9"
        jitter_min = float(comp_cfg.get("jitter_min", 2.5))
        jitter_max = float(comp_cfg.get("jitter_max", 5.5))
        enable_geo_audit = bool(comp_cfg.get("geo_audit", True))
        effective_geo_enforce = enable_geo_audit and geo_enforce

        raw_destinations = config.get("destinations", [])
        direct_url_dests = [d for d in raw_destinations if d.get("is_direct_url") and d.get("url")]
        search_dests = [d for d in raw_destinations if not (d.get("is_direct_url") and d.get("url"))]

        expanded_destinations = expand_destinations_for_scope(
            destinations=search_dests,
            geo_scope_mode=geo_scope_mode,
            manual_allowlist=manual_allow,
            auto_split_subqueries=auto_split,
        )

        geo_stats = {"excluded_stage1": 0, "excluded_stage2": 0, "excluded_name_mismatch": 0}
        discovered_all: List[Dict[str, Any]] = []
        seen_urls = set()

        # Enqueue explicitly pasted single-hotel URLs directly (skip Stage 1 search discovery)
        for d in direct_url_dests:
            clean_u = canonicalize_direct_url(str(d["url"]))
            if clean_u and clean_u not in seen_urls:
                seen_urls.add(clean_u)
                discovered_all.append({
                    "Destination_Query": d.get("name") or "Direct URL",
                    "Search_Subquery": clean_u,
                    "Destination_Category": d.get("category", "Direct URL"),
                    "Property_URL": clean_u,
                    "Country_Code_URL": self.connector.extract_country_code(clean_u),
                    "Expected_Country_Code": d.get("country_code"),
                    "Card_Distance_km": None,
                    "Card_Address_Text": None,
                    "Direct_URL": True,
                })

        use_persistent_profile = bool(comp_cfg.get("use_persistent_profile", False))
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            session_handle = await self._open_session_browser(
                p,
                headless=bool(comp_cfg.get("headless", False)),
                proxy_server=comp_cfg.get("proxy_server"),
                use_persistent_profile=use_persistent_profile,
                locale=locale,
                accept_language=accept_lang,
            )

            try:
                # STAGE 1: DISCOVERY
                if direct_url_dests:
                    self.log_cb(f"[DIRECT URL MODE] {len(direct_url_dests)} single-property URL(s) queued directly (skipping search discovery).")
                if expanded_destinations:
                    star_tag = f" | Stars={star_filter_display}" if star_filter_active else ""
                    self.log_cb(
                        f"=== STAGE 1: URL DISCOVERY ({len(expanded_destinations)} queries | "
                        f"Geo Scope={geo_scope_mode.upper()}{star_tag} | ReviewExtreme={'ON' if rev_enabled else 'OFF'}) ==="
                    )
                    self.progress_cb(0, max(1, len(expanded_destinations)), "discovery")
                    self.fraction_cb(0.01, "discovery")

                for idx, dest in enumerate(expanded_destinations, start=1):
                    if await self._check_pause_stop():
                        break
                    logical_name = dest["name"]
                    search_query = dest.get("search_query", logical_name)
                    dest_cat = dest.get("category", "Default")
                    expected_cc = dest.get("country_code")
                    allowed_locs = dest.get("allowed_locations", [])
                    is_prop_search = bool(dest.get("is_property_search", False))

                    per_query_filters = dict(filters)
                    per_query_filters["property_name_search"] = is_prop_search
                    per_query_filters["geo_scope_mode"] = geo_scope_mode
                    per_query_filters["geo_enforce"] = False if is_prop_search else effective_geo_enforce
                    per_query_filters["geo_allowed_locations"] = [] if is_prop_search else allowed_locs
                    per_query_filters["geo_expected_country_code"] = expected_cc
                    per_query_filters["_logical_destination"] = logical_name
                    per_query_filters["_geo_stats"] = geo_stats

                    ctx, page = await self._acquire_page(session_handle, locale, accept_lang)
                    try:
                        items = await self.connector.discover_urls(
                            destination=search_query,
                            category=dest_cat,
                            filters=per_query_filters,
                            page=page,
                            log_fn=self.log_cb,
                            stop_check=lambda: self._stop_requested,
                        )
                        for item in items:
                            u = item["Property_URL"]
                            if u not in seen_urls:
                                seen_urls.add(u)
                                item["Expected_Country_Code"] = expected_cc
                                item["Allowed_Locations"] = allowed_locs
                                if is_prop_search:
                                    item["Property_Name_Search"] = True
                                discovered_all.append(item)
                    finally:
                        await self._release_page(ctx, page)

                    self._emit_stats(
                        existing_records,
                        excluded_total=geo_stats["excluded_stage1"] + geo_stats["excluded_name_mismatch"],
                        reviews_total=sum(len(v) for v in reviews_by_url.values()),
                    )
                    self.progress_cb(idx, len(expanded_destinations), "discovery")
                    self.fraction_cb(0.05 * idx / max(1, len(expanded_destinations)), "discovery")
                    if idx < len(expanded_destinations) and not self._stop_requested:
                        await jitter_sleep(jitter_min, jitter_max, stop_check=lambda: self._stop_requested)

                mismatch_suffix = (
                    f" | Skipped name-mismatch queries: {geo_stats['excluded_name_mismatch']}"
                    if geo_stats["excluded_name_mismatch"]
                    else ""
                )
                self.log_cb(
                    f"[STAGE 1 COMPLETE] In-scope unique URLs: {len(discovered_all)} | "
                    f"Excluded out-of-scope cards: {geo_stats['excluded_stage1']}{mismatch_suffix}"
                )

                # STAGE 2: SUPPLY-SIDE EXTRACTION + REVIEWEXTREME DEMAND-SIDE EXTRACTION
                stage2_banner = (
                    "=== STAGE 2: PROFILE EXTRACTION + ReviewExtreme (GUEST REVIEWS & REPLIES) ==="
                    if rev_enabled
                    else "=== STAGE 2: PROFILE EXTRACTION & TEXT MINING ==="
                )
                self.log_cb(stage2_banner)

                records_by_url = dict(existing_records)
                excluded_urls = set()
                self._emit_stats(
                    records_by_url,
                    excluded_total=geo_stats["excluded_stage1"] + geo_stats["excluded_name_mismatch"],
                    reviews_total=sum(len(v) for v in reviews_by_url.values()),
                )
                total_targets = len(discovered_all)
                self.progress_cb(0, max(1, total_targets), "extraction")
                self.fraction_cb(0.01 if not expanded_destinations else 0.05, "extraction")

                for idx, item in enumerate(discovered_all, start=1):
                    if await self._check_pause_stop():
                        break
                    url = item["Property_URL"]

                    already_extracted = (
                        url in records_by_url
                        and records_by_url[url].get("Extraction_Status") != "EXTRACTION_ERROR"
                    )

                    if already_extracted:
                        rec_prev = records_by_url[url]
                        if _is_star_excluded(rec_prev, item):
                            excluded_urls.add(url)
                            star_excluded_count += 1
                            self.log_cb(
                                f"[{idx}/{total_targets}] [STAR-EXCLUDED: {rec_prev.get('Star_Category') or 'Unrated'} not in {star_filter_display}] "
                                f"{rec_prev.get('Property_Name') or url} (skipping ReviewExtreme)"
                            )
                            self._emit_stats(
                                records_by_url,
                                excluded_total=geo_stats["excluded_stage1"] + geo_stats["excluded_stage2"] + star_excluded_count + geo_stats["excluded_name_mismatch"],
                                reviews_total=sum(len(v) for v in reviews_by_url.values()),
                            )
                            self.progress_cb(idx, total_targets, "extraction")
                            self.fraction_cb(min(0.985, (idx / max(1, total_targets)) * 0.98), "extraction")
                            continue
                        # Resume edge case: profile saved previously, but ReviewExtreme reviews not yet collected
                        if rev_enabled and url not in reviews_by_url:
                            rec = rec_prev
                            if rec.get("Review_Count") == 0:
                                reviews_by_url[url] = []
                                rev_checkpoint.append_property_reviews(url, [])
                            else:
                                ctx, page = await self._acquire_page(session_handle, locale, accept_lang)
                                try:
                                    live_rev_base = sum(len(v) for v in reviews_by_url.values())
                                    live_rev_cur = [0]
                                    expected_rev_n = rec.get("Review_Count") or 0
                                    def _on_rev_prog_res(added_n, _b=live_rev_base, _c=live_rev_cur, _i=idx, _tot=total_targets, _exp=expected_rev_n):
                                        _c[0] += added_n
                                        self._emit_stats(
                                            records_by_url,
                                            excluded_total=geo_stats["excluded_stage1"] + geo_stats["excluded_stage2"] + star_excluded_count + geo_stats["excluded_name_mismatch"],
                                            reviews_total=_b + _c[0],
                                        )
                                        if _exp and _exp > 0:
                                            rev_frac = min(0.995, _c[0] / float(_exp))
                                        else:
                                            rev_frac = 1.0 - (1.0 / (1.0 + _c[0] / 30.0))
                                        self.fraction_cb(min(0.985, ((_i - 1) + 0.05 + 0.945 * rev_frac) / max(1, _tot) * 0.98), "extraction")
                                    prop_revs = await self.connector.extract_reviews(
                                        url=url,
                                        destination_info=item,
                                        filters=filters,
                                        review_cfg=rev_cfg,
                                        page=page,
                                        property_name=rec.get("Property_Name"),
                                        already_on_property_page=False,
                                        log_fn=review_log,
                                        stop_check=lambda: self._stop_requested,
                                        pause_check=self._check_pause_stop,
                                        on_page_progress=_on_rev_prog_res,
                                    )
                                finally:
                                    await self._release_page(ctx, page)
                                reviews_by_url[url] = prop_revs
                                rev_checkpoint.append_property_reviews(url, prop_revs)
                            rec.update(aggregate_property_reviews(reviews_by_url[url]))
                            records_by_url[url] = rec
                            checkpoint.append(rec)
                            self._emit_stats(
                                records_by_url,
                                excluded_total=geo_stats["excluded_stage1"] + geo_stats["excluded_stage2"] + star_excluded_count + geo_stats["excluded_name_mismatch"],
                                reviews_total=sum(len(v) for v in reviews_by_url.values()),
                            )
                        self.progress_cb(idx, total_targets, "extraction")
                        self.fraction_cb(min(0.985, (idx / max(1, total_targets)) * 0.98), "extraction")
                        continue

                    ctx, page = await self._acquire_page(session_handle, locale, accept_lang)
                    try:
                        rec = await self.connector.extract_property(
                            url=url,
                            destination_info=item,
                            filters=filters,
                            selected_fields=selected_fields,
                            page=page,
                            extended_wait=False,
                        )
                        rec = self._finalize_record(rec, item, cls_cfg, enable_geo_audit, geo_scope_mode)
                        resolved_url = rec.get("Property_URL") or url
                        if resolved_url != url:
                            item["Property_URL"] = resolved_url
                            seen_urls.add(resolved_url)

                        if effective_geo_enforce and rec.get("Geo_Audit_Flag") in ("RADIUS_CHECK", "FOREIGN_REDIRECT"):
                            excluded_urls.add(resolved_url)
                            geo_stats["excluded_stage2"] += 1
                            self.log_cb(
                                f"[{idx}/{total_targets}] [GEO-EXCLUDED: {rec.get('Geo_Audit_Flag')}] "
                                f"{rec.get('Property_Name') or resolved_url} | Addr={rec.get('Location_Area')}"
                            )
                        elif _is_star_excluded(rec, item):
                            excluded_urls.add(resolved_url)
                            star_excluded_count += 1
                            self.log_cb(
                                f"[{idx}/{total_targets}] [STAR-EXCLUDED: Star={rec.get('Star_Category') or 'Unrated'} "
                                f"not in {star_filter_display}] {rec.get('Property_Name') or resolved_url}"
                            )
                        else:
                            # Run ReviewExtreme on the SAME already-loaded property page (zero redundant page loads!)
                            if rev_enabled and rec.get("Extraction_Status") != "EXTRACTION_ERROR":
                                if resolved_url in reviews_by_url:
                                    prop_revs = reviews_by_url[resolved_url]
                                elif rec.get("Review_Count") == 0:
                                    prop_revs = []
                                    reviews_by_url[resolved_url] = prop_revs
                                    rev_checkpoint.append_property_reviews(resolved_url, prop_revs)
                                else:
                                    live_rev_base = sum(len(v) for v in reviews_by_url.values())
                                    live_rev_cur = [0]
                                    expected_rev_n = rec.get("Review_Count") or 0
                                    self.fraction_cb(min(0.985, ((idx - 1) + 0.05) / max(1, total_targets) * 0.98), "extraction")
                                    def _on_rev_prog(added_n, _b=live_rev_base, _c=live_rev_cur, _i=idx, _tot=total_targets, _exp=expected_rev_n):
                                        _c[0] += added_n
                                        self._emit_stats(
                                            records_by_url,
                                            excluded_total=geo_stats["excluded_stage1"] + geo_stats["excluded_stage2"] + star_excluded_count + geo_stats["excluded_name_mismatch"],
                                            reviews_total=_b + _c[0],
                                        )
                                        if _exp and _exp > 0:
                                            rev_frac = min(0.995, _c[0] / float(_exp))
                                        else:
                                            rev_frac = 1.0 - (1.0 / (1.0 + _c[0] / 30.0))
                                        self.fraction_cb(min(0.985, ((_i - 1) + 0.05 + 0.945 * rev_frac) / max(1, _tot) * 0.98), "extraction")
                                    prop_revs = await self.connector.extract_reviews(
                                        url=resolved_url,
                                        destination_info=item,
                                        filters=filters,
                                        review_cfg=rev_cfg,
                                        page=page,
                                        property_name=rec.get("Property_Name"),
                                        already_on_property_page=True,
                                        log_fn=review_log,
                                        stop_check=lambda: self._stop_requested,
                                        pause_check=self._check_pause_stop,
                                        on_page_progress=_on_rev_prog,
                                    )
                                    reviews_by_url[resolved_url] = prop_revs
                                    rev_checkpoint.append_property_reviews(resolved_url, prop_revs)
                                rec.update(aggregate_property_reviews(prop_revs))

                            records_by_url[resolved_url] = rec
                            checkpoint.append(rec)
                            rev_suffix = f" | Revs={rec.get('Reviews_Extracted_N', 0)}" if rev_enabled else ""
                            err_hint = (
                                f" ({rec.get('Missing_Fields_Audit')})"
                                if rec.get("Extraction_Status") == "EXTRACTION_ERROR"
                                else ""
                            )
                            self.log_cb(
                                f"[{idx}/{total_targets}] {rec.get('Destination_Query')} | "
                                f"{rec.get('Property_Name') or 'MISSING'} | "
                                f"Dist={rec.get('Distance_Center_km')}km | ADR={rec.get('ADR_EUR')}€ | "
                                f"Status={rec.get('Extraction_Status')}{err_hint} | Geo={rec.get('Geo_Audit_Flag')}{rev_suffix}"
                            )
                    finally:
                        await self._release_page(ctx, page)

                    self._emit_stats(
                        records_by_url,
                        excluded_total=geo_stats["excluded_stage1"] + geo_stats["excluded_stage2"] + star_excluded_count + geo_stats["excluded_name_mismatch"],
                        reviews_total=sum(len(v) for v in reviews_by_url.values()),
                    )
                    self.progress_cb(idx, total_targets, "extraction")
                    self.fraction_cb(min(0.985, (idx / max(1, total_targets)) * 0.98), "extraction")
                    if idx < total_targets and not self._stop_requested:
                        await jitter_sleep(jitter_min, jitter_max, stop_check=lambda: self._stop_requested)

                # STAGE 3: AUTO-RETRY
                if comp_cfg.get("auto_retry", True) and not self._stop_requested:
                    error_items = [
                        item for item in discovered_all
                        if item["Property_URL"] not in excluded_urls
                        and records_by_url.get(item["Property_URL"], {}).get("Extraction_Status") == "EXTRACTION_ERROR"
                    ]
                    if error_items:
                        self.log_cb(f"=== STAGE 3: AUTO-RETRY ({len(error_items)} failed properties) ===")
                        self.progress_cb(0, len(error_items), "retry")
                        for r_idx, item in enumerate(error_items, start=1):
                            if await self._check_pause_stop():
                                break
                            url = item["Property_URL"]
                            ctx, page = await self._acquire_page(session_handle, locale, accept_lang)
                            try:
                                rec = await self.connector.extract_property(
                                    url=url,
                                    destination_info=item,
                                    filters=filters,
                                    selected_fields=selected_fields,
                                    page=page,
                                    extended_wait=True,
                                )
                                rec = self._finalize_record(rec, item, cls_cfg, enable_geo_audit, geo_scope_mode)
                                resolved_url = rec.get("Property_URL") or url
                                if resolved_url != url:
                                    records_by_url.pop(url, None)
                                    item["Property_URL"] = resolved_url
                                    seen_urls.add(resolved_url)
                                if effective_geo_enforce and rec.get("Geo_Audit_Flag") in ("RADIUS_CHECK", "FOREIGN_REDIRECT"):
                                    records_by_url.pop(resolved_url, None)
                                    reviews_by_url.pop(resolved_url, None)
                                    excluded_urls.add(resolved_url)
                                    geo_stats["excluded_stage2"] += 1
                                    self.log_cb(f"[RETRY {r_idx}/{len(error_items)}] [GEO-EXCLUDED: {rec.get('Geo_Audit_Flag')}] {rec.get('Property_Name') or resolved_url}")
                                elif _is_star_excluded(rec, item):
                                    records_by_url.pop(resolved_url, None)
                                    reviews_by_url.pop(resolved_url, None)
                                    excluded_urls.add(resolved_url)
                                    star_excluded_count += 1
                                    self.log_cb(
                                        f"[RETRY {r_idx}/{len(error_items)}] [STAR-EXCLUDED: Star={rec.get('Star_Category') or 'Unrated'} "
                                        f"not in {star_filter_display}] {rec.get('Property_Name') or resolved_url}"
                                    )
                                else:
                                    if rev_enabled and rec.get("Extraction_Status") != "EXTRACTION_ERROR":
                                        prop_revs = await self.connector.extract_reviews(
                                            url=resolved_url,
                                            destination_info=item,
                                            filters=filters,
                                            review_cfg=rev_cfg,
                                            page=page,
                                            property_name=rec.get("Property_Name"),
                                            already_on_property_page=True,
                                            log_fn=review_log,
                                            stop_check=lambda: self._stop_requested,
                                            pause_check=self._check_pause_stop,
                                        )
                                        reviews_by_url[resolved_url] = prop_revs
                                        rev_checkpoint.append_property_reviews(resolved_url, prop_revs)
                                        rec.update(aggregate_property_reviews(prop_revs))
                                    records_by_url[resolved_url] = rec
                                    checkpoint.append(rec)
                                    err_hint = (
                                        f" ({rec.get('Missing_Fields_Audit')})"
                                        if rec.get("Extraction_Status") == "EXTRACTION_ERROR"
                                        else ""
                                    )
                                    self.log_cb(f"[RETRY {r_idx}/{len(error_items)}] {rec.get('Property_Name') or 'STILL MISSING'} -> {rec.get('Extraction_Status')}{err_hint}")
                            finally:
                                await self._release_page(ctx, page)

                            self._emit_stats(
                                records_by_url,
                                excluded_total=geo_stats["excluded_stage1"] + geo_stats["excluded_stage2"] + star_excluded_count + geo_stats["excluded_name_mismatch"],
                                reviews_total=sum(len(v) for v in reviews_by_url.values()),
                            )
                            self.progress_cb(r_idx, len(error_items), "retry")
                            await jitter_sleep(jitter_min + 1.0, jitter_max + 2.0)

            finally:
                await self._close_session_browser(session_handle)

        final_records = []
        included_urls = set()
        for item in discovered_all:
            u = item["Property_URL"]
            if u in records_by_url and u not in excluded_urls and u not in included_urls:
                final_records.append(records_by_url[u])
                included_urls.add(u)
        for url, rec in records_by_url.items():
            if url not in included_urls and url not in excluded_urls:
                final_records.append(rec)
                included_urls.add(url)

        final_urls = {r["Property_URL"] for r in final_records}
        final_reviews_by_url = {u: revs for u, revs in reviews_by_url.items() if u in final_urls}

        checkpoint.save_all(final_records)
        if rev_enabled or final_reviews_by_url:
            rev_checkpoint.save_all(final_reviews_by_url)

        all_final_reviews = [rv for revs in final_reviews_by_url.values() for rv in revs]

        # STAGE 4: SCIENTIFIC PACKAGE EXPORT
        self.progress_cb(1, 1, "export")
        self.fraction_cb(0.99, "export")
        end_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        total_excluded = geo_stats["excluded_stage1"] + geo_stats["excluded_stage2"]
        if google_run:
            checkin_summary = "N/A (Platform does not use dates)"
        elif no_dates:
            checkin_summary = "NO_DATES (Full Inventory)"
        else:
            checkin_summary = f"{filters.get('checkin', 'N/A')} -> {filters.get('checkout', 'N/A')}"
        max_rev_pages_val = int(rev_cfg.get("max_pages", 0))
        max_rev_pages_label = ("AVAILABLE (no verified date cutoff/completeness)" if google_run else "ALL (up to 36 months)") if max_rev_pages_val <= 0 else str(max_rev_pages_val)

        run_meta = {
            "Software_Name": "ScienceExtreme",
            "Software_Version": self.SOFTWARE_VERSION,
            "Platform": self.connector.platform_name,
            "Start_UTC": start_utc,
            "End_UTC": end_utc,
            "Geo_Scope_Mode": geo_scope_mode,
            "Geo_Filter_Enforced": effective_geo_enforce,
            "Geo_Manual_Allowlist": ", ".join(manual_allow) if manual_allow else "AUTO",
            "Star_Category_Filter": star_filter_display if is_booking_run else "N/A",
            "Total_Stage1_Queries": len(expanded_destinations),
            "Total_Discovered_URLs": len(discovered_all),
            "Excluded_Stage1_Cards": geo_stats["excluded_stage1"],
            "Excluded_Stage2_Records": geo_stats["excluded_stage2"],
            "Excluded_Star_Category_Count": star_excluded_count,
            "Excluded_Name_Mismatch_Count": geo_stats["excluded_name_mismatch"],
            "Excluded_Out_Of_Scope_Count": total_excluded + star_excluded_count + geo_stats["excluded_name_mismatch"],
            "Total_Extracted_Records": len(final_records),
            "Status_OK_Count": sum(1 for r in final_records if r.get("Extraction_Status") == "OK"),
            "Status_Partial_Count": sum(1 for r in final_records if r.get("Extraction_Status") == "PARTIAL"),
            "Status_Error_Count": sum(1 for r in final_records if r.get("Extraction_Status") == "EXTRACTION_ERROR"),
            "Geo_Foreign_Redirects": sum(1 for r in final_records if r.get("Geo_Audit_Flag") == "FOREIGN_REDIRECT"),
            "Geo_Radius_Checks": sum(1 for r in final_records if r.get("Geo_Audit_Flag") == "RADIUS_CHECK"),
            "ReviewExtreme_Enabled": rev_enabled,
            "ReviewExtreme_Max_Pages_Per_Property": max_rev_pages_label if rev_enabled else "N/A",
            "ReviewExtreme_Text_Only": bool(rev_cfg.get("text_only", False)) if rev_enabled else "N/A",
            "ReviewExtreme_Total_Reviews": len(all_final_reviews),
            "ReviewExtreme_Reviews_With_Text": sum(1 for r in all_final_reviews if r.get("Has_Text") == 1),
            "ReviewExtreme_Hotel_Replies": sum(1 for r in all_final_reviews if r.get("Has_Hotel_Reply") == 1),
            "Currency": filters.get("currency", "EUR"),
            "Site_Language": site_lang,
            "Checkin_Checkout": checkin_summary,
            "Property_Types": ", ".join(filters.get("property_types", ["hotels"])),
            "Selected_Fields": ", ".join(selected_fields),
            "Jitter_Min_Sec": jitter_min,
            "Jitter_Max_Sec": jitter_max,
            "Anonymized": bool(comp_cfg.get("anonymize", False)),
            "Browser_Session_Mode": (
                ("Google dedicated persistent Chrome profile (authentication not verified)" if google_run else "Persistent Chrome Profile (chrome_profile)")
                if use_persistent_profile
                else "Clean-Room Isolated Context (No Cookies)"
            ),
        }

        self.log_cb("=== STAGE 4: EXPORTING SCIENTIFIC PACKAGE ===")
        exported = self.exporter.export_package(
            records=final_records,
            output_dir=session_dir,
            run_meta=run_meta,
            selected_fields=selected_fields,
            anonymize=bool(comp_cfg.get("anonymize", False)),
            anon_prefix=comp_cfg.get("anon_prefix", "OBJ_"),
            export_xlsx=bool(out_cfg.get("export_xlsx", True)),
            export_csv=bool(out_cfg.get("export_csv", True)),
            language=out_cfg.get("ui_language", "bg"),
            include_ground_truth=bool(comp_cfg.get("include_ground_truth", True)),
            reviews_by_url=final_reviews_by_url,
            review_extreme_enabled=rev_enabled,
            platform_slug=getattr(self.connector, "platform_id", ""),
        )
        exported["session_dir"] = session_dir
        self.progress_cb(1, 1, "done")
        self.fraction_cb(1.0, "done")
        self.log_cb(f"[DONE] Package saved to: {session_dir.resolve()}")
        return exported

    def _finalize_record(
        self,
        rec: Dict[str, Any],
        item: Dict[str, Any],
        cls_cfg: Dict[str, Any],
        enable_geo_audit: bool = True,
        geo_scope_mode: str = "strict",
    ) -> Dict[str, Any]:
        rec["Scrape_Timestamp_UTC"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

        for txt_col in ("Location_Area", "Facilities_List", "Checkin_Checkout_Info"):
            if rec.get(txt_col):
                rec[txt_col] = strip_pii(rec[txt_col])

        if item.get("Property_Name_Search"):
            rec["Geo_Audit_Flag"] = "NAME_SEARCH"
        elif item.get("Direct_URL") or item.get("Direct_Redirect"):
            rec["Geo_Audit_Flag"] = "DIRECT_URL"
        elif enable_geo_audit:
            rec["Geo_Audit_Flag"] = evaluate_geo_audit(
                url_country_code=rec.get("Country_Code_URL"),
                expected_country_code=item.get("Expected_Country_Code"),
                destination_query=rec.get("Destination_Query", ""),
                location_area=rec.get("Location_Area"),
                geo_scope_mode=geo_scope_mode,
                allowed_locations=item.get("Allowed_Locations"),
            )
        else:
            rec["Geo_Audit_Flag"] = "DISABLED"

        body_text = rec.get("_raw_body_text", "")
        cls_out = self.classifiers.apply(
            body_text=body_text,
            enable_virtual_reception=bool(cls_cfg.get("virtual_reception", True)),
            enable_urban_vacation=bool(cls_cfg.get("urban_vacation_sr", False)),
        )
        rec.update(cls_out)

        missing_map = rec.get("_missing_audit") or {}
        rec["Missing_Fields_Audit"] = (
            "; ".join(f"{k}:{v}" for k, v in missing_map.items()) if missing_map else "NONE"
        )
        return rec


    async def _run_eurostat_aviation_session(self, config: Dict[str, Any]) -> Dict[str, Optional[Path]]:
        """Direct REST API session for Eurostat Aviation (no browser/Playwright required)."""
        from connectors.eurostat_aviation.connector import build_aviation_dataframes

        start_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        out_cfg = config.get("output", {})
        filters = dict(config.get("filters", {}))
        eu_cfg = dict(config.get("eurostat", {}))

        start_year = int(eu_cfg.get("start_year", 2015))
        end_year = int(eu_cfg.get("end_year", 2026))
        if end_year < start_year:
            start_year, end_year = end_year, start_year

        datasets: List[str] = []
        if eu_cfg.get("include_avia_tf_apal", True):
            datasets.append("avia_tf_apal")
        if eu_cfg.get("include_avia_paoa", True):
            datasets.append("avia_paoa")
        if not datasets:
            datasets = ["avia_tf_apal"]

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        session_dir = Path(out_cfg.get("base_dir", "outputs")) / f"ScienceExtreme_eurostat_aviation_{stamp}"
        session_dir.mkdir(parents=True, exist_ok=True)

        self.log_cb("=== EUROSTAT AVIATION API SESSION (NO BROWSER REQUIRED) ===")
        self.progress_cb(0, 1, "discovery")
        self.fraction_cb(0.05, "discovery")

        raw_dests = config.get("destinations", [])
        resolved_airports: Dict[str, Dict[str, str]] = {}
        unresolved: List[str] = []
        for d in raw_dests:
            ap = self.connector.resolve_airport(d.get("name", ""), d.get("country_code"))
            if ap:
                resolved_airports[ap["rep_airp"]] = ap
            else:
                unresolved.append(d.get("name", ""))

        if unresolved:
            self.log_cb(f"[Eurostat] Unrecognized entries skipped: {', '.join(unresolved)}")

        if not resolved_airports:
            raise ValueError(
                "Не са разпознати валидни летища за Евростат. Въведете напр. BG_LBBG (Бургас) и BG_LBWN (Варна)."
            )

        airp_list = list(resolved_airports.values())
        self.log_cb(
            f"[Eurostat] Resolved {len(airp_list)} airport(s): "
            + ", ".join(f"{a['rep_airp']} ({a['name_en']})" for a in airp_list)
        )
        self.log_cb(f"[Eurostat] Period: {start_year}-01 -> {end_year}-12 | Datasets: {', '.join(datasets)}")

        total_jobs = len(airp_list) * len(datasets)
        done_jobs = 0
        all_raw_rows: List[Dict[str, Any]] = []
        api_urls_used: List[str] = []
        api_errors: List[str] = []
        updated_stamps: Dict[str, str] = {}
        ok_airports = 0
        err_count = 0

        self.progress_cb(0, total_jobs, "extraction")

        for ap in airp_list:
            if await self._check_pause_stop():
                break
            code = ap["rep_airp"]
            ap_rows_count = 0

            for ds in datasets:
                if await self._check_pause_stop():
                    break
                self.log_cb(f"[Eurostat] Fetching {ds} for {code} ({ap['name_en']})...")
                rows, meta, url_used = await self.connector.fetch_airport_dataset(
                    dataset_code=ds,
                    rep_airp=code,
                    start_year=start_year,
                    end_year=end_year,
                    log_fn=self.log_cb,
                )
                api_urls_used.append(url_used)
                if meta.get("updated"):
                    updated_stamps[ds] = str(meta["updated"])
                if meta.get("error"):
                    if ds == "avia_tf_apal":
                        err_count += 1
                    api_errors.append(f"{ds}/{code}: {meta['error']}")
                    self.log_cb(f"   -> {ds}/{code}: warning ({meta['error']})")
                else:
                    all_raw_rows.extend(rows)
                    ap_rows_count += len(rows)
                    self.log_cb(f"   -> {ds}/{code}: {len(rows)} observations decoded.")

                done_jobs += 1
                self.progress_cb(done_jobs, total_jobs, "extraction")
                self.fraction_cb(min(0.92, 0.08 + 0.84 * (done_jobs / max(1, total_jobs))), "extraction")

            if ap_rows_count > 0:
                ok_airports += 1
            self.stats_cb({
                "ok": ok_airports,
                "partial": 0,
                "error": err_count,
                "geo_flag": 0,
                "excluded": len(unresolved),
                "reviews": len(all_raw_rows),
            })

        self.log_cb("=== BUILDING MONTHLY PANEL & ANNUAL SEASONALITY (SCI_summer / SCI_winter) ===")
        df_monthly, df_annual, df_long = build_aviation_dataframes(
            raw_rows=all_raw_rows,
            airport_labels=resolved_airports,
            start_year=start_year,
            end_year=end_year,
        )

        if not df_annual.empty:
            for _, row in df_annual.tail(6).iterrows():
                sci_s = f"{row['SCI_Summer_Pct']:.2f}%" if pd.notna(row["SCI_Summer_Pct"]) else "N/A"
                sci_w = f"{row['SCI_Winter_Pct']:.2f}%" if pd.notna(row["SCI_Winter_Pct"]) else "N/A"
                pas_s = f"{int(row['Annual_Passengers']):,}" if pd.notna(row["Annual_Passengers"]) else "N/A"
                self.log_cb(
                    f"   [{row['Airport_Code']} {int(row['Year'])}] Pax={pas_s} "
                    f"| Months={int(row['Months_Reported'])}/12 | SCI_summer={sci_s} | SCI_winter={sci_w}"
                )

        end_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        run_meta = {
            "Software_Name": "ScienceExtreme",
            "Software_Version": self.SOFTWARE_VERSION,
            "Platform": self.connector.platform_name,
            "Data_Source": "Eurostat Dissemination Statistics REST API v1.0 (JSON-stat 2.0)",
            "Start_UTC": start_utc,
            "End_UTC": end_utc,
            "Datasets_Fetched": ", ".join(datasets),
            "Dataset_DOIs": "10.2908/avia_tf_apal; 10.2908/avia_paoa",
            "Period_Range": f"{start_year}-01 -> {end_year}-12",
            "Airports_Resolved": ", ".join(f"{a['rep_airp']} ({a['name_en']})" for a in airp_list),
            "Airports_Success_Count": ok_airports,
            "Monthly_Panel_Rows": len(df_monthly),
            "Annual_SCI_Rows": len(df_annual),
            "Long_Raw_Rows": len(df_long),
            "Eurostat_Last_Updated": "; ".join(f"{k}:{v}" for k, v in updated_stamps.items()) or "N/A",
            "API_Errors": " | ".join(api_errors) if api_errors else "None",
            "API_Endpoints_Called": " | ".join(api_urls_used),
            "Browser_Session_Mode": "Direct HTTPS REST API (No Browser)",
        }

        self.progress_cb(1, 1, "export")
        self.fraction_cb(0.96, "export")
        self.log_cb("=== STAGE 4: EXPORTING EUROSTAT AVIATION SCIENTIFIC PACKAGE ===")

        exported = self.exporter.export_aviation_package(
            df_monthly=df_monthly,
            df_annual=df_annual,
            df_long=df_long,
            output_dir=session_dir,
            run_meta=run_meta,
            export_xlsx=bool(out_cfg.get("export_xlsx", True)),
            export_csv=bool(out_cfg.get("export_csv", True)),
            language=out_cfg.get("ui_language", "bg"),
            platform_slug="eurostat_aviation",
        )
        exported["session_dir"] = session_dir
        self.progress_cb(1, 1, "done")
        self.fraction_cb(1.0, "done")
        self.log_cb(
            f"[DONE] Eurostat package saved: {len(df_monthly)} monthly rows, "
            f"{len(df_annual)} annual SCI rows -> {session_dir.resolve()}"
        )
        return exported


    async def _run_ntr_bulgaria_session(self, config: Dict[str, Any]) -> Dict[str, Optional[Path]]:
        """Direct HTTPS JSON REST API + Concurrent Detail Card Enrichment + Checkpoint for Bulgaria's NTR."""
        import json as _json
        import random
        from connectors.ntr_bulgaria.connector import (
            NTR_KEYWORD_MATCH_MODES,
            build_ntr_dataframes,
            matches_ntr_keyword,
            parse_ntr_api_row,
            parse_ntr_keywords,
        )

        start_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        out_cfg = config.get("output", {})
        ntr_cfg = dict(config.get("ntr", {}))

        prop_type_val = (ntr_cfg.get("property_type_val") or "").strip()
        prop_type_lbl = (ntr_cfg.get("property_type_label") or "Всички").strip()
        star_cat = (ntr_cfg.get("star_category") or "").strip()
        settlement_filter = (ntr_cfg.get("settlement") or "").strip()
        keyword_filter = (ntr_cfg.get("keyword") or "").strip()
        keyword_match_mode = (ntr_cfg.get("keyword_match_mode") or "name_word").strip().lower()
        if keyword_match_mode not in NTR_KEYWORD_MATCH_MODES:
            keyword_match_mode = "name_word"
        beds_from = ntr_cfg.get("beds_from")
        beds_to = ntr_cfg.get("beds_to")
        fetch_details = bool(ntr_cfg.get("fetch_details", True))
        anonymize_persons = bool(ntr_cfg.get("anonymize_persons", True))
        include_contacts = bool(ntr_cfg.get("include_contacts", False))

        if out_cfg.get("resume_dir"):
            session_dir = Path(out_cfg["resume_dir"])
        else:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            session_dir = Path(out_cfg.get("base_dir", "outputs")) / f"ScienceExtreme_ntr_bulgaria_{stamp}"
        session_dir.mkdir(parents=True, exist_ok=True)

        # Crash-safe JSONL checkpoint for NTR detail-card Pause/Resume
        ntr_chk_path = session_dir / "_ntr_checkpoint.jsonl"
        restored_by_key: Dict[str, Dict[str, Any]] = {}
        if ntr_chk_path.exists():
            try:
                for line in ntr_chk_path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = _json.loads(line)
                        k = obj.get("UNID") or f"{obj.get('Certificate_Number')}|{obj.get('Property_Name')}|{obj.get('Municipality')}"
                        if k:
                            restored_by_key[k] = obj
                    except Exception:
                        continue
                if restored_by_key:
                    self.log_cb(f"[NTR CHECKPOINT] Restored {len(restored_by_key)} previously saved NTR records.")
            except Exception:
                pass

        self.log_cb("=== NTR BULGARIA (НАЦИОНАЛЕН ТУРИСТИЧЕСКИ РЕГИСТЪР) API SESSION (NO BROWSER) ===")
        self.progress_cb(0, 1, "discovery")
        self.fraction_cb(0.03, "discovery")

        raw_dests = [d.get("name", "") for d in config.get("destinations", []) if d.get("name")]
        scope_queries = self.connector.resolve_scope_queries(raw_dests)
        if not scope_queries:
            scope_queries = [{"label": "Цяла България", "municipality": None, "city": None}]

        keyword_list = parse_ntr_keywords(keyword_filter)
        keyword_targets = keyword_list if keyword_list else [""]
        search_jobs: List[Tuple[Dict[str, Optional[str]], str]] = [
            (q_item, kw) for q_item in scope_queries for kw in keyword_targets
        ]
        keyword_display = "; ".join(keyword_list) if keyword_list else "NONE"

        latin_only_kws = [
            kw for kw in keyword_list
            if re.search(r"[A-Za-z]", kw) and not re.search(r"[А-Яа-яЁё]", kw)
        ]

        self.log_cb(
            f"[NTR] Queries ({len(search_jobs)}): "
            + ", ".join(q["label"] or "ALL" for q in scope_queries[:15])
            + (" ..." if len(scope_queries) > 15 else "")
            + (f" x {len(keyword_list)} name(s)" if keyword_list else "")
        )
        self.log_cb(
            f"[NTR] Filters -> Type: {prop_type_lbl} | Stars: {star_cat or 'ALL'} | "
            f"Settlement: {settlement_filter or 'ALL'} | Keyword: {keyword_display} (mode={keyword_match_mode}) | "
            f"Beds: {beds_from if beds_from is not None else '*'}..{beds_to if beds_to is not None else '*'} | "
            f"Detail Cards: {'ON (5x parallel)' if fetch_details else 'OFF'} | "
            f"GDPR Mask Persons: {'ON' if anonymize_persons else 'OFF'}"
        )
        if latin_only_kws:
            self.log_cb(
                f"[NTR] Tip: {', '.join(latin_only_kws)} contain(s) no Cyrillic letters — "
                f"official NTR property names are primarily registered in Bulgarian Cyrillic."
            )

        all_records: List[Dict[str, Any]] = []
        seen_keys = set()
        api_errors: List[str] = []
        total_filtered_out = 0
        detail_url_tpl = self.connector.catalog.get(
            "detail_url_template",
            "https://ntr.tourism.government.bg/CategoryzationAll.nsf/detail.xsp?id={unid}&idb={idb}",
        )

        # STAGE 1: Fast JSON API collection retrieval (one query per scope x hotel name, deduplicated by UNID)
        for q_idx, (q_item, kw_item) in enumerate(search_jobs, start=1):
            if await self._check_pause_stop():
                break
            mun = q_item.get("municipality")
            city = settlement_filter or q_item.get("city")
            job_label = f"{q_item['label']} | {kw_item}" if kw_item else str(q_item["label"])
            search_expr = self.connector.build_search_expression(
                municipality=mun,
                city=city,
                property_type_val=prop_type_val,
                star_category=star_cat,
                beds_from=beds_from,
                beds_to=beds_to,
                keyword=kw_item,
            )
            self.log_cb(f"[NTR | {q_idx}/{len(search_jobs)}] Querying {job_label} (search={search_expr or 'ALL'})...")

            page_size = 100
            page_idx = 0
            q_added = 0
            q_filtered_out = 0
            job_seen_keys = set()
            total_expected: Optional[int] = None

            while True:
                if await self._check_pause_stop():
                    break
                try:
                    items, total_cnt, _ = await self.connector.fetch_collection_page(
                        page_index=page_idx,
                        page_size=page_size,
                        search_expr=search_expr,
                    )
                except Exception as exc:
                    api_errors.append(f"{job_label} p{page_idx}: {exc}")
                    self.log_cb(f"   [ERROR] {job_label} page {page_idx}: {exc}")
                    break

                if total_cnt is not None and total_expected is None:
                    total_expected = total_cnt

                if not items:
                    break

                page_seen_new = 0
                for raw_it in items:
                    rec = parse_ntr_api_row(
                        raw_it,
                        municipality_to_province=self.connector.mun_to_prov,
                        detail_url_tpl=detail_url_tpl,
                    )
                    key = rec.get("UNID") or f"{rec.get('Certificate_Number')}|{rec.get('Property_Name')}|{rec.get('Municipality')}"
                    if key in job_seen_keys:
                        continue
                    job_seen_keys.add(key)
                    page_seen_new += 1

                    # Filter by Property_Name match mode BEFORE Stage 2 detail-card enrichment
                    if kw_item and keyword_match_mode != "full_record":
                        if not matches_ntr_keyword(rec.get("Property_Name"), kw_item, mode=keyword_match_mode):
                            q_filtered_out += 1
                            total_filtered_out += 1
                            continue

                    if key not in seen_keys:
                        seen_keys.add(key)
                        # Reuse already-enriched checkpoint record if resuming
                        if key in restored_by_key and restored_by_key[key].get("_detail_enriched"):
                            rec = dict(restored_by_key[key])
                        all_records.append(rec)
                        q_added += 1

                self.stats_cb({
                    "ok": len(all_records),
                    "partial": 0,
                    "error": len(api_errors),
                    "geo_flag": 0,
                    "excluded": total_filtered_out,
                    "reviews": sum(1 for r in all_records if r.get("_detail_enriched")),
                })

                if page_seen_new == 0 or len(items) < page_size:
                    break
                if total_expected is not None and (page_idx + 1) * page_size >= total_expected:
                    break
                page_idx += 1
                await asyncio.sleep(0.15)

            self.log_cb(
                f"   -> {job_label}: +{q_added} records"
                + (f" (filtered out {q_filtered_out} by {keyword_match_mode})" if q_filtered_out else "")
                + (f" (NTR total reported: {total_expected})" if total_expected is not None else "")
                + f" | Running total: {len(all_records)}"
            )
            self.progress_cb(q_idx, len(search_jobs), "discovery")
            base_frac = 0.20 if fetch_details else 0.90
            self.fraction_cb(0.05 + base_frac * (q_idx / max(1, len(search_jobs))), "discovery")

        # STAGE 2: Fast 5x Concurrent Detail Card Enrichment + Live Checkpoint
        details_ok = sum(1 for r in all_records if r.get("_detail_enriched"))
        if fetch_details and all_records and not self._stop_requested:
            pending_indices = [i for i, r in enumerate(all_records) if not r.get("_detail_enriched")]
            total_n = len(all_records)
            self.log_cb(
                f"=== STAGE 2: ENRICHING {len(pending_indices)}/{total_n} NTR DETAIL CARDS "
                f"(5 parallel workers + crash-safe checkpoint) ==="
            )
            self.progress_cb(details_ok, total_n, "extraction")

            sem = asyncio.Semaphore(5)
            completed_cnt = details_ok

            def _append_chk(rec_obj: Dict[str, Any]) -> None:
                try:
                    with ntr_chk_path.open("a", encoding="utf-8") as cf:
                        cf.write(_json.dumps(rec_obj, ensure_ascii=False) + "\n")
                except OSError:
                    pass

            async def _enrich_one(rec_idx: int) -> None:
                nonlocal details_ok, completed_cnt
                if await self._check_pause_stop():
                    return
                async with sem:
                    if await self._check_pause_stop():
                        return
                    rec = all_records[rec_idx]
                    unid = rec.get("UNID")
                    fdb = rec.get("FormDB")
                    if unid and fdb:
                        det = await self.connector.fetch_detail_card(unid, fdb, include_contacts=include_contacts)
                        if det:
                            details_ok += 1
                            for k, v in det.items():
                                if k == "Detail_Rooms":
                                    if rec.get("Rooms_Count") is None and v is not None:
                                        if not (v == 0 and rec.get("Property_Type") and "апартаменти за гости" in str(rec["Property_Type"]).lower()):
                                            rec["Rooms_Count"] = v
                                elif k == "Detail_Beds":
                                    if rec.get("Beds_Count") is None and v is not None:
                                        rec["Beds_Count"] = v
                                elif k == "Province":
                                    if v:
                                        rec["Province"] = v
                                elif v is not None:
                                    rec[k] = v
                            rec["_detail_enriched"] = True
                            _append_chk(rec)
                    completed_cnt += 1
                    if completed_cnt == 1 or completed_cnt % 15 == 0 or completed_cnt == total_n:
                        self.log_cb(
                            f"   [{completed_cnt}/{total_n}] {rec.get('Property_Name') or rec.get('Certificate_Number')} | "
                            f"UIK={rec.get('UIK') or '-'} | Owner={rec.get('Owner_Entity_Type') or '-'} | "
                            f"Direct={rec.get('Owner_Equals_Operator')}"
                        )
                    self.progress_cb(completed_cnt, total_n, "extraction")
                    self.fraction_cb(0.25 + 0.70 * (completed_cnt / max(1, total_n)), "extraction")
                    self.stats_cb({
                        "ok": details_ok,
                        "partial": max(0, total_n - details_ok),
                        "error": len(api_errors),
                        "geo_flag": 0,
                        "excluded": 0,
                        "reviews": details_ok,
                    })
                    if not self._stop_requested:
                        await asyncio.sleep(random.uniform(0.08, 0.18))

            # Run in bounded chunks of 50 so Stop & Pause remain immediately responsive
            chunk_size = 50
            for start_i in range(0, len(pending_indices), chunk_size):
                if await self._check_pause_stop():
                    break
                batch_idxs = pending_indices[start_i:start_i + chunk_size]
                await asyncio.gather(*(_enrich_one(i) for i in batch_idxs))

        # Rewrite clean deduplicated checkpoint snapshot
        try:
            with ntr_chk_path.open("w", encoding="utf-8") as cf:
                for rec_obj in all_records:
                    cf.write(_json.dumps(rec_obj, ensure_ascii=False) + "\n")
        except OSError:
            pass

        # STAGE 4: Build DataFrames & Export 5-sheet Scientific Package
        self.progress_cb(1, 1, "export")
        self.fraction_cb(0.97, "export")
        self.log_cb("=== STAGE 4: EXPORTING NTR BULGARIA SCIENTIFIC PACKAGE ===")

        clean_records = [{k: v for k, v in r.items() if not k.startswith("_")} for r in all_records]
        df_main, df_mun, df_ts = build_ntr_dataframes(
            clean_records,
            include_contacts=include_contacts,
            anonymize_persons=anonymize_persons,
        )
        total_rooms = int(df_main["Rooms_Count"].dropna().sum()) if (not df_main.empty and df_main["Rooms_Count"].notna().any()) else 0
        total_beds = int(df_main["Beds_Count"].dropna().sum()) if (not df_main.empty and df_main["Beds_Count"].notna().any()) else 0
        muns_cnt = int(df_main["Municipality"].dropna().nunique()) if not df_main.empty else 0

        end_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        run_meta = {
            "Software_Name": "ScienceExtreme",
            "Software_Version": self.SOFTWARE_VERSION,
            "Platform": self.connector.platform_name,
            "Data_Source": "Bulgarian National Tourism Register (ntr.tourism.government.bg — vRegistarMNValid1)",
            "Start_UTC": start_utc,
            "End_UTC": end_utc,
            "Scope_Queries": ", ".join(q["label"] or "ALL" for q in scope_queries),
            "Filters_Applied": f"Type={prop_type_lbl}; Stars={star_cat or 'ALL'}; Settlement={settlement_filter or 'ALL'}; Keyword={keyword_display}; MatchMode={keyword_match_mode if keyword_list else 'N/A'}; Beds={beds_from or ''}..{beds_to or ''}",
            "Details_Enriched": fetch_details,
            "Details_Enriched_Count": details_ok,
            "Anonymize_Natural_Persons": anonymize_persons,
            "Contacts_Included": include_contacts,
            "Total_Records": len(df_main),
            "Total_Rooms": total_rooms,
            "Total_Beds": total_beds,
            "Municipalities_Count": muns_cnt,
            "API_Errors": " | ".join(api_errors) if api_errors else "None",
            "Browser_Session_Mode": "Direct HTTPS REST API + 5x Concurrent Detail Cards (No Browser)",
            "Legal_Basis": "Public Statutory Register under the Bulgarian Tourism Act (Art. 166) / GDPR Art. 5(1)(c)",
        }

        exported = self.exporter.export_ntr_package(
            df_main=df_main,
            df_mun=df_mun,
            df_type_star=df_ts,
            output_dir=session_dir,
            run_meta=run_meta,
            export_xlsx=bool(out_cfg.get("export_xlsx", True)),
            export_csv=bool(out_cfg.get("export_csv", True)),
            language=out_cfg.get("ui_language", "bg"),
            platform_slug="ntr_bulgaria",
        )
        exported["session_dir"] = session_dir
        self.progress_cb(1, 1, "done")
        self.fraction_cb(1.0, "done")
        self.log_cb(
            f"[DONE] NTR package saved: {len(df_main)} properties, {total_rooms:,} rooms, "
            f"{total_beds:,} beds -> {session_dir.resolve()}"
        )
        return exported


    async def _run_eurostat_tourism_session(self, config: Dict[str, Any]) -> Dict[str, Optional[Path]]:
        """Direct REST API session for Eurostat Tourism (3 blocks, zero browser required)."""
        from connectors.eurostat_tourism.connector import build_tourism_dataframes

        start_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        out_cfg = config.get("output", {})
        et_cfg = dict(config.get("eurostat_tourism", {}))

        start_year = int(et_cfg.get("start_year", 2018))
        end_year = int(et_cfg.get("end_year", 2026))
        if end_year < start_year:
            start_year, end_year = end_year, start_year

        inc_monthly = bool(et_cfg.get("include_monthly", True))
        inc_regional = bool(et_cfg.get("include_regional", True))
        inc_platforms = bool(et_cfg.get("include_platforms", True))
        if not (inc_monthly or inc_regional or inc_platforms):
            inc_monthly = True

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        session_dir = Path(out_cfg.get("base_dir", "outputs")) / f"ScienceExtreme_eurostat_tourism_{stamp}"
        session_dir.mkdir(parents=True, exist_ok=True)

        self.log_cb("=== EUROSTAT TOURISM API SESSION (NO BROWSER REQUIRED) ===")
        self.progress_cb(0, 1, "discovery")
        self.fraction_cb(0.05, "discovery")

        raw_dests = [d.get("name", "") for d in config.get("destinations", []) if d.get("name")]
        resolved = self.connector.resolve_geo_scope(raw_dests)
        if not resolved:
            raise ValueError(
                "Не са разпознати валидни територии за Евростат Туризъм. "
                "Въведете напр. BG, BG341 (Бургас), BG331 (Варна), EU27_2020 или ALL_BG_NUTS3."
            )

        countries = [c for c, m in resolved.items() if m["level"] == "Country"]
        nuts2 = [c for c, m in resolved.items() if m["level"] == "NUTS2"]
        nuts3 = [c for c, m in resolved.items() if m["level"] == "NUTS3"]
        cities = [c for c, m in resolved.items() if m["level"] == "City"]

        # Smart auto-enrichment so researcher gets seamless multi-tier output:
        # - If NUTS 3 oblasts are requested and Block 1 (monthly) is ON without a country, include BG
        if inc_monthly and not countries and any(c.startswith("BG") for c in (nuts2 + nuts3 + cities)):
            countries.append("BG")
            resolved["BG"] = dict(self.connector.geo_meta["BG"])

        # - If BG NUTS 3 oblasts are selected and Block 2/3 is ON, derive parent NUTS 2 & matched Eurostat cities
        if (inc_regional or inc_platforms) and nuts3:
            for n3 in nuts3:
                meta3 = self.connector.geo_meta.get(n3, {})
                p_n2 = meta3.get("nuts2")
                if p_n2 and p_n2 not in nuts2:
                    nuts2.append(p_n2)
                    if p_n2 in self.connector.geo_meta:
                        resolved[p_n2] = dict(self.connector.geo_meta[p_n2])
                c_code = meta3.get("city_code")
                if inc_platforms and c_code and c_code not in cities:
                    cities.append(c_code)
                    if c_code in self.connector.geo_meta:
                        resolved[c_code] = dict(self.connector.geo_meta[c_code])

        # Build batched API jobs (up to 15 geo codes per HTTP request -> entire country in seconds!)
        def _chunks(lst: List[str], size: int = 15) -> List[List[str]]:
            return [lst[i:i + size] for i in range(0, len(lst), size)]

        jobs: List[Tuple[str, List[str]]] = []
        if inc_monthly and countries:
            for ch in _chunks(countries, 10):
                jobs.append(("tour_occ_nim", ch))
                jobs.append(("tour_occ_arm", ch))
                jobs.append(("tour_occ_mnor", ch))
        if inc_regional:
            if nuts3:
                for ch in _chunks(nuts3, 15):
                    jobs.append(("tour_occ_nin3", ch))
            if nuts2:
                for ch in _chunks(nuts2, 15):
                    jobs.append(("tour_occ_nin2", ch))
                    jobs.append(("tour_cap_nuts2", ch))
        if inc_platforms:
            if nuts3:
                for ch in _chunks(nuts3, 15):
                    jobs.append(("tour_ce_oan3", ch))
            if cities:
                for ch in _chunks(cities, 15):
                    jobs.append(("tour_ce_oarc", ch))
            if countries:
                for ch in _chunks(countries, 10):
                    jobs.append(("tour_ce_omr", ch))
            if nuts2:
                for ch in _chunks(nuts2, 15):
                    jobs.append(("tour_ce_omn12", ch))

        self.log_cb(
            f"[Eurostat Tourism] Resolved {len(resolved)} territories "
            f"(Countries={len(countries)}, NUTS2={len(nuts2)}, NUTS3={len(nuts3)}, Cities={len(cities)}) | "
            f"Period: {start_year}-{end_year} | Batched API calls: {len(jobs)}"
        )

        all_raw_rows: List[Dict[str, Any]] = []
        datasets_used: List[str] = []
        updated_stamps: Dict[str, str] = {}
        api_errors: List[str] = []
        api_urls: List[str] = []
        ok_calls = 0

        self.progress_cb(0, max(1, len(jobs)), "extraction")

        for j_idx, (ds_code, g_batch) in enumerate(jobs, start=1):
            if await self._check_pause_stop():
                break
            self.log_cb(f"[Eurostat Tourism | {j_idx}/{len(jobs)}] Fetching {ds_code} ({', '.join(g_batch[:6])}{'...' if len(g_batch)>6 else ''})...")
            rows, meta, url_used = await self.connector.fetch_dataset_batch(
                dataset_code=ds_code,
                geo_codes=g_batch,
                start_year=start_year,
                end_year=end_year,
                log_fn=self.log_cb,
            )
            api_urls.append(url_used)
            if ds_code not in datasets_used:
                datasets_used.append(ds_code)
            if meta.get("updated"):
                updated_stamps[ds_code] = str(meta["updated"])
            if meta.get("error"):
                api_errors.append(f"{ds_code}: {meta['error']}")
                self.log_cb(f"   -> {ds_code}: warning ({meta['error']})")
            else:
                all_raw_rows.extend(rows)
                ok_calls += 1
                self.log_cb(f"   -> {ds_code}: {len(rows)} observations decoded.")

            self.progress_cb(j_idx, len(jobs), "extraction")
            self.fraction_cb(min(0.92, 0.08 + 0.84 * (j_idx / max(1, len(jobs)))), "extraction")
            self.stats_cb({
                "ok": ok_calls,
                "partial": 0,
                "error": len(api_errors),
                "geo_flag": 0,
                "excluded": 0,
                "reviews": len(all_raw_rows),
            })

        self.log_cb("=== BUILDING MONTHLY, REGIONAL TRIANGULATION & SEASONALITY SCI PANELS ===")
        df_monthly, df_regional, df_sci, df_long = build_tourism_dataframes(
            raw_rows=all_raw_rows,
            geo_labels=resolved,
            start_year=start_year,
            end_year=end_year,
        )

        if not df_regional.empty:
            n3_latest = df_regional[df_regional["Geo_Level"] == "NUTS3"].dropna(subset=["Official_Nights_Total"])
            if not n3_latest.empty:
                max_y = int(n3_latest["Year"].max())
                top_n3 = n3_latest[n3_latest["Year"] == max_y].sort_values("Official_Nights_Total", ascending=False).head(4)
                for _, r in top_n3.iterrows():
                    p_str = f"{int(r['Platform_Nights_Total']):,}" if pd.notna(r["Platform_Nights_Total"]) else "N/A"
                    rat_s = f"{r['Platform_To_Official_Ratio_Pct']:.1f}%" if pd.notna(r["Platform_To_Official_Ratio_Pct"]) else "N/A"
                    self.log_cb(
                        f"   [{r['Geo_Code']} {r['Geo_Name']} {max_y}] Official={int(r['Official_Nights_Total']):,} | "
                        f"Platforms={p_str} | Platform/Official={rat_s}"
                    )

        end_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        run_meta = {
            "Software_Name": "ScienceExtreme",
            "Software_Version": self.SOFTWARE_VERSION,
            "Platform": self.connector.platform_name,
            "Data_Source": "Eurostat Dissemination Statistics REST API v1.0 (JSON-stat 2.0)",
            "Start_UTC": start_utc,
            "End_UTC": end_utc,
            "Datasets_Fetched": ", ".join(datasets_used),
            "Period_Range": f"{start_year} -> {end_year}",
            "Geos_Resolved": ", ".join(f"{k} ({v.get('name_bg') or k})" for k, v in list(resolved.items())[:20]) + (" ..." if len(resolved) > 20 else ""),
            "Monthly_Rows": len(df_monthly),
            "Regional_Rows": len(df_regional),
            "Annual_SCI_Rows": len(df_sci),
            "Long_Raw_Rows": len(df_long),
            "Eurostat_Last_Updated": "; ".join(f"{k}:{v}" for k, v in updated_stamps.items()) or "N/A",
            "API_Errors": " | ".join(api_errors) if api_errors else "None",
            "Browser_Session_Mode": "Direct HTTPS REST API (No Browser)",
        }

        self.progress_cb(1, 1, "export")
        self.fraction_cb(0.96, "export")
        self.log_cb("=== STAGE 4: EXPORTING EUROSTAT TOURISM SCIENTIFIC PACKAGE ===")

        exported = self.exporter.export_tourism_package(
            df_monthly=df_monthly,
            df_regional=df_regional,
            df_sci=df_sci,
            df_long=df_long,
            output_dir=session_dir,
            run_meta=run_meta,
            export_xlsx=bool(out_cfg.get("export_xlsx", True)),
            export_csv=bool(out_cfg.get("export_csv", True)),
            language=out_cfg.get("ui_language", "bg"),
            platform_slug="eurostat_tourism",
        )
        exported["session_dir"] = session_dir
        self.progress_cb(1, 1, "done")
        self.fraction_cb(1.0, "done")
        self.log_cb(
            f"[DONE] Eurostat Tourism package saved: {len(df_monthly)} monthly, "
            f"{len(df_regional)} regional annual, {len(df_sci)} SCI rows -> {session_dir.resolve()}"
        )
        return exported


    async def _run_eurostat_business_session(self, config: Dict[str, Any]) -> Dict[str, Optional[Path]]:
        """Direct REST API session for Eurostat Business Environment & City Statistics (Zero-browser)."""
        from connectors.eurostat_business.connector import build_business_dataframes

        start_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        out_cfg = config.get("output", {})
        eb_cfg = dict(config.get("eurostat_business", {}))

        start_year = int(eb_cfg.get("start_year", 2018))
        end_year = int(eb_cfg.get("end_year", 2026))
        if end_year < start_year:
            start_year, end_year = end_year, start_year

        inc_bd = bool(eb_cfg.get("include_bd", True))
        inc_macro = bool(eb_cfg.get("include_macro", True))
        inc_cities = bool(eb_cfg.get("include_cities", True))
        if not (inc_bd or inc_macro or inc_cities):
            inc_bd = True

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        session_dir = Path(out_cfg.get("base_dir", "outputs")) / f"ScienceExtreme_eurostat_business_{stamp}"
        session_dir.mkdir(parents=True, exist_ok=True)

        self.log_cb("=== EUROSTAT BUSINESS & CITIES API SESSION (NO BROWSER REQUIRED) ===")
        self.progress_cb(0, 1, "discovery")
        self.fraction_cb(0.05, "discovery")

        raw_dests = [d.get("name", "") for d in config.get("destinations", []) if d.get("name")]
        resolved = self.connector.resolve_geo_scope(raw_dests)
        if not resolved:
            raise ValueError(
                "Не са разпознати валидни територии за Евростат Бизнес и градове. "
                "Въведете напр. BG341 (Бургас), BG331 (Варна), BG004C, ALL_BG_NUTS3 или ALL_BG_CITIES."
            )

        countries = [c for c, m in resolved.items() if m["level"] == "Country"]
        nuts2 = [c for c, m in resolved.items() if m["level"] == "NUTS2"]
        nuts3 = [c for c, m in resolved.items() if m["level"] == "NUTS3"]
        cities = [c for c, m in resolved.items() if m["level"] == "City"]

        # Auto-pair matched Bulgarian City codes when NUTS 3 oblasts are selected & Cities block is ON
        if inc_cities and nuts3:
            for n3 in nuts3:
                c_code = self.connector.geo_meta.get(n3, {}).get("city_code")
                if c_code and c_code not in cities:
                    cities.append(c_code)
                    if c_code in self.connector.geo_meta:
                        resolved[c_code] = dict(self.connector.geo_meta[c_code])

        # Auto-pair matched NUTS 3 oblasts when only Cities are selected & NUTS3 blocks are ON
        if (inc_bd or inc_macro) and cities and not nuts3:
            for cc in cities:
                n3_code = self.connector.geo_meta.get(cc, {}).get("nuts3")
                if n3_code and n3_code not in nuts3:
                    nuts3.append(n3_code)
                    if n3_code in self.connector.geo_meta:
                        resolved[n3_code] = dict(self.connector.geo_meta[n3_code])

        geo_nuts_targets = list(dict.fromkeys(countries + nuts2 + nuts3))

        def _chunks(lst: List[str], size: int = 10) -> List[List[str]]:
            return [lst[i:i + size] for i in range(0, len(lst), size)]

        jobs: List[Tuple[str, List[str]]] = []
        if inc_bd and geo_nuts_targets:
            for ch in _chunks(geo_nuts_targets, 10):
                jobs.append(("bd_hgnace_r", ch))
                jobs.append(("bd_size_r", ch))
        if inc_macro and geo_nuts_targets:
            for ch in _chunks(geo_nuts_targets, 12):
                jobs.append(("nama_10r_3gdp", ch))
                jobs.append(("nama_10r_3gva", ch))
                jobs.append(("nama_10r_3empers", ch))
        if inc_cities and cities:
            for ch in _chunks(cities, 10):
                jobs.append(("urb_cecfi", ch))
                jobs.append(("urb_clma", ch))
                jobs.append(("urb_ctour", ch))
                jobs.append(("urb_cpop1", ch))

        self.log_cb(
            f"[Eurostat Business] Resolved {len(resolved)} territories "
            f"(Countries={len(countries)}, NUTS2={len(nuts2)}, NUTS3={len(nuts3)}, Cities={len(cities)}) | "
            f"Period: {start_year}-{end_year} | Batched API calls: {len(jobs)}"
        )

        all_raw_rows: List[Dict[str, Any]] = []
        datasets_used: List[str] = []
        updated_stamps: Dict[str, str] = {}
        api_errors: List[str] = []
        ok_calls = 0

        self.progress_cb(0, max(1, len(jobs)), "extraction")

        for j_idx, (ds_code, g_batch) in enumerate(jobs, start=1):
            if await self._check_pause_stop():
                break
            self.log_cb(
                f"[Eurostat Business | {j_idx}/{len(jobs)}] Fetching {ds_code} "
                f"({', '.join(g_batch[:6])}{'...' if len(g_batch) > 6 else ''})..."
            )
            rows, meta, _ = await self.connector.fetch_dataset_batch(
                dataset_code=ds_code,
                geo_codes=g_batch,
                start_year=start_year,
                end_year=end_year,
                log_fn=self.log_cb,
            )
            if ds_code not in datasets_used:
                datasets_used.append(ds_code)
            if meta.get("updated"):
                updated_stamps[ds_code] = str(meta["updated"])
            if meta.get("error"):
                api_errors.append(f"{ds_code}: {meta['error']}")
                self.log_cb(f"   -> {ds_code}: warning ({meta['error']})")
            else:
                all_raw_rows.extend(rows)
                ok_calls += 1
                self.log_cb(f"   -> {ds_code}: {len(rows)} official observations decoded.")

            self.progress_cb(j_idx, len(jobs), "extraction")
            self.fraction_cb(min(0.92, 0.08 + 0.84 * (j_idx / max(1, len(jobs)))), "extraction")
            self.stats_cb({
                "ok": ok_calls,
                "partial": 0,
                "error": len(api_errors),
                "geo_flag": 0,
                "excluded": 0,
                "reviews": len(all_raw_rows),
            })

        self.log_cb("=== BUILDING NUTS 3 MACRO/BUSINESS, DEMOGRAPHY DETAIL & CITY STATISTICS PANELS ===")
        df_macro, df_bd_detail, df_cities, df_long, dynamic_meta = build_business_dataframes(
            raw_rows=all_raw_rows,
            geo_labels=resolved,
            start_year=start_year,
            end_year=end_year,
        )

        end_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        run_meta = {
            "Software_Name": "ScienceExtreme",
            "Software_Version": self.SOFTWARE_VERSION,
            "Platform": self.connector.platform_name,
            "Data_Source": "Eurostat Dissemination Statistics REST API v1.0 (JSON-stat 2.0)",
            "Start_UTC": start_utc,
            "End_UTC": end_utc,
            "Datasets_Fetched": ", ".join(datasets_used),
            "Period_Range": f"{start_year} -> {end_year}",
            "Geos_Resolved": ", ".join(f"{k} ({v.get('name_bg') or k})" for k, v in list(resolved.items())[:22]) + (" ..." if len(resolved) > 22 else ""),
            "Macro_Rows": len(df_macro),
            "BD_Detail_Rows": len(df_bd_detail),
            "Cities_Rows": len(df_cities),
            "Long_Raw_Rows": len(df_long),
            "Eurostat_Last_Updated": "; ".join(f"{k}:{v}" for k, v in updated_stamps.items()) or "N/A",
            "API_Errors": " | ".join(api_errors) if api_errors else "None",
            "Browser_Session_Mode": "Direct HTTPS REST API (No Browser)",
        }

        self.progress_cb(1, 1, "export")
        self.fraction_cb(0.96, "export")
        self.log_cb("=== STAGE 4: EXPORTING EUROSTAT BUSINESS & CITIES SCIENTIFIC PACKAGE ===")

        exported = self.exporter.export_business_package(
            df_macro=df_macro,
            df_bd_detail=df_bd_detail,
            df_cities=df_cities,
            df_long=df_long,
            dynamic_meta=dynamic_meta,
            output_dir=session_dir,
            run_meta=run_meta,
            export_xlsx=bool(out_cfg.get("export_xlsx", True)),
            export_csv=bool(out_cfg.get("export_csv", True)),
            language=out_cfg.get("ui_language", "bg"),
            platform_slug="eurostat_business",
        )
        exported["session_dir"] = session_dir
        self.progress_cb(1, 1, "done")
        self.fraction_cb(1.0, "done")
        self.log_cb(
            f"[DONE] Eurostat Business & Cities package saved: {len(df_macro)} macro rows, "
            f"{len(df_bd_detail)} business demography rows, {len(df_cities)} city rows -> {session_dir.resolve()}"
        )
        return exported


    async def _run_nsi_bulgaria_session(self, config: Dict[str, Any]) -> Dict[str, Optional[Path]]:
        """Direct HTTPS Open Data CSV session for Bulgarian NSI (Zero-browser)."""
        from connectors.nsi_bulgaria.connector import (
            BGN_PER_EUR_FIXED,
            build_nsi_tourism_1363_dataframes,
            decode_generic_nsi_dataset,
        )

        start_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        out_cfg = config.get("output", {})
        nsi_cfg = dict(config.get("nsi", {}))

        start_year = int(nsi_cfg.get("start_year", 2018))
        end_year = int(nsi_cfg.get("end_year", 2026))
        if end_year < start_year:
            start_year, end_year = end_year, start_year

        inc_tourism = bool(nsi_cfg.get("include_tourism", True))
        inc_business = bool(nsi_cfg.get("include_business", False))
        inc_regional = bool(nsi_cfg.get("include_regional", False))
        custom_ids_raw = str(nsi_cfg.get("custom_ids") or "").strip()

        custom_ids = [x.strip() for x in re.split(r"[,;\s]+", custom_ids_raw) if x.strip().isdigit()]
        if not (inc_tourism or inc_business or inc_regional or custom_ids):
            inc_tourism = True

        ds_catalog = self.connector.catalog.get("datasets", {})
        dataset_ids: List[str] = []
        if inc_tourism:
            dataset_ids.extend(["1363", "844"])
        if inc_business:
            dataset_ids.extend(["612", "365", "868", "865", "1759"])
        if inc_regional:
            dataset_ids.extend(["629", "654", "908", "1011", "1133", "1169"])
        for cid in custom_ids:
            if cid not in dataset_ids:
                dataset_ids.append(cid)
        dataset_ids = list(dict.fromkeys(dataset_ids))

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        session_dir = Path(out_cfg.get("base_dir", "outputs")) / f"ScienceExtreme_nsi_bulgaria_{stamp}"
        session_dir.mkdir(parents=True, exist_ok=True)

        self.log_cb("=== NSI BULGARIA (НСИ ОТВОРЕНИ ДАННИ / ИНФОСТАТ) SESSION (NO BROWSER) ===")
        self.progress_cb(0, 1, "discovery")
        self.fraction_cb(0.05, "discovery")

        raw_dests = [d.get("name", "") for d in config.get("destinations", []) if d.get("name")]
        resolved = self.connector.resolve_geo_scope(raw_dests)
        selected_geo_set = set(resolved.keys()) if resolved else None

        self.log_cb(
            f"[NSI] Scope: {len(resolved) if resolved else 'ALL'} NUTS territories | "
            f"Period: {start_year}-{end_year} | Datasets ({len(dataset_ids)}): {', '.join(dataset_ids)}"
        )

        df_monthly = pd.DataFrame()
        df_annual = pd.DataFrame()
        df_long = pd.DataFrame()
        multi_rows: List[Dict[str, Any]] = []
        api_errors: List[str] = []
        ok_calls = 0
        total_obs = 0

        self.progress_cb(0, max(1, len(dataset_ids)), "extraction")

        for idx, did in enumerate(dataset_ids, start=1):
            if await self._check_pause_stop():
                break
            ds_title = (ds_catalog.get(did) or {}).get("title_bg") or f"NSI Dataset ID={did}"
            self.log_cb(f"[NSI | {idx}/{len(dataset_ids)}] Downloading ID={did} ({ds_title[:75]})...")
            data_rows, fields_map, cl_map, err = await self.connector.fetch_dataset_bundle(did, log_fn=self.log_cb)
            if err:
                api_errors.append(f"ID={did}: {err}")
                self.log_cb(f"   -> ID={did}: warning ({err})")
            else:
                ok_calls += 1
                if did == "1363":
                    df_monthly, df_annual, df_long = await asyncio.to_thread(
                        build_nsi_tourism_1363_dataframes,
                        data_rows,
                        cl_map,
                        selected_geo_set,
                        start_year,
                        end_year,
                        BGN_PER_EUR_FIXED,
                    )
                    total_obs += len(df_long)
                    self.log_cb(
                        f"   -> ID=1363: {len(df_monthly)} monthly rows, {len(df_annual)} annual SCI rows "
                        f"({len(df_long)} raw observations decoded)."
                    )
                else:
                    decoded = await asyncio.to_thread(
                        decode_generic_nsi_dataset,
                        did,
                        ds_title,
                        data_rows,
                        fields_map,
                        cl_map,
                        selected_geo_set,
                        start_year,
                        end_year,
                    )
                    multi_rows.extend(decoded)
                    total_obs += len(decoded)
                    self.log_cb(f"   -> ID={did}: {len(decoded)} official observations decoded.")

            self.progress_cb(idx, len(dataset_ids), "extraction")
            self.fraction_cb(min(0.92, 0.08 + 0.84 * (idx / max(1, len(dataset_ids)))), "extraction")
            self.stats_cb({
                "ok": ok_calls,
                "partial": 0,
                "error": len(api_errors),
                "geo_flag": 0,
                "excluded": 0,
                "reviews": total_obs,
            })

        df_multi = pd.DataFrame(multi_rows)
        if not df_multi.empty:
            df_multi = df_multi.sort_values(["Dataset_ID", "Geo_Code", "Time_Period"]).reset_index(drop=True)

        end_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        run_meta = {
            "Software_Name": "ScienceExtreme",
            "Software_Version": self.SOFTWARE_VERSION,
            "Platform": self.connector.platform_name,
            "Data_Source": "NSI Bulgaria Open Data / Infostat (https://www.nsi.bg/opendata/?l=bg)",
            "Start_UTC": start_utc,
            "End_UTC": end_utc,
            "Datasets_Fetched": ", ".join(dataset_ids),
            "Period_Range": f"{start_year} -> {end_year}",
            "Geos_Resolved": ", ".join(f"{k} ({v.get('name_bg') or k})" for k, v in list(resolved.items())[:22]) + (" ..." if len(resolved) > 22 else "") if resolved else "ALL",
            "Tourism_Monthly_Rows": len(df_monthly),
            "Tourism_Annual_Rows": len(df_annual),
            "Multi_Tidy_Rows": len(df_multi),
            "Tourism_Long_Rows": len(df_long),
            "Fixed_Exchange_Rate_BGN_EUR": BGN_PER_EUR_FIXED,
            "API_Errors": " | ".join(api_errors) if api_errors else "None",
            "Browser_Session_Mode": "Direct HTTPS Open Data CSV (No Browser)",
        }

        self.progress_cb(1, 1, "export")
        self.fraction_cb(0.96, "export")
        self.log_cb("=== STAGE 4: EXPORTING NSI BULGARIA SCIENTIFIC PACKAGE ===")

        exported = self.exporter.export_nsi_package(
            df_monthly=df_monthly,
            df_annual=df_annual,
            df_multi=df_multi,
            df_long=df_long,
            output_dir=session_dir,
            run_meta=run_meta,
            export_xlsx=bool(out_cfg.get("export_xlsx", True)),
            export_csv=bool(out_cfg.get("export_csv", True)),
            language=out_cfg.get("ui_language", "bg"),
            platform_slug="nsi_bulgaria",
        )
        exported["session_dir"] = session_dir
        self.progress_cb(1, 1, "done")
        self.fraction_cb(1.0, "done")
        self.log_cb(
            f"[DONE] NSI Bulgaria package saved: {len(df_monthly)} monthly tourism, "
            f"{len(df_annual)} annual SCI, {len(df_multi)} multi-dataset rows -> {session_dir.resolve()}"
        )
        return exported


    async def _run_oecd_tourism_session(self, config: Dict[str, Any]) -> Dict[str, Optional[Path]]:
        """Direct HTTPS SDMX CSV session for OECD Data Explorer Tourism (Zero-browser)."""
        from connectors.oecd_tourism.connector import (
            BGN_PER_EUR_FIXED,
            build_oecd_tourism_dataframes,
            parse_oecd_sdmx_csv,
        )

        start_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        out_cfg = config.get("output", {})
        oecd_cfg = dict(config.get("oecd_tourism", {}))

        start_year = int(oecd_cfg.get("start_year", 2018))
        end_year = int(oecd_cfg.get("end_year", 2026))
        if end_year < start_year:
            start_year, end_year = end_year, start_year

        inc_flows = bool(oecd_cfg.get("include_flows", True))
        inc_econ = bool(oecd_cfg.get("include_economy", True))
        inc_ent = bool(oecd_cfg.get("include_enterprises", True))
        if not (inc_flows or inc_econ or inc_ent):
            inc_flows = True

        df_catalog = self.connector.catalog.get("dataflows", {})
        selected_flows: List[str] = []
        for df_id, meta in df_catalog.items():
            blk = meta.get("block")
            if (blk == "flows" and inc_flows) or (blk == "economy" and inc_econ) or (blk == "enterprises" and inc_ent):
                selected_flows.append(df_id)

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        session_dir = Path(out_cfg.get("base_dir", "outputs")) / f"ScienceExtreme_oecd_tourism_{stamp}"
        session_dir.mkdir(parents=True, exist_ok=True)

        self.log_cb("=== OECD TOURISM (ОИСР SDMX REST API) SESSION (NO BROWSER) ===")
        self.progress_cb(0, 1, "discovery")
        self.fraction_cb(0.05, "discovery")

        raw_dests = [d.get("name", "") for d in config.get("destinations", []) if d.get("name")]
        selected_iso3 = self.connector.resolve_countries(raw_dests)
        scope_lbl = ", ".join(sorted(selected_iso3)) if selected_iso3 else "ALL OECD & Partner Countries"

        self.log_cb(
            f"[OECD] Countries: {scope_lbl} | Period: {start_year}-{end_year} | "
            f"Dataflows ({len(selected_flows)}): {', '.join(selected_flows)}"
        )

        all_tidy_rows: List[Dict[str, Any]] = []
        api_errors: List[str] = []
        ok_calls = 0

        self.progress_cb(0, max(1, len(selected_flows)), "extraction")

        for idx, df_id in enumerate(selected_flows, start=1):
            if await self._check_pause_stop():
                break
            if idx > 1:
                await asyncio.sleep(1.5)  # Polite pacing avoids OECD Cloudflare rate limiting
            self.log_cb(f"[OECD | {idx}/{len(selected_flows)}] Fetching {df_id}...")
            csv_txt, err, _ = await self.connector.fetch_dataflow(df_id, start_year, end_year, log_fn=self.log_cb)
            if err:
                api_errors.append(f"{df_id}: {err}")
                self.log_cb(f"   -> {df_id}: warning ({err})")
            else:
                ok_calls += 1
                parsed = await asyncio.to_thread(
                    parse_oecd_sdmx_csv,
                    csv_txt,
                    df_id,
                    selected_iso3,
                    start_year,
                    end_year,
                    BGN_PER_EUR_FIXED,
                )
                all_tidy_rows.extend(parsed)
                self.log_cb(f"   -> {df_id}: {len(parsed)} official observations decoded.")

            self.progress_cb(idx, len(selected_flows), "extraction")
            self.fraction_cb(min(0.92, 0.08 + 0.84 * (idx / max(1, len(selected_flows)))), "extraction")
            self.stats_cb({
                "ok": ok_calls,
                "partial": 0,
                "error": len(api_errors),
                "geo_flag": 0,
                "excluded": 0,
                "reviews": len(all_tidy_rows),
            })

        df_summary, df_ent_emp, df_tidy = await asyncio.to_thread(build_oecd_tourism_dataframes, all_tidy_rows)
        end_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")

        run_meta = {
            "Software_Name": "ScienceExtreme",
            "Software_Version": self.SOFTWARE_VERSION,
            "Platform": self.connector.platform_name,
            "Data_Source": "OECD Data Explorer SDMX REST API (https://sdmx.oecd.org — OECD.CFE.TOU)",
            "Start_UTC": start_utc,
            "End_UTC": end_utc,
            "Dataflows_Fetched": ", ".join(selected_flows),
            "Period_Range": f"{start_year} -> {end_year}",
            "Countries_Scope": scope_lbl,
            "Summary_Rows": len(df_summary),
            "Ent_Emp_Rows": len(df_ent_emp),
            "Tidy_Rows": len(df_tidy),
            "Fixed_Exchange_Rate_BGN_EUR": BGN_PER_EUR_FIXED,
            "API_Errors": " | ".join(api_errors) if api_errors else "None",
            "Browser_Session_Mode": "Direct HTTPS SDMX CSV (No Browser)",
        }

        self.progress_cb(1, 1, "export")
        self.fraction_cb(0.96, "export")
        self.log_cb("=== STAGE 4: EXPORTING OECD TOURISM SCIENTIFIC PACKAGE ===")

        exported = self.exporter.export_oecd_package(
            df_summary=df_summary,
            df_ent_emp=df_ent_emp,
            df_tidy=df_tidy,
            output_dir=session_dir,
            run_meta=run_meta,
            export_xlsx=bool(out_cfg.get("export_xlsx", True)),
            export_csv=bool(out_cfg.get("export_csv", True)),
            language=out_cfg.get("ui_language", "bg"),
            platform_slug="oecd_tourism",
        )
        exported["session_dir"] = session_dir
        self.progress_cb(1, 1, "done")
        self.fraction_cb(1.0, "done")
        self.log_cb(
            f"[DONE] OECD Tourism package saved: {len(df_summary)} summary rows, "
            f"{len(df_tidy)} SDMX observations -> {session_dir.resolve()}"
        )
        return exported

    async def _run_eu_tourism_dashboard_session(self, config: Dict[str, Any]) -> Dict[str, Optional[Path]]:
        """Direct HTTPS EC/JRC UDP v2 CSV session for EU Tourism Dashboard (Zero-browser, 36 indicators)."""
        from connectors.eu_tourism_dashboard.connector import (
            build_eu_td_dataframes,
            parse_eu_td_csv,
        )

        start_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        out_cfg = config.get("output", {})
        td_cfg = dict(config.get("eu_tourism_dashboard", {}))

        start_year = int(td_cfg.get("start_year", 2019))
        end_year = int(td_cfg.get("end_year", 2026))
        if end_year < start_year:
            start_year, end_year = end_year, start_year

        active_pillars = set()
        if td_cfg.get("include_green", True):
            active_pillars.add("green")
        if td_cfg.get("include_digital", True):
            active_pillars.add("digital")
        if td_cfg.get("include_socio_economic", True):
            active_pillars.add("socio_economic")
        if td_cfg.get("include_descriptors", True):
            active_pillars.add("descriptors")
        if not active_pillars:
            active_pillars = {"green", "digital", "socio_economic", "descriptors"}

        ind_catalog = self.connector.catalog.get("indicators", {})
        selected_codes = [
            code for code, meta in ind_catalog.items()
            if meta.get("pillar") in active_pillars
        ]

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        session_dir = Path(out_cfg.get("base_dir", "outputs")) / f"ScienceExtreme_eu_tourism_dashboard_{stamp}"
        session_dir.mkdir(parents=True, exist_ok=True)

        self.log_cb("=== EU TOURISM DASHBOARD (ЕК / JRC UDP v2 API) SESSION (NO BROWSER) ===")
        self.progress_cb(0, 1, "discovery")
        self.fraction_cb(0.05, "discovery")

        raw_dests = [d.get("name", "") for d in config.get("destinations", []) if d.get("name")]
        selected_geos, allowed_levels = self.connector.resolve_geo_scope(raw_dests)
        scope_summary = (
            f"Levels={sorted(allowed_levels)} | Geos="
            + (", ".join(sorted(selected_geos)[:18]) + (" ..." if len(selected_geos) > 18 else "") if selected_geos else "ALL EU27+EFTA")
        )
        self.log_cb(
            f"[EU Dashboard] {scope_summary} | Period: {start_year}-{end_year} | "
            f"Indicators: {len(selected_codes)}/36 ({', '.join(sorted(active_pillars))})"
        )

        all_tidy_rows: List[Dict[str, Any]] = []
        api_errors: List[str] = []
        ok_calls = 0

        self.progress_cb(0, max(1, len(selected_codes)), "extraction")
        sem = asyncio.Semaphore(4)
        done_cnt = 0

        async def _fetch_one(code: str) -> None:
            nonlocal ok_calls, done_cnt
            if await self._check_pause_stop():
                return
            meta = ind_catalog[code]
            async with sem:
                if await self._check_pause_stop():
                    return
                csv_txt, err, _ = await self.connector.fetch_indicator(code, log_fn=self.log_cb)
                if err:
                    api_errors.append(f"{code}: {err}")
                else:
                    ok_calls += 1
                    parsed = await asyncio.to_thread(
                        parse_eu_td_csv,
                        csv_txt,
                        code,
                        meta.get("name_en", code),
                        meta.get("pillar", "descriptors"),
                        selected_geos,
                        allowed_levels,
                        start_year,
                        end_year,
                    )
                    all_tidy_rows.extend(parsed)
                done_cnt += 1
                if done_cnt == 1 or done_cnt % 6 == 0 or done_cnt == len(selected_codes):
                    self.log_cb(
                        f"   [EU Dashboard | {done_cnt}/{len(selected_codes)}] {code} ({meta.get('name_en')}) | "
                        f"Total obs={len(all_tidy_rows)}"
                    )
                self.progress_cb(done_cnt, len(selected_codes), "extraction")
                self.fraction_cb(min(0.92, 0.08 + 0.84 * (done_cnt / max(1, len(selected_codes)))), "extraction")
                self.stats_cb({
                    "ok": ok_calls,
                    "partial": 0,
                    "error": len(api_errors),
                    "geo_flag": 0,
                    "excluded": 0,
                    "reviews": len(all_tidy_rows),
                })

        for i in range(0, len(selected_codes), 8):
            if await self._check_pause_stop():
                break
            await asyncio.gather(*(_fetch_one(c) for c in selected_codes[i:i + 8]))

        df_wide, df_tidy = await asyncio.to_thread(build_eu_td_dataframes, all_tidy_rows)
        end_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")

        run_meta = {
            "Software_Name": "ScienceExtreme",
            "Software_Version": self.SOFTWARE_VERSION,
            "Platform": self.connector.platform_name,
            "Data_Source": "European Commission JRC / DG MOVE — EU Tourism Dashboard UDP v2 API",
            "Start_UTC": start_utc,
            "End_UTC": end_utc,
            "Indicators_Count": len(selected_codes),
            "Indicators_Fetched": ", ".join(selected_codes),
            "Period_Range": f"{start_year} -> {end_year}",
            "Scope_Summary": scope_summary,
            "Wide_Rows": len(df_wide),
            "Tidy_Rows": len(df_tidy),
            "API_Errors": " | ".join(api_errors) if api_errors else "None",
            "Browser_Session_Mode": "Direct HTTPS UDP v2 CSV (4x Parallel, No Browser)",
        }

        self.progress_cb(1, 1, "export")
        self.fraction_cb(0.96, "export")
        self.log_cb("=== STAGE 4: EXPORTING EU TOURISM DASHBOARD SCIENTIFIC PACKAGE ===")

        exported = self.exporter.export_eu_td_package(
            df_wide=df_wide,
            df_tidy=df_tidy,
            indicators_catalog=ind_catalog,
            output_dir=session_dir,
            run_meta=run_meta,
            export_xlsx=bool(out_cfg.get("export_xlsx", True)),
            export_csv=bool(out_cfg.get("export_csv", True)),
            language=out_cfg.get("ui_language", "bg"),
            platform_slug="eu_tourism_dashboard",
        )
        exported["session_dir"] = session_dir
        self.progress_cb(1, 1, "done")
        self.fraction_cb(1.0, "done")
        self.log_cb(
            f"[DONE] EU Tourism Dashboard package saved: {len(df_wide)} wide rows, "
            f"{len(df_tidy)} observations across {ok_calls}/{len(selected_codes)} indicators -> {session_dir.resolve()}"
        )
        return exported


    async def _run_nacid_ras_session(self, config: Dict[str, Any]) -> Dict[str, Optional[Path]]:
        """Direct HTTPS JSON REST API session for Bulgarian NACID RAS (Zero-browser, polite single-threaded)."""
        import json as _json
        import random
        from collections import defaultdict
        from connectors.nacid_ras.connector import (
            build_nacid_ras_dataframes,
            load_nrs_cache,
            load_ras_checkpoint,
        )

        start_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        out_cfg = config.get("output", {})
        ras_cfg = dict(config.get("nacid_ras", {}))

        habilitated_only = bool(ras_cfg.get("habilitated_only", True))
        max_profiles = int(ras_cfg.get("max_profiles", 0) or 0)
        delay_min = float(ras_cfg.get("delay_min", 0.7))
        delay_max = max(delay_min, float(ras_cfg.get("delay_max", 1.5)))
        timeout = int(ras_cfg.get("timeout", 60))
        verify_ssl = bool(ras_cfg.get("verify_ssl", True))
        nrs_cache_path = str(ras_cfg.get("nrs_cache_path") or "").strip()
        reprocess_only = bool(ras_cfg.get("reprocess_only", False))
        include_raw = bool(ras_cfg.get("include_raw", True))
        page_size = int(ras_cfg.get("page_size", 25) or 25)

        if out_cfg.get("resume_dir"):
            session_dir = Path(out_cfg["resume_dir"])
        else:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            session_dir = Path(out_cfg.get("base_dir", "outputs")) / f"ScienceExtreme_nacid_ras_{stamp}"
        session_dir.mkdir(parents=True, exist_ok=True)

        checkpoint_path = session_dir / "checkpoint_profiles.jsonl"
        completed = load_ras_checkpoint(checkpoint_path)
        nrs_lookup = load_nrs_cache(nrs_cache_path) if nrs_cache_path else None

        self.log_cb("=== NACID RAS (РЕГИСТЪР ЗА АКАДЕМИЧНИ ДЛЪЖНОСТИ И ДИСЕРТАЦИИ) API SESSION ===")
        self.progress_cb(0, 1, "discovery")
        self.fraction_cb(0.03, "discovery")

        api_errors: List[str] = []
        raw_dests = [d.get("name", "") for d in config.get("destinations", []) if d.get("name")]
        areas_scope_label = ""
        ordered_profiles: List[Tuple[int, List[str], Dict[str, Any]]] = []

        if reprocess_only:
            if not completed:
                raise FileNotFoundError(f"No checkpoint_profiles.jsonl found in {session_dir}")
            self.log_cb(f"[NACID RAS] Offline reprocess mode: {len(completed)} cached profiles loaded.")
            ordered_profiles = [(lid, areas, prof) for lid, (areas, prof) in completed.items()]
            seen_a = sorted({a for _, areas, _ in ordered_profiles for a in areas})
            areas_scope_label = ", ".join(seen_a) if seen_a else "Cached Checkpoint"
        else:
            if completed:
                self.log_cb(f"[NACID RAS CHECKPOINT] Restored {len(completed)} previously downloaded profiles.")

            # Stage 1: Resolve target research areas dynamically from RAS (with fallback map)
            try:
                all_areas = await self.connector.fetch_research_areas(
                    timeout=timeout,
                    verify_ssl=verify_ssl,
                    delay_min=delay_min,
                    delay_max=delay_max,
                    log_fn=self.log_cb,
                    stop_check=lambda: self._stop_requested,
                )
            except Exception as exc:
                api_errors.append(f"ResearchArea nomenclature fallback: {exc}")
                self.log_cb(f"[NACID RAS] Nomenclature fetch warning ({exc}); using fallback map.")
                all_areas = list(self.connector.fallback_areas_by_code.values())

            target_areas = self.connector.resolve_target_areas(raw_dests, available_areas=all_areas)
            if not target_areas:
                raise ValueError(
                    "Не са разпознати валидни професионални направления за НАЦИД РАС "
                    "(напр. 3.9., 4.4., 3.8., 3.7., 5.5., 5.1. или ALL)."
                )
            areas_scope_label = ", ".join(f"{a.get('code')} ({a.get('name', '')})" for a in target_areas)
            self.log_cb(
                f"[NACID RAS] Target areas ({len(target_areas)}): {areas_scope_label} | "
                f"Habilitated only: {habilitated_only}"
            )

            # Stage 2: Collect deduplicated lotIds per area (single-threaded polite pacing)
            lot_to_areas: Dict[int, List[str]] = defaultdict(list)
            for a_idx, area in enumerate(target_areas, start=1):
                if await self._check_pause_stop():
                    break
                code = self.connector.normalize_area_code(area.get("code", ""))
                try:
                    total_cnt, lot_ids = await self.connector.search_lot_ids_by_area(
                        area=area,
                        habilitated_only=habilitated_only,
                        page_size=page_size,
                        timeout=timeout,
                        verify_ssl=verify_ssl,
                        delay_min=delay_min,
                        delay_max=delay_max,
                        log_fn=self.log_cb,
                        stop_check=lambda: self._stop_requested,
                        pause_check=self._check_pause_stop,
                    )
                    self.log_cb(
                        f"   [Area {a_idx}/{len(target_areas)}] {code} ({area.get('name', '')}): "
                        f"totalCount={total_cnt}, collected={len(lot_ids)}"
                    )
                    for lid in lot_ids:
                        if code not in lot_to_areas[lid]:
                            lot_to_areas[lid].append(code)
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    api_errors.append(f"Area {code}: {exc}")
                    self.log_cb(f"   [ERROR] Area {code}: {exc}")

                self.progress_cb(a_idx, len(target_areas), "discovery")
                self.fraction_cb(0.05 + 0.15 * (a_idx / max(1, len(target_areas))), "discovery")

            unique_lots = list(lot_to_areas.keys())
            if max_profiles > 0:
                unique_lots = unique_lots[:max_profiles]

            self.log_cb(
                f"[NACID RAS] Queued {len(unique_lots)} unique profiles "
                f"(already in checkpoint: {sum(1 for x in unique_lots if x in completed)})"
            )

            # Stage 3: Single-threaded polite PersonPreview extraction + live JSONL checkpoint
            self.progress_cb(0, max(1, len(unique_lots)), "extraction")
            pubs_running = sum(len((completed[x][1].get("publications") or [])) for x in unique_lots if x in completed)
            done_cnt = 0

            with checkpoint_path.open("a", encoding="utf-8") as ckpt:
                for idx, lid in enumerate(unique_lots, start=1):
                    if await self._check_pause_stop():
                        break
                    areas_for_lot = lot_to_areas[lid]
                    if lid in completed:
                        done_cnt += 1
                        self.progress_cb(done_cnt, len(unique_lots), "extraction")
                        self.fraction_cb(0.20 + 0.72 * (done_cnt / max(1, len(unique_lots))), "extraction")
                        continue
                    try:
                        profile = await self.connector.fetch_person_preview(
                            lot_id=lid,
                            timeout=timeout,
                            verify_ssl=verify_ssl,
                            log_fn=self.log_cb,
                            stop_check=lambda: self._stop_requested,
                        )
                        pubs_n = len(profile.get("publications") or [])
                        pubs_running += pubs_n
                        completed[lid] = (areas_for_lot, profile)
                        ckpt.write(
                            _json.dumps(
                                {"lotId": lid, "searchAreas": areas_for_lot, "profile": profile},
                                ensure_ascii=False,
                            )
                            + "\n"
                        )
                        ckpt.flush()
                        done_cnt += 1
                        if done_cnt == 1 or done_cnt % 10 == 0 or done_cnt == len(unique_lots):
                            self.log_cb(
                                f"   [{done_cnt}/{len(unique_lots)}] areas={','.join(areas_for_lot)} | "
                                f"pubs={pubs_n} | total_pubs={pubs_running}"
                            )
                    except asyncio.CancelledError:
                        break
                    except Exception as exc:
                        api_errors.append(f"lotId={lid}: {exc}")
                        self.log_cb(f"   [ERROR] [{idx}/{len(unique_lots)}] profile skipped: {exc}")

                    self.progress_cb(idx, len(unique_lots), "extraction")
                    self.fraction_cb(0.20 + 0.72 * (idx / max(1, len(unique_lots))), "extraction")
                    self.stats_cb({
                        "ok": done_cnt,
                        "partial": 0,
                        "error": len(api_errors),
                        "geo_flag": 0,
                        "excluded": 0,
                        "reviews": pubs_running,
                    })
                    if idx < len(unique_lots) and not self._stop_requested:
                        await asyncio.sleep(random.uniform(delay_min, delay_max))

            ordered_profiles = [
                (lid, completed[lid][0], completed[lid][1])
                for lid in unique_lots
                if lid in completed
            ]

        # Stage 4: Build v2.1 DataFrames & Export Scientific Package
        self.progress_cb(1, 1, "export")
        self.fraction_cb(0.95, "export")
        self.log_cb("=== STAGE 4: CLEANING, AUDITING (v2.1) & EXPORTING NACID RAS PACKAGE ===")

        df_catalog, df_cleaned, df_raw, df_area_summary, df_flags = await asyncio.to_thread(
            build_nacid_ras_dataframes,
            ordered_profiles,
            nrs_lookup,
        )

        end_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        run_meta = {
            "Software_Name": "ScienceExtreme",
            "Software_Version": self.SOFTWARE_VERSION,
            "Platform": self.connector.platform_name,
            "Data_Source": "Bulgarian NACID Register of Academic Staff (https://ras.nacid.bg/)",
            "Start_UTC": start_utc,
            "End_UTC": end_utc,
            "Research_Areas_Scope": areas_scope_label,
            "Habilitated_Only": habilitated_only,
            "Reprocess_Only": reprocess_only,
            "Profiles_Processed": len(ordered_profiles),
            "Publications_Total": len(df_cleaned),
            "Catalog_Venues_Count": len(df_catalog),
            "NRS_Cache_Used": bool(nrs_lookup is not None),
            "API_Errors": " | ".join(api_errors) if api_errors else "None",
            "Browser_Session_Mode": "Direct HTTPS JSON REST API (Polite Single-Threaded, No Browser)",
            "Privacy_Compliance_GDPR": "GDPR Art. 5(1)(c) Data Minimization - Personal names/emails/UINs excluded; SHA-256 Profile_Hash only",
        }

        exported = self.exporter.export_nacid_ras_package(
            df_catalog=df_catalog,
            df_cleaned=df_cleaned,
            df_raw=df_raw,
            df_area_summary=df_area_summary,
            df_flags=df_flags,
            output_dir=session_dir,
            run_meta=run_meta,
            export_xlsx=bool(out_cfg.get("export_xlsx", True)),
            export_csv=bool(out_cfg.get("export_csv", True)),
            include_raw=include_raw,
            language=out_cfg.get("ui_language", "bg"),
            platform_slug="nacid_ras",
        )
        exported["session_dir"] = session_dir
        exported["checkpoint"] = checkpoint_path if checkpoint_path.exists() else None
        self.progress_cb(1, 1, "done")
        self.fraction_cb(1.0, "done")
        self.log_cb(
            f"[DONE] NACID RAS package saved: {len(ordered_profiles)} profiles, "
            f"{len(df_cleaned)} publications, {len(df_catalog)} unique venues -> {session_dir.resolve()}"
        )
        return exported


    async def _run_nacid_nrs_session(self, config: Dict[str, Any]) -> Dict[str, Optional[Path]]:
        """Direct HTTPS JSON API + HTTP 503-safe cache session for Bulgarian NACID NRS (Zero-browser)."""
        from connectors.nacid_nrs.connector import (
            build_nacid_nrs_dataframes,
            load_nrs_cache_items,
            save_nrs_cache_atomic,
        )

        start_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        out_cfg = config.get("output", {})
        nrs_cfg = dict(config.get("nacid_nrs", {}))

        active_only = bool(nrs_cfg.get("active_only", False))
        page_size = int(nrs_cfg.get("page_size", 100) or 100)
        delay_min = float(nrs_cfg.get("delay_min", 0.7))
        delay_max = max(delay_min, float(nrs_cfg.get("delay_max", 1.5)))
        timeout = int(nrs_cfg.get("timeout", 45))
        verify_ssl = bool(nrs_cfg.get("verify_ssl", True))
        probe_before_fetch = bool(nrs_cfg.get("probe_before_fetch", True))
        fallback_to_cache = bool(nrs_cfg.get("fallback_to_cache_on_unavailable", True))
        use_cache_only = bool(nrs_cfg.get("use_cache_only", False))
        fail_if_unavailable = bool(nrs_cfg.get("fail_if_unavailable", False))
        cache_path_raw = str(nrs_cfg.get("cache_path") or "").strip()

        if out_cfg.get("resume_dir"):
            session_dir = Path(out_cfg["resume_dir"])
        else:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            session_dir = Path(out_cfg.get("base_dir", "outputs")) / f"ScienceExtreme_nacid_nrs_{stamp}"
        session_dir.mkdir(parents=True, exist_ok=True)

        cache_path = Path(cache_path_raw) if cache_path_raw else (session_dir / "nrs_cache.json")
        raw_queries = [d.get("name", "") for d in config.get("destinations", []) if d.get("name")]

        self.log_cb("=== NACID NRS (НАЦИОНАЛЕН РЕФЕРЕНТЕН СПИСЪК) API & CACHE SESSION ===")
        self.progress_cb(0, 1, "discovery")
        self.fraction_cb(0.05, "discovery")

        raw_items: List[Dict[str, Any]] = []
        data_origin = "NONE"
        availability_status = "SKIPPED (CACHE_ONLY)"
        api_errors: List[str] = []
        saved_cache_path: Optional[Path] = cache_path if cache_path.exists() else None

        if use_cache_only:
            if not cache_path.exists():
                raise FileNotFoundError(f"NRS cache file not found in use_cache_only mode: {cache_path}")
            raw_items, cache_meta = load_nrs_cache_items(cache_path)
            data_origin = f"LOCAL_CACHE_ONLY ({cache_meta.get('fetched_utc') or 'unknown timestamp'})"
            self.log_cb(f"[NACID NRS] Loaded {len(raw_items)} records from local cache: {cache_path}")
        else:
            can_fetch_live = True
            if probe_before_fetch:
                probe = await self.connector.probe_availability(timeout=min(timeout, 25), verify_ssl=verify_ssl)
                availability_status = probe.get("message") or ("OK" if probe.get("available") else "UNAVAILABLE")
                self.log_cb(f"[NACID NRS PROBE] {availability_status}")
                if not probe.get("available"):
                    can_fetch_live = False
                    api_errors.append(availability_status)

            if can_fetch_live and not await self._check_pause_stop():
                self.progress_cb(0, 1, "extraction")
                self.fraction_cb(0.25, "extraction")
                try:
                    raw_items, env_type = await self.connector.fetch_all_records(
                        page_size=page_size,
                        delay_min=delay_min,
                        delay_max=delay_max,
                        timeout=timeout,
                        verify_ssl=verify_ssl,
                        log_fn=self.log_cb,
                        stop_check=lambda: self._stop_requested,
                        pause_check=self._check_pause_stop,
                    )
                    if raw_items:
                        saved_cache_path = save_nrs_cache_atomic(
                            cache_path=cache_path,
                            items=raw_items,
                            source_url=self.connector.endpoint_url,
                        )
                        if not probe_before_fetch:
                            availability_status = f"HTTP 200 OK ({env_type})"
                        data_origin = f"LIVE_API ({env_type})"
                        self.log_cb(
                            f"[NACID NRS] Downloaded {len(raw_items)} records and saved atomic cache: {saved_cache_path}"
                        )
                    else:
                        api_errors.append("Live NRS API returned 0 items; existing cache untouched.")
                        can_fetch_live = False
                except asyncio.CancelledError:
                    api_errors.append("Stopped by user")
                    can_fetch_live = False
                except Exception as exc:
                    api_errors.append(str(exc))
                    availability_status = f"UNAVAILABLE ({exc})"
                    self.log_cb(f"[NACID NRS] Live fetch failed ({exc}); preserving any existing cache.")
                    can_fetch_live = False

            if not raw_items and not can_fetch_live:
                if fallback_to_cache and cache_path.exists():
                    raw_items, cache_meta = load_nrs_cache_items(cache_path)
                    saved_cache_path = cache_path
                    data_origin = f"LOCAL_CACHE_FALLBACK ({cache_meta.get('fetched_utc') or 'unknown timestamp'})"
                    self.log_cb(
                        f"[NACID NRS FALLBACK] Preserved & loaded {len(raw_items)} cached records from: {cache_path}"
                    )
                elif fail_if_unavailable:
                    raise RuntimeError(f"NACID NRS unavailable and no local cache available: {availability_status}")
                else:
                    data_origin = "UNAVAILABLE_NO_CACHE"
                    self.log_cb("[NACID NRS] Endpoint unavailable and no local cache found; exporting empty diagnostic package.")

        self.progress_cb(1, 1, "export")
        self.fraction_cb(0.90, "export")
        self.log_cb("=== STAGE 4: NORMALIZING & EXPORTING NACID NRS SCIENTIFIC PACKAGE ===")

        df_editions, df_summary = await asyncio.to_thread(
            build_nacid_nrs_dataframes,
            raw_items,
            raw_queries,
            active_only,
        )

        self.stats_cb({
            "ok": len(df_editions),
            "partial": 0,
            "error": len(api_errors),
            "geo_flag": 0,
            "excluded": max(0, len(raw_items) - len(df_editions)),
            "reviews": len(raw_items),
        })

        end_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        run_meta = {
            "Software_Name": "ScienceExtreme",
            "Software_Version": self.SOFTWARE_VERSION,
            "Platform": self.connector.platform_name,
            "Data_Source": f"Bulgarian NACID National Reference List ({self.connector.endpoint_url})",
            "Start_UTC": start_utc,
            "End_UTC": end_utc,
            "Availability_Status": availability_status,
            "Data_Origin": data_origin,
            "Filter_Queries": ", ".join(raw_queries) if raw_queries else "ALL",
            "Active_Only": active_only,
            "Total_Raw_Items": len(raw_items),
            "Editions_Exported": len(df_editions),
            "Cache_Path": str(saved_cache_path.resolve()) if saved_cache_path and saved_cache_path.exists() else "None",
            "API_Errors": " | ".join(api_errors) if api_errors else "None",
            "Browser_Session_Mode": "Direct HTTPS JSON REST API + 503-Safe Local Cache (No Browser)",
        }

        exported = self.exporter.export_nacid_nrs_package(
            df_editions=df_editions,
            df_summary=df_summary,
            output_dir=session_dir,
            run_meta=run_meta,
            export_xlsx=bool(out_cfg.get("export_xlsx", True)),
            export_csv=bool(out_cfg.get("export_csv", True)),
            language=out_cfg.get("ui_language", "bg"),
            platform_slug="nacid_nrs",
        )
        exported["session_dir"] = session_dir
        exported["cache"] = saved_cache_path if (saved_cache_path and saved_cache_path.exists()) else None
        self.progress_cb(1, 1, "done")
        self.fraction_cb(1.0, "done")
        self.log_cb(
            f"[DONE] NACID NRS package saved: {len(df_editions)} editions (origin={data_origin}) -> {session_dir.resolve()}"
        )
        return exported
