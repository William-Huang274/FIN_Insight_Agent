from __future__ import annotations

import json
import os
import re
import time
from threading import Lock
from urllib.parse import urlsplit
import html as html_lib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests


class SecEdgarConnectorError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        reason_code: str | None = None,
        diagnostics: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.diagnostics = diagnostics or {}


class SecEdgarConnector:
    COMPANY_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
    SUBMISSIONS_URL_TEMPLATE = "https://data.sec.gov/submissions/CIK{cik}.json"
    SUBMISSIONS_FILE_URL_TEMPLATE = "https://data.sec.gov/submissions/{file_name}"
    ARCHIVES_BASE_URL = "https://www.sec.gov/Archives/edgar/data"

    def __init__(
        self,
        user_agent: str | None = None,
        cache_dir: str | Path = "data/raw_private/sec",
        log_path: str | Path = "data/logs/download_log.jsonl",
        rate_limit: float = 2.0,
        timeout: int = 30,
    ) -> None:
        self.user_agent = user_agent or os.getenv("SEC_USER_AGENT")
        if not self.user_agent:
            raise SecEdgarConnectorError(
                "SEC_USER_AGENT is required. Set it in the environment or pass "
                "user_agent='FinSight-Agent/0.1 your.email@example.com'."
            )

        self.cache_dir = Path(cache_dir)
        self.log_path = Path(log_path)
        self.timeout = timeout
        self.min_interval = 1.0 / rate_limit if rate_limit > 0 else 0.0
        self._last_request_ts = 0.0

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.user_agent,
                "Accept-Encoding": "gzip, deflate",
                "Accept": "application/json,text/html,*/*",
            }
        )

    # Live requests from all research threads in this process share one rate gate.
    _live_lock = Lock()
    _last_live_request = 0.0

    def read_public_resource(self, url: str, *, timeout: float, max_bytes: int = 16_000_000) -> bytes:
        """Bounded SEC-only transport for online tools. Don't forward the SEC identity on redirects."""
        parsed = urlsplit(url)
        ordinary = (parsed.netloc in {'data.sec.gov', 'www.sec.gov'}
                    and parsed.path.startswith(('/files/', '/submissions/', '/Archives/edgar/data/')))
        fulltext = parsed.netloc == 'efts.sec.gov' and parsed.path == '/LATEST/search-index'
        fund_registry = (parsed.netloc == 'www.sec.gov' and not (parsed.query or parsed.fragment)
                         and parsed.path == '/data-research/sec-markets-data/investment-company-series-class-information')
        concept = (parsed.netloc == 'data.sec.gov' and not (parsed.query or parsed.fragment)
                   and bool(re.fullmatch(r'/api/xbrl/companyconcept/CIK[0-9]{10}/(?:us-gaap|ifrs-full|dei)/'
                                         r'[A-Za-z][A-Za-z0-9]{0,199}\.json', parsed.path)))
        if parsed.scheme != 'https' or not (ordinary or fulltext or concept or fund_registry):
            raise SecEdgarConnectorError('Untrusted SEC endpoint', reason_code='sec_url_outside_contract')
        with self._live_lock:
            delay = self.min_interval - (time.monotonic() - SecEdgarConnector._last_live_request)
            if delay > 0:
                time.sleep(delay)
            SecEdgarConnector._last_live_request = time.monotonic()
        try:
            with self.session.get(url, timeout=timeout, allow_redirects=False, stream=True) as response:
                if response.status_code != 200:
                    code = f'sec_http_{response.status_code}'
                    raise SecEdgarConnectorError(code, reason_code=code)
                chunks = bytearray()
                for chunk in response.iter_content(65536):
                    chunks.extend(chunk)
                    if len(chunks) > max_bytes:
                        raise SecEdgarConnectorError('SEC resource too large', reason_code='sec_resource_too_large')
                raw = bytes(chunks)
                from sec_agent.research_foundation.research_capture import collect
                collect(url,200,"application/json" if concept else getattr(response,"headers",{}).get("Content-Type",""),raw)
                return raw
        except requests.RequestException as exc:
            raise SecEdgarConnectorError('SEC request unavailable', reason_code='sec_transport_error') from exc

    def get_cik(self, ticker: str) -> str:
        ticker_upper = ticker.upper()
        data = self._get_company_tickers()
        for row in data.values():
            if row.get("ticker", "").upper() == ticker_upper:
                return f"{int(row['cik_str']):010d}"
        raise SecEdgarConnectorError(f"Ticker not found in SEC company tickers: {ticker}")

    def get_company_submissions(self, cik: str) -> dict[str, Any]:
        normalized_cik = self._normalize_cik(cik)
        cache_path = self.cache_dir / "_reference" / "submissions" / f"CIK{normalized_cik}.json"
        if cache_path.exists():
            return self._read_json(cache_path)

        url = self.SUBMISSIONS_URL_TEMPLATE.format(cik=normalized_cik)
        data = self._request_json(url)
        self._write_json(cache_path, data)
        return data

    def find_filing(self, cik: str, form_type: str, year: int) -> dict[str, Any]:
        normalized_cik = self._normalize_cik(cik)
        submissions = self.get_company_submissions(normalized_cik)
        recent = submissions.get("filings", {}).get("recent", {})
        selected_block = recent
        selected_match = self._find_filing_match(
            recent, cik=normalized_cik, form_type=form_type, fiscal_year=year
        )

        if selected_match is None:
            for file_info in submissions.get("filings", {}).get("files", []):
                file_name = file_info.get("name")
                if not file_name:
                    continue
                historical_block = self.get_company_submission_file(
                    normalized_cik, file_name=file_name
                )
                selected_match = self._find_filing_match(
                    historical_block,
                    cik=normalized_cik,
                    form_type=form_type,
                    fiscal_year=year,
                )
                if selected_match is not None:
                    selected_block = historical_block
                    break

        if selected_match is None:
            raise SecEdgarConnectorError(
                f"No {form_type} filing found for CIK {normalized_cik} and fiscal year {year}."
            )

        selected_idx = int(selected_match["idx"])
        accession_number = self._get_recent_value(
            selected_block, "accessionNumber", selected_idx
        )
        primary_document = self._get_recent_value(
            selected_block, "primaryDocument", selected_idx
        )
        filing_url = self._build_filing_url(normalized_cik, accession_number, primary_document)
        report_date = self._get_recent_value(selected_block, "reportDate", selected_idx)
        period = self._filing_period_metadata(
            form_type=form_type,
            report_date=report_date,
            fiscal_period_focus=selected_match.get("document_fiscal_period_focus"),
            fiscal_year_focus=selected_match.get("document_fiscal_year_focus"),
        )
        resolved_fiscal_year = int(period.get("fiscal_year") or year)

        return {
            "ticker": None,
            "company": submissions.get("name"),
            "cik": normalized_cik,
            "form_type": form_type,
            "source_tier": "primary_sec_filing",
            "requested_fiscal_year": year,
            "fiscal_year": resolved_fiscal_year,
            "filing_date": self._get_recent_value(selected_block, "filingDate", selected_idx),
            "report_date": report_date,
            **period,
            "acceptance_datetime": self._get_recent_value(
                selected_block, "acceptanceDateTime", selected_idx
            ),
            "accession_number": accession_number,
            "primary_document": primary_document,
            "document_description": self._get_recent_value(
                selected_block, "primaryDocDescription", selected_idx
            ),
            "filing_url": filing_url,
            "_prefetched_html": selected_match.get("html"),
        }

    def download_filing_html(
        self,
        filing_meta: dict[str, Any],
        ticker: str,
        year: int | None = None,
        category: str | None = None,
        category_slug: str | None = None,
    ) -> dict[str, Any]:
        fiscal_year = int(filing_meta.get("fiscal_year") or year)
        ticker_upper = ticker.upper()
        form_type = filing_meta["form_type"]
        resolved_category = category or "uncategorized"
        resolved_category_slug = self._slugify_category(
            category_slug or resolved_category
        )
        output_dir = (
            self.cache_dir
            / str(fiscal_year)
            / resolved_category_slug
            / ticker_upper
        )
        html_path = output_dir / f"{form_type}.html"
        metadata_path = output_dir / f"{form_type}.metadata.json"

        prefetched_html = str(filing_meta.get("_prefetched_html") or "")
        public_filing_meta = {
            key: value for key, value in filing_meta.items() if not str(key).startswith("_")
        }
        result = {
            **public_filing_meta,
            "ticker": ticker_upper,
            "category": resolved_category,
            "category_slug": resolved_category_slug,
            "cache_layout": "year/category/ticker",
            "local_html_path": str(html_path),
            "local_metadata_path": str(metadata_path),
        }

        if html_path.exists() and metadata_path.exists():
            cached_metadata = self._read_json(metadata_path)
            if self._cached_filing_matches_request(
                cached_metadata, public_filing_meta
            ) and self._cached_html_matches_request(html_path, public_filing_meta):
                result = {**cached_metadata, **result}
                self._apply_document_fiscal_focus(result, html_path)
                self._ensure_40f_annual_package(result, wrapper_html_path=html_path)
                result["cache_status"] = "hit"
                self._write_json(metadata_path, result)
                self._append_log(
                    {
                        "event": "sec_download_cache_hit",
                        "ticker": ticker_upper,
                        "year": fiscal_year,
                        "category_slug": resolved_category_slug,
                        "form_type": form_type,
                        "local_html_path": str(html_path),
                    }
                )
                return result
            self._append_log(
                {
                    "event": "sec_download_cache_stale",
                    "ticker": ticker_upper,
                    "year": fiscal_year,
                    "category_slug": resolved_category_slug,
                    "form_type": form_type,
                    "local_html_path": str(html_path),
                    "cached_accession_number": cached_metadata.get("accession_number"),
                    "requested_accession_number": public_filing_meta.get("accession_number"),
                }
            )

        html = prefetched_html or self._request_text(filing_meta["filing_url"])
        output_dir.mkdir(parents=True, exist_ok=True)
        html_path.write_text(html, encoding="utf-8")

        self._apply_document_fiscal_focus(result, html_path, html=html)
        self._ensure_40f_annual_package(result, wrapper_html_path=html_path, wrapper_html=html)
        result["cache_status"] = "downloaded"
        result["downloaded_at"] = datetime.now(timezone.utc).isoformat()
        self._write_json(metadata_path, result)
        self._append_log(
            {
                "event": "sec_download_success",
                "ticker": ticker_upper,
                "year": fiscal_year,
                "category_slug": resolved_category_slug,
                "form_type": form_type,
                "filing_url": filing_meta["filing_url"],
                "local_html_path": str(html_path),
            }
        )
        return result

    def download_earnings_release_8k(
        self,
        filing_meta: dict[str, Any],
        ticker: str,
        *,
        category: str | None = None,
        category_slug: str | None = None,
    ) -> dict[str, Any]:
        filing_year = int(filing_meta.get("filing_year") or filing_meta.get("fiscal_year"))
        ticker_upper = ticker.upper()
        accession_number = str(filing_meta.get("accession_number") or "")
        accession_safe = accession_number.replace("-", "")
        resolved_category = category or "uncategorized"
        resolved_category_slug = self._slugify_category(category_slug or resolved_category)
        output_dir = self.cache_dir / str(filing_year) / resolved_category_slug / ticker_upper / accession_safe
        primary_document = str(filing_meta.get("primary_document") or "primary.html")
        exhibit_document = str(filing_meta.get("exhibit_document") or "")
        if not exhibit_document:
            raise SecEdgarConnectorError("8-K earnings-release metadata is missing exhibit_document.")
        primary_path = output_dir / primary_document
        exhibit_path = output_dir / exhibit_document
        metadata_path = output_dir / "metadata.json"

        public_filing_meta = {
            key: value for key, value in filing_meta.items() if not str(key).startswith("_")
        }
        result = {
            **public_filing_meta,
            "ticker": ticker_upper,
            "category": resolved_category,
            "category_slug": resolved_category_slug,
            "cache_layout": "filing_year/category/ticker/accession",
            "local_primary_path": str(primary_path),
            "local_exhibit_path": str(exhibit_path),
            "local_html_path": str(exhibit_path),
            "local_metadata_path": str(metadata_path),
        }

        if primary_path.exists() and exhibit_path.exists() and metadata_path.exists():
            cached_metadata = self._read_json(metadata_path)
            if self._cached_earnings_release_matches_request(cached_metadata, public_filing_meta):
                result = {**cached_metadata, **result, "cache_status": "hit"}
                self._write_json(metadata_path, result)
                self._append_log(
                    {
                        "event": "sec_8k_earnings_cache_hit",
                        "ticker": ticker_upper,
                        "year": filing_year,
                        "category_slug": resolved_category_slug,
                        "accession_number": accession_number,
                        "local_exhibit_path": str(exhibit_path),
                    }
                )
                return result

        primary_html = str(filing_meta.get("_prefetched_primary_html") or "") or self._request_text(str(filing_meta["filing_url"]))
        exhibit_html = str(filing_meta.get("_prefetched_exhibit_html") or "") or self._request_text(str(filing_meta["exhibit_url"]))
        output_dir.mkdir(parents=True, exist_ok=True)
        primary_path.write_text(primary_html, encoding="utf-8")
        exhibit_path.write_text(exhibit_html, encoding="utf-8")

        result["cache_status"] = "downloaded"
        result["downloaded_at"] = datetime.now(timezone.utc).isoformat()
        self._write_json(metadata_path, result)
        self._append_log(
            {
                "event": "sec_8k_earnings_download_success",
                "ticker": ticker_upper,
                "year": filing_year,
                "category_slug": resolved_category_slug,
                "accession_number": accession_number,
                "exhibit_url": filing_meta.get("exhibit_url"),
                "local_exhibit_path": str(exhibit_path),
            }
        )
        return result

    def fetch_filing(
        self,
        ticker: str,
        form_type: str = "10-K",
        year: int = 2024,
        category: str | None = None,
        category_slug: str | None = None,
    ) -> dict[str, Any]:
        cik = self.get_cik(ticker)
        filing_meta = self.find_filing(cik=cik, form_type=form_type, year=year)
        return self.download_filing_html(
            filing_meta,
            ticker=ticker,
            year=year,
            category=category,
            category_slug=category_slug,
        )

    def fetch_earnings_release_8k(
        self,
        ticker: str,
        year: int,
        *,
        after_date: str | None = None,
        category: str | None = None,
        category_slug: str | None = None,
    ) -> dict[str, Any]:
        cik = self.get_cik(ticker)
        filing_meta = self.find_earnings_release_8k(cik=cik, year=year, after_date=after_date)
        return self.download_earnings_release_8k(
            filing_meta,
            ticker=ticker,
            category=category,
            category_slug=category_slug,
        )


    def find_earnings_release_8k(
        self,
        cik: str,
        year: int,
        *,
        after_date: str | None = None,
    ) -> dict[str, Any]:
        """Find an earnings-related 8-K and its selected Ex-99.1 release exhibit."""
        normalized_cik = self._normalize_cik(cik)
        submissions = self.get_company_submissions(normalized_cik)
        recent = submissions.get("filings", {}).get("recent", {})
        diagnostics = self._new_earnings_release_8k_diagnostics(
            cik=normalized_cik,
            year=year,
            after_date=after_date,
        )
        selected_block = recent
        selected_match = self._find_earnings_release_8k_match(
            recent,
            cik=normalized_cik,
            year=year,
            after_date=after_date,
            diagnostics=diagnostics,
        )

        if selected_match is None:
            for file_info in submissions.get("filings", {}).get("files", []):
                file_name = file_info.get("name")
                if not file_name:
                    continue
                historical_block = self.get_company_submission_file(
                    normalized_cik, file_name=file_name
                )
                selected_match = self._find_earnings_release_8k_match(
                    historical_block,
                    cik=normalized_cik,
                    year=year,
                    after_date=after_date,
                    diagnostics=diagnostics,
                )
                if selected_match is not None:
                    selected_block = historical_block
                    break

        if selected_match is None:
            reason_code = self._earnings_release_8k_missing_reason(diagnostics)
            diagnostics["reason_code"] = reason_code
            self._append_log(
                {
                    "event": "sec_8k_earnings_missing",
                    "cik": normalized_cik,
                    "year": year,
                    "reason_code": reason_code,
                    "diagnostics": diagnostics,
                }
            )
            raise SecEdgarConnectorError(
                f"No earnings-release 8-K exhibit found for CIK {normalized_cik} and filing year {year} "
                f"(reason_code={reason_code}).",
                reason_code=reason_code,
                diagnostics=diagnostics,
            )

        selected_idx = int(selected_match["idx"])
        accession_number = self._get_recent_value(selected_block, "accessionNumber", selected_idx)
        primary_document = self._get_recent_value(selected_block, "primaryDocument", selected_idx)
        filing_url = self._build_filing_url(normalized_cik, accession_number, primary_document)
        filing_date = self._get_recent_value(selected_block, "filingDate", selected_idx)
        report_date = self._get_recent_value(selected_block, "reportDate", selected_idx)
        exhibit = selected_match["exhibit"]
        exhibit_document = str(exhibit.get("name") or "")
        exhibit_url = self._build_filing_url(normalized_cik, accession_number, exhibit_document)
        return {
            "ticker": None,
            "company": submissions.get("name"),
            "cik": normalized_cik,
            "form_type": "8-K",
            "source_type": "8-K",
            "source_tier": "company_authored_unaudited_sec_filing",
            "source_policy": "SEC_PRIMARY_MIXED_WITH_8K_EARNINGS",
            "requested_year": year,
            "filing_year": year,
            "fiscal_year": year,
            "fiscal_year_source": "filing_year",
            "filing_date": filing_date,
            "report_date": report_date,
            "period_end": report_date or filing_date,
            "period_type": "current_report",
            "duration_months": None,
            "fiscal_period": None,
            "fiscal_period_source": "not_applicable",
            "publication_date": filing_date,
            "acceptance_datetime": self._get_recent_value(selected_block, "acceptanceDateTime", selected_idx),
            "accession_number": accession_number,
            "primary_document": primary_document,
            "document_description": self._get_recent_value(selected_block, "primaryDocDescription", selected_idx),
            "filing_items": self._get_recent_value(selected_block, "items", selected_idx),
            "filing_url": filing_url,
            "filing_detail_url": self._build_filing_detail_index_url(normalized_cik, accession_number),
            "exhibit_document": exhibit_document,
            "exhibit_type": exhibit.get("exhibit_type"),
            "exhibit_description": exhibit.get("description"),
            "exhibit_sequence": exhibit.get("sequence"),
            "exhibit_url": exhibit_url,
            "earnings_release_candidate_reason": exhibit.get("candidate_reason"),
            "_prefetched_primary_html": selected_match.get("primary_html"),
        }

    def _get_company_tickers(self) -> dict[str, Any]:
        cache_path = self.cache_dir / "_reference" / "company_tickers.json"
        if cache_path.exists():
            return self._read_json(cache_path)

        data = self._request_json(self.COMPANY_TICKERS_URL)
        self._write_json(cache_path, data)
        return data

    def get_company_submission_file(
        self, cik: str, file_name: str
    ) -> dict[str, Any]:
        normalized_cik = self._normalize_cik(cik)
        cache_path = self.cache_dir / "_reference" / "submissions" / file_name
        if cache_path.exists():
            return self._read_json(cache_path)

        url = self.SUBMISSIONS_FILE_URL_TEMPLATE.format(file_name=file_name)
        data = self._request_json(url)
        self._write_json(cache_path, data)
        self._append_log(
            {
                "event": "sec_submission_file_cached",
                "cik": normalized_cik,
                "file_name": file_name,
            }
        )
        return data

    def get_filing_detail_index(self, cik: str, accession_number: str) -> dict[str, Any]:
        normalized_cik = self._normalize_cik(cik)
        accession_no_dashes = str(accession_number or "").replace("-", "")
        cache_path = self.cache_dir / "_reference" / "filing_details" / f"{normalized_cik}_{accession_no_dashes}.json"
        if cache_path.exists():
            return self._read_json(cache_path)

        url = self._build_filing_detail_index_url(normalized_cik, accession_number)
        data = self._request_json(url)
        self._write_json(cache_path, data)
        self._append_log(
            {
                "event": "sec_filing_detail_index_cached",
                "cik": normalized_cik,
                "accession_number": accession_number,
            }
        )
        return data

    def _find_filing_match(
        self,
        filing_block: dict[str, list[Any]],
        cik: str,
        form_type: str,
        fiscal_year: int,
    ) -> dict[str, Any] | None:
        forms = filing_block.get("form", [])
        fallback_match: dict[str, Any] | None = None
        for idx, form in enumerate(forms):
            if form != form_type:
                continue
            report_date = self._get_recent_value(filing_block, "reportDate", idx)
            filing_date = self._get_recent_value(filing_block, "filingDate", idx)
            date_matches = report_date.startswith(str(fiscal_year)) or filing_date.startswith(str(fiscal_year))
            if not self._should_probe_document_fiscal_focus(
                report_date=report_date,
                filing_date=filing_date,
                fiscal_year=fiscal_year,
            ):
                continue
            accession_number = self._get_recent_value(filing_block, "accessionNumber", idx)
            primary_document = self._get_recent_value(filing_block, "primaryDocument", idx)
            if not accession_number or not primary_document:
                continue
            filing_url = self._build_filing_url(cik, accession_number, primary_document)
            html = self._request_text(filing_url)
            document_fiscal_year = self._document_fiscal_year_focus_from_html(html)
            document_fiscal_period = self._document_fiscal_period_focus_from_html(html)
            period = self._filing_period_metadata(
                form_type=form_type,
                report_date=report_date,
                fiscal_period_focus=document_fiscal_period,
                fiscal_year_focus=document_fiscal_year,
            )
            if period.get("fiscal_year") == fiscal_year:
                return {
                    "idx": idx,
                    "html": html,
                    "document_fiscal_year_focus": document_fiscal_year,
                    "document_fiscal_period_focus": document_fiscal_period,
                }
            if document_fiscal_year is None and date_matches and fallback_match is None:
                fallback_match = {
                    "idx": idx,
                    "html": html,
                    "document_fiscal_period_focus": document_fiscal_period,
                }
                continue
            continue

        if fallback_match is not None:
            return fallback_match
        return None

    def _find_earnings_release_8k_match(
        self,
        filing_block: dict[str, list[Any]],
        cik: str,
        year: int,
        after_date: str | None = None,
        diagnostics: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        forms = filing_block.get("form", [])
        for idx, form in enumerate(forms):
            if str(form or "").upper().strip() != "8-K":
                continue
            self._increment_diagnostic(diagnostics, "eight_k_rows_seen")
            filing_date = self._get_recent_value(filing_block, "filingDate", idx)
            if not filing_date.startswith(str(year)):
                continue
            self._increment_diagnostic(diagnostics, "eight_k_rows_in_year")
            if after_date and filing_date and filing_date <= after_date:
                self._increment_diagnostic(diagnostics, "eight_k_rows_filtered_by_after_date")
                continue
            accession_number = self._get_recent_value(filing_block, "accessionNumber", idx)
            primary_document = self._get_recent_value(filing_block, "primaryDocument", idx)
            if not accession_number or not primary_document:
                self._increment_diagnostic(diagnostics, "eight_k_rows_missing_accession_or_primary_document")
                continue
            filing_items = self._get_recent_value(filing_block, "items", idx)
            if not self._filing_items_include_earnings_release(filing_items):
                self._increment_diagnostic(diagnostics, "eight_k_rows_without_item_2_02")
                continue
            self._increment_diagnostic(diagnostics, "item_2_02_8k_rows")
            self._append_diagnostic_sample(
                diagnostics,
                "item_2_02_accession_samples",
                {
                    "accession_number": accession_number,
                    "filing_date": filing_date,
                    "items": filing_items,
                },
            )
            primary_url = self._build_filing_url(cik, accession_number, primary_document)
            primary_html = self._request_text(primary_url)
            detail_index = self.get_filing_detail_index(cik, accession_number)
            exhibit = self._select_earnings_release_exhibit(
                detail_index,
                primary_html=primary_html,
                filing_items=filing_items,
                diagnostics=diagnostics,
            )
            if exhibit:
                return {
                    "idx": idx,
                    "primary_html": primary_html,
                    "exhibit": exhibit,
                }
            self._increment_diagnostic(diagnostics, "item_2_02_8k_rows_without_selected_exhibit")
        return None

    @staticmethod
    def _new_earnings_release_8k_diagnostics(
        *,
        cik: str,
        year: int,
        after_date: str | None,
    ) -> dict[str, Any]:
        return {
            "schema_version": "sec_8k_earnings_discovery_diagnostics_v0.1",
            "cik": cik,
            "filing_year": int(year),
            "after_date": after_date,
            "eight_k_rows_seen": 0,
            "eight_k_rows_in_year": 0,
            "eight_k_rows_filtered_by_after_date": 0,
            "eight_k_rows_missing_accession_or_primary_document": 0,
            "eight_k_rows_without_item_2_02": 0,
            "item_2_02_8k_rows": 0,
            "item_2_02_8k_rows_without_selected_exhibit": 0,
            "filing_detail_item_count": 0,
            "ex_99_item_count": 0,
            "non_earnings_exhibit_count": 0,
            "low_score_exhibit_count": 0,
            "selected_exhibit_candidate_count": 0,
            "item_2_02_accession_samples": [],
        }

    @staticmethod
    def _increment_diagnostic(diagnostics: dict[str, Any] | None, key: str, amount: int = 1) -> None:
        if diagnostics is None:
            return
        diagnostics[key] = int(diagnostics.get(key) or 0) + amount

    @staticmethod
    def _append_diagnostic_sample(
        diagnostics: dict[str, Any] | None,
        key: str,
        value: dict[str, Any],
        *,
        limit: int = 5,
    ) -> None:
        if diagnostics is None:
            return
        samples = diagnostics.setdefault(key, [])
        if isinstance(samples, list) and len(samples) < limit:
            samples.append(value)

    @staticmethod
    def _earnings_release_8k_missing_reason(diagnostics: dict[str, Any]) -> str:
        if int(diagnostics.get("eight_k_rows_in_year") or 0) == 0:
            if int(diagnostics.get("eight_k_rows_seen") or 0) == 0:
                return "no_8k_filings_available"
            return "no_8k_for_filing_year"
        if int(diagnostics.get("item_2_02_8k_rows") or 0) == 0:
            return "no_item_2_02_8k_for_filing_year"
        if int(diagnostics.get("selected_exhibit_candidate_count") or 0) == 0:
            return "no_earnings_release_exhibit_for_item_2_02_8k"
        return "earnings_release_8k_not_selected"

    @staticmethod
    def _should_probe_document_fiscal_focus(
        report_date: str | None,
        filing_date: str | None,
        fiscal_year: int,
    ) -> bool:
        date_years = {
            year
            for year in (
                SecEdgarConnector._date_year(report_date),
                SecEdgarConnector._date_year(filing_date),
            )
            if year is not None
        }
        if not date_years:
            return True
        return bool(date_years & {fiscal_year - 1, fiscal_year, fiscal_year + 1})

    def _request_json(self, url: str) -> dict[str, Any]:
        response = self._request(url)
        return response.json()

    def _request_text(self, url: str) -> str:
        response = self._request(url)
        return response.text

    def _request(self, url: str) -> requests.Response:
        last_error: Exception | None = None
        for attempt in range(1, 4):
            self._rate_limit()
            try:
                response = self.session.get(url, timeout=self.timeout)
            except requests.RequestException as exc:
                last_error = exc
                if attempt < 3:
                    time.sleep(min(2.0 * attempt, 5.0))
                    continue
                raise SecEdgarConnectorError(f"SEC request failed after retries: {url}; {exc}") from exc
            if response.status_code >= 500 and attempt < 3:
                last_error = SecEdgarConnectorError(f"SEC request failed with status {response.status_code}: {url}")
                time.sleep(min(2.0 * attempt, 5.0))
                continue
            if response.status_code >= 400:
                raise SecEdgarConnectorError(
                    f"SEC request failed with status {response.status_code}: {url}"
                )
            return response
        raise SecEdgarConnectorError(f"SEC request failed after retries: {url}; {last_error}")

    def _rate_limit(self) -> None:
        elapsed = time.monotonic() - self._last_request_ts
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        self._last_request_ts = time.monotonic()

    def _append_log(self, record: dict[str, Any]) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **record,
        }
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False))
            f.write("\n")

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any]:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)

    @staticmethod
    def _write_json(path: Path, data: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")

    @staticmethod
    def _cached_filing_matches_request(
        cached_metadata: dict[str, Any],
        requested_metadata: dict[str, Any],
    ) -> bool:
        comparable_fields = ("accession_number", "primary_document", "filing_url")
        matched_any = False
        for field in comparable_fields:
            requested_value = str(requested_metadata.get(field) or "").strip()
            cached_value = str(cached_metadata.get(field) or "").strip()
            if not requested_value:
                continue
            if not cached_value:
                return False
            matched_any = True
            if cached_value != requested_value:
                return False
        return matched_any

    @staticmethod
    def _cached_earnings_release_matches_request(
        cached_metadata: dict[str, Any],
        requested_metadata: dict[str, Any],
    ) -> bool:
        comparable_fields = ("accession_number", "primary_document", "exhibit_document", "exhibit_url")
        for field in comparable_fields:
            requested_value = str(requested_metadata.get(field) or "").strip()
            cached_value = str(cached_metadata.get(field) or "").strip()
            if requested_value and cached_value != requested_value:
                return False
        return bool(str(requested_metadata.get("accession_number") or "").strip())

    @classmethod
    def _cached_html_matches_request(
        cls,
        html_path: Path,
        requested_metadata: dict[str, Any],
    ) -> bool:
        form_type = str(requested_metadata.get("form_type") or "").upper().strip()
        if form_type not in {"10-K", "10-Q"}:
            return True

        text = html_path.read_text(encoding="utf-8", errors="ignore")
        document_year = cls._document_fiscal_year_focus_from_html(text)
        requested_year = cls._normalize_document_fiscal_year_focus(
            requested_metadata.get("document_fiscal_year_focus")
            or requested_metadata.get("fiscal_year")
        )
        if requested_year is not None and document_year != requested_year:
            return False

        if form_type != "10-Q":
            return True
        requested_period = cls._normalize_document_fiscal_period_focus(
            requested_metadata.get("document_fiscal_period_focus")
            or requested_metadata.get("fiscal_period")
        )
        if requested_period is None:
            return True
        document_period = cls._document_fiscal_period_focus_from_html(text)
        return document_period == requested_period

    @staticmethod
    def _get_recent_value(recent: dict[str, list[Any]], key: str, idx: int) -> str:
        values = recent.get(key, [])
        if idx >= len(values) or values[idx] is None:
            return ""
        return str(values[idx])

    @classmethod
    def _select_earnings_release_exhibit(
        cls,
        filing_detail_index: dict[str, Any],
        *,
        primary_html: str = "",
        filing_items: str = "",
        diagnostics: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        descriptions = cls._exhibit_descriptions_from_primary_html(primary_html)
        candidates: list[tuple[int, dict[str, Any]]] = []
        has_earnings_item = cls._filing_items_include_earnings_release(filing_items)
        detail_items = cls._filing_detail_items(filing_detail_index)
        cls._increment_diagnostic(diagnostics, "filing_detail_item_count", len(detail_items))
        for sequence, item in enumerate(detail_items, start=1):
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            description = descriptions.get(name.lower(), "")
            exhibit_type = cls._infer_exhibit_type(name, description)
            if exhibit_type not in {"EX-99.1", "EX-99.01", "EX-99"}:
                continue
            cls._increment_diagnostic(diagnostics, "ex_99_item_count")
            description_text = description or str(item.get("description") or "")
            if cls._looks_like_non_earnings_exhibit(description_text):
                cls._increment_diagnostic(diagnostics, "non_earnings_exhibit_count")
                continue
            score = 0
            reason = []
            if exhibit_type in {"EX-99.1", "EX-99.01"}:
                score += 4
                reason.append("exhibit_99_1")
            elif exhibit_type == "EX-99":
                score += 2
                reason.append("exhibit_99")
            if cls._looks_like_earnings_release_text(description_text):
                score += 5
                reason.append("earnings_description")
            if cls._looks_like_earnings_release_text(name):
                score += 2
                reason.append("earnings_filename")
            if has_earnings_item:
                score += 1
                reason.append("8k_item_2_02_or_9_01")
            if score < 5:
                cls._increment_diagnostic(diagnostics, "low_score_exhibit_count")
                continue
            cls._increment_diagnostic(diagnostics, "selected_exhibit_candidate_count")
            candidates.append(
                (
                    score,
                    {
                        **item,
                        "name": name,
                        "sequence": item.get("sequence") or sequence,
                        "exhibit_type": exhibit_type,
                        "description": description_text,
                        "candidate_reason": ",".join(reason),
                    },
                )
            )
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]

    @classmethod
    def _select_40f_annual_package_documents(
        cls,
        filing_detail_index: dict[str, Any],
        primary_html: str = "",
    ) -> list[dict[str, Any]]:
        descriptions = cls._exhibit_descriptions_from_primary_html(primary_html)
        best_by_role: dict[str, tuple[int, dict[str, Any]]] = {}
        for sequence, item in enumerate(cls._filing_detail_items(filing_detail_index), start=1):
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            description = descriptions.get(name.lower()) or str(item.get("description") or "")
            role_score = cls._classify_40f_annual_package_document(name, description)
            if role_score is None:
                continue
            role, score, reason = role_score
            current = best_by_role.get(role)
            payload = {
                **item,
                "name": name,
                "sequence": item.get("sequence") or sequence,
                "annual_package_role": role,
                "description": description,
                "candidate_reason": reason,
            }
            if current is None or score > current[0]:
                best_by_role[role] = (score, payload)
        role_order = ("annual_information_form", "financial_statements", "mda", "annual_report")
        return [best_by_role[role][1] for role in role_order if role in best_by_role]

    @staticmethod
    def _classify_40f_annual_package_document(
        name: str,
        description: str,
    ) -> tuple[str, int, str] | None:
        text = f"{name} {description}".lower()
        compact = re.sub(r"[^a-z0-9]+", "", text)
        negative_terms = (
            "certification",
            "consent",
            "code of conduct",
            "accountant fees",
            "interactive data",
            "xbrl",
            "mine safety",
            "reimbursement policy",
            "recoupment policy",
        )
        if any(term in text for term in negative_terms):
            return None
        exhibit_number = SecEdgarConnector._infer_exhibit_number_from_name(name)
        if "annual information form" in text or "annualinformationform" in compact or "aif" in compact:
            return ("annual_information_form", 100, "annual_information_form")
        if (
            "management's discussion and analysis" in text
            or "management discussion and analysis" in text
            or "managements discussion and analysis" in text
            or "md&a" in text
            or "mda" in compact
        ):
            return ("mda", 90, "management_discussion_and_analysis")
        if (
            "audited financial statements" in text
            or "consolidated financial statements" in text
            or "financial statements" in text
            or "auditor" in text
        ):
            return ("financial_statements", 85, "financial_statements")
        if exhibit_number == "99.1":
            return ("annual_information_form", 65, "canadian_40f_exhibit_99_1")
        if exhibit_number == "99.2":
            return ("financial_statements", 64, "canadian_40f_exhibit_99_2")
        if exhibit_number == "99.3":
            return ("mda", 63, "canadian_40f_exhibit_99_3")
        if "annual report" in text and "form 40-f" not in text:
            return ("annual_report", 70, "annual_report")
        return None

    @staticmethod
    def _infer_exhibit_number_from_name(name: str) -> str | None:
        lowered = str(name or "").lower()
        match = re.search(r"(?:dex|ex|xexx)99([1-9])(?:[^0-9]|$)", lowered)
        if not match:
            return None
        return f"99.{match.group(1)}"

    @staticmethod
    def _filing_detail_items(filing_detail_index: dict[str, Any]) -> list[dict[str, Any]]:
        directory = filing_detail_index.get("directory") if isinstance(filing_detail_index.get("directory"), dict) else {}
        items = directory.get("item") if isinstance(directory.get("item"), list) else []
        return [item for item in items if isinstance(item, dict)]

    @staticmethod
    def _filing_items_include_earnings_release(value: str | None) -> bool:
        normalized = re.sub(r"\s+", "", str(value or "").lower())
        return "2.02" in normalized or "item2.02" in normalized

    @classmethod
    def _exhibit_descriptions_from_primary_html(cls, html: str) -> dict[str, str]:
        descriptions: dict[str, str] = {}
        for row in re.findall(r"<tr\b.*?</tr>", html or "", flags=re.I | re.S):
            names = set(
                re.split(r"[\\/]", href.strip())[-1].lower()
                for href in re.findall(r"href=[\"']([^\"']+\.(?:htm|html|txt|pdf))[\"']", row, flags=re.I)
            )
            names.update(
                name.lower()
                for name in re.findall(r"\b[\w.-]+\.(?:htm|html|txt|pdf)\b", row, flags=re.I)
            )
            if not names:
                continue
            text = cls._html_to_text(row)
            for name in names:
                descriptions.setdefault(name, text)
        return descriptions

    @staticmethod
    def _html_to_text(value: str) -> str:
        text = re.sub(r"<[^>]+>", " ", value or "")
        text = html_lib.unescape(text)
        return re.sub(r"\s+", " ", text).strip()

    @staticmethod
    def _infer_exhibit_type(name: str, description: str = "") -> str | None:
        text = f"{name} {description}".upper()
        compact = re.sub(r"[^A-Z0-9]+", "", text)
        normalized_text = re.sub(r"\s+", " ", text)
        if (
            re.search(r"EX[-_\s]?99(?:\.|-|_)?0?1\b", text)
            or "EX991" in compact
            or "EX9901" in compact
            or "EXHIBIT991" in compact
            or "EXHIBIT9901" in compact
        ):
            return "EX-99.1"
        if re.search(r"(?:^|[\s>;:|])99(?:\.|-|_)?0?1(?:[\s<;:|]|$)", normalized_text):
            return "EX-99.1"
        if re.search(r"EX[-_\s]?99\b", text) or "EX99" in compact:
            return "EX-99"
        if re.search(r"(?:^|[\s>;:|])99(?:[\s<;:|]|$)", normalized_text):
            return "EX-99"
        if SecEdgarConnector._looks_like_earnings_release_text(f"{name} {description}"):
            return "EX-99"
        return None

    @staticmethod
    def _looks_like_earnings_release_text(value: str) -> bool:
        lowered = str(value or "").lower()
        terms = (
            "earnings",
            "financial results",
            "results of operations",
            "quarterly results",
            "reports results",
            "announces results",
            "news release",
            "press release",
            "shareholder letter",
        )
        return any(term in lowered for term in terms)

    @staticmethod
    def _looks_like_non_earnings_exhibit(value: str) -> bool:
        lowered = str(value or "").lower()
        negative_terms = (
            "investor presentation",
            "presentation",
            "slide",
            "transcript",
            "webcast",
            "conference call transcript",
        )
        return any(term in lowered for term in negative_terms)

    @staticmethod
    def _filing_period_metadata(
        form_type: str,
        report_date: str | None,
        fiscal_period_focus: str | None = None,
        fiscal_year_focus: int | str | None = None,
    ) -> dict[str, Any]:
        normalized_form = str(form_type or "").upper().strip()
        period_end = str(report_date or "").strip() or None
        document_period = SecEdgarConnector._normalize_document_fiscal_period_focus(fiscal_period_focus)
        document_year = SecEdgarConnector._normalize_document_fiscal_year_focus(fiscal_year_focus)
        report_year = SecEdgarConnector._date_year(report_date)
        fiscal_year_fields: dict[str, Any] = {}
        if document_year is not None:
            fiscal_year_fields = {
                "fiscal_year": document_year,
                "fiscal_year_source": "document_fiscal_year_focus",
                "document_fiscal_year_focus": document_year,
            }
        if normalized_form in {"10-K", "20-F", "40-F"}:
            if SecEdgarConnector._annual_document_year_conflicts_with_report_date(
                document_year, report_date
            ) and normalized_form == "10-K":
                fiscal_year_fields = {
                    "fiscal_year": report_year,
                    "fiscal_year_source": "annual_report_date_over_document_fiscal_year_focus",
                    "document_fiscal_year_focus": document_year,
                }
            return {
                **fiscal_year_fields,
                "period_end": period_end,
                "period_type": "annual",
                "duration_months": 12,
                "fiscal_period": "FY",
                "fiscal_period_source": "form_type",
            }
        if normalized_form == "10-Q":
            if document_period:
                return {
                    **fiscal_year_fields,
                    "period_end": period_end,
                    "period_type": "quarterly",
                    "duration_months": 3,
                    "fiscal_period": document_period,
                    "fiscal_period_source": "document_fiscal_period_focus",
                    "document_fiscal_period_focus": document_period,
                }
            return {
                **fiscal_year_fields,
                "period_end": period_end,
                "period_type": "quarterly",
                "duration_months": 3,
                "fiscal_period": SecEdgarConnector._calendar_quarter(period_end),
                "fiscal_period_source": "calendar_quarter_from_period_end",
            }
        return {
            **fiscal_year_fields,
            "period_end": period_end,
            "period_type": None,
            "duration_months": None,
            "fiscal_period": None,
            "fiscal_period_source": "unknown",
        }

    @classmethod
    def _apply_document_fiscal_focus(
        cls,
        metadata: dict[str, Any],
        html_path: Path,
        html: str | None = None,
    ) -> None:
        if str(metadata.get("form_type") or "").upper().strip() not in {"10-K", "10-Q", "20-F", "40-F"}:
            return
        text = html if html is not None else html_path.read_text(encoding="utf-8", errors="ignore")
        document_year = cls._document_fiscal_year_focus_from_html(text)
        document_period = cls._document_fiscal_period_focus_from_html(text)
        if not document_year and not document_period:
            return
        metadata.update(
            cls._filing_period_metadata(
                form_type=str(metadata.get("form_type") or ""),
                report_date=metadata.get("report_date") or metadata.get("period_end"),
                fiscal_period_focus=document_period,
                fiscal_year_focus=document_year,
            )
        )

    def _ensure_40f_annual_package(
        self,
        metadata: dict[str, Any],
        *,
        wrapper_html_path: Path,
        wrapper_html: str | None = None,
    ) -> None:
        if str(metadata.get("form_type") or "").upper().strip() != "40-F":
            return
        package_path = wrapper_html_path.with_name("40-F.annual_package.html")
        existing_documents = metadata.get("annual_package_documents")
        if package_path.exists() and existing_documents:
            metadata["local_primary_path"] = str(wrapper_html_path)
            metadata["local_annual_package_path"] = str(package_path)
            metadata["local_html_path"] = str(package_path)
            metadata.setdefault("annual_package_status", "materialized")
            return

        cik = str(metadata.get("cik") or "").strip()
        accession_number = str(metadata.get("accession_number") or "").strip()
        if not cik or not accession_number:
            metadata["annual_package_status"] = "skipped_missing_cik_or_accession"
            return

        primary_html = wrapper_html if wrapper_html is not None else wrapper_html_path.read_text(encoding="utf-8", errors="ignore")
        try:
            detail_index = self.get_filing_detail_index(cik, accession_number)
        except SecEdgarConnectorError as exc:
            metadata["annual_package_status"] = "detail_index_failed"
            metadata["annual_package_error"] = str(exc)
            return

        selected_documents = self._select_40f_annual_package_documents(
            detail_index,
            primary_html=primary_html,
        )
        if not selected_documents:
            metadata["annual_package_status"] = "no_selected_annual_exhibits"
            return

        exhibit_dir = wrapper_html_path.with_name("40-F.exhibits")
        exhibit_dir.mkdir(parents=True, exist_ok=True)
        package_documents: list[dict[str, Any]] = []
        package_parts = [
            "<!doctype html><html><head><meta charset=\"utf-8\"><title>40-F annual package</title></head><body>",
            "<h1>FIN 40-F Annual Package</h1>",
            f"<section data-fin-40f-role=\"wrapper\"><h2>Form 40-F Wrapper</h2>{primary_html}</section>",
        ]
        for document in selected_documents:
            name = str(document.get("name") or "")
            if not name:
                continue
            exhibit_url = self._build_filing_url(cik, accession_number, name)
            local_path = exhibit_dir / name
            if local_path.exists():
                exhibit_html = local_path.read_text(encoding="utf-8", errors="ignore")
            else:
                exhibit_html = self._request_text(exhibit_url)
                local_path.write_text(exhibit_html, encoding="utf-8")
            role = str(document.get("annual_package_role") or "annual_report")
            description = html_lib.escape(str(document.get("description") or name))
            package_documents.append(
                {
                    "name": name,
                    "role": role,
                    "description": document.get("description"),
                    "sequence": document.get("sequence"),
                    "candidate_reason": document.get("candidate_reason"),
                    "url": exhibit_url,
                    "local_path": str(local_path),
                }
            )
            package_parts.append(
                f"<section data-fin-40f-role=\"{html_lib.escape(role)}\">"
                f"<h2>FIN 40-F {html_lib.escape(role.replace('_', ' ').title())}</h2>"
                f"<p>{description}</p>{exhibit_html}</section>"
            )
        package_parts.append("</body></html>")
        package_path.write_text("\n".join(package_parts), encoding="utf-8")
        metadata["local_primary_path"] = str(wrapper_html_path)
        metadata["local_annual_package_path"] = str(package_path)
        metadata["local_html_path"] = str(package_path)
        metadata["annual_package_status"] = "materialized"
        metadata["annual_package_documents"] = package_documents

    @staticmethod
    def _document_fiscal_year_focus_from_html(html: str) -> int | None:
        value = SecEdgarConnector._ixbrl_document_focus_value(html, "DocumentFiscalYearFocus")
        return SecEdgarConnector._normalize_document_fiscal_year_focus(value)

    @staticmethod
    def _document_fiscal_period_focus_from_html(html: str) -> str | None:
        value = SecEdgarConnector._ixbrl_document_focus_value(html, "DocumentFiscalPeriodFocus")
        if value:
            return SecEdgarConnector._normalize_document_fiscal_period_focus(value)

        # Preserve compatibility with older local fixtures that omit the ix: tag prefix.
        match = re.search(
            r"DocumentFiscalPeriodFocus\b[^>]*>\s*(FY|Q[1-4])\s*<",
            html or "",
            flags=re.I,
        )
        if not match:
            return None
        return SecEdgarConnector._normalize_document_fiscal_period_focus(match.group(1))

    @staticmethod
    def _normalize_document_fiscal_period_focus(value: str | None) -> str | None:
        normalized = str(value or "").upper().strip()
        return normalized if normalized in {"FY", "Q1", "Q2", "Q3", "Q4"} else None

    @staticmethod
    def _ixbrl_document_focus_value(html: str, focus_name: str) -> str | None:
        pattern = (
            rf"<ix:nonNumeric\b[^>]*\bname=[\"'][^\"']*{re.escape(focus_name)}[\"'][^>]*>"
            r"(?P<body>.*?)</ix:nonNumeric>"
        )
        match = re.search(pattern, html or "", flags=re.I | re.S)
        if not match:
            return None
        text = re.sub(r"<[^>]+>", " ", match.group("body"))
        text = re.sub(r"\s+", " ", text).strip()
        return text or None

    @staticmethod
    def _normalize_document_fiscal_year_focus(value: int | str | None) -> int | None:
        if value is None:
            return None
        match = re.search(r"(20\d{2}|19\d{2})", str(value))
        if not match:
            return None
        return int(match.group(1))

    @staticmethod
    def _annual_document_year_conflicts_with_report_date(
        document_year: int | None,
        report_date: str | None,
    ) -> bool:
        report_year = SecEdgarConnector._date_year(report_date)
        report_month = SecEdgarConnector._date_month(report_date)
        if document_year is None or report_year is None:
            return False
        if document_year == report_year:
            return False
        if report_month in {1, 2} and document_year == report_year - 1:
            return False
        return True

    @staticmethod
    def _date_year(value: str | None) -> int | None:
        text = str(value or "")
        if len(text) < 4:
            return None
        try:
            return int(text[:4])
        except ValueError:
            return None

    @staticmethod
    def _date_month(value: str | None) -> int | None:
        text = str(value or "")
        if len(text) < 7:
            return None
        try:
            month = int(text[5:7])
        except ValueError:
            return None
        return month if 1 <= month <= 12 else None

    @staticmethod
    def _calendar_quarter(period_end: str | None) -> str | None:
        if not period_end or len(period_end) < 7:
            return None
        try:
            month = int(period_end[5:7])
        except ValueError:
            return None
        if month < 1 or month > 12:
            return None
        return f"Q{((month - 1) // 3) + 1}"

    @staticmethod
    def _normalize_cik(cik: str | int) -> str:
        return f"{int(cik):010d}"

    @staticmethod
    def _slugify_category(category: str) -> str:
        slug = category.strip().lower()
        slug = slug.replace("&", "and")
        slug = re.sub(r"[^a-z0-9-]+", "_", slug)
        slug = re.sub(r"_+", "_", slug).strip("_")
        return slug or "uncategorized"

    @classmethod
    def _build_filing_url(
        cls, cik: str, accession_number: str, primary_document: str
    ) -> str:
        cik_no_leading_zero = str(int(cik))
        accession_no_dashes = accession_number.replace("-", "")
        return (
            f"{cls.ARCHIVES_BASE_URL}/{cik_no_leading_zero}/"
            f"{accession_no_dashes}/{primary_document}"
        )

    @classmethod
    def _build_filing_detail_index_url(cls, cik: str, accession_number: str) -> str:
        cik_no_leading_zero = str(int(cik))
        accession_no_dashes = accession_number.replace("-", "")
        return f"{cls.ARCHIVES_BASE_URL}/{cik_no_leading_zero}/{accession_no_dashes}/index.json"
