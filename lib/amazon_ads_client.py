"""
Amazon Ads API Client
Handles authentication, token refresh, and API calls
"""

import os
import time
import logging
import requests
from datetime import datetime, timedelta
from typing import Optional, Dict, Any, List

logger = logging.getLogger(__name__)

AMAZON_ADS_AUTH_URL = "https://api.amazon.com/auth/o2/token"
AMAZON_ADS_BASE_URL = "https://advertising-api-eu.amazon.com"  # EU endpoint for Spain
AMAZON_ADS_AUTH_BASE = "https://www.amazon.com/ap/oa"

# Scope required for Advertising API
ADS_SCOPE = "advertising::campaign_management"


class AmazonAdsClient:
    """Amazon Ads API client with automatic token refresh."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        profile_id: Optional[str] = None,
    ):
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self.profile_id = profile_id
        self.access_token: Optional[str] = None
        self.token_expires_at: float = 0
        self.session = requests.Session()

    # ──────────────────────────────────────────────────────────
    # Authentication
    # ──────────────────────────────────────────────────────────

    def _refresh_access_token(self) -> str:
        """Exchange refresh token for a new access token."""
        payload = {
            "grant_type": "refresh_token",
            "refresh_token": self.refresh_token,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
        }
        resp = requests.post(AMAZON_ADS_AUTH_URL, data=payload, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        self.access_token = data["access_token"]
        # Subtract 60 s buffer from expiry
        self.token_expires_at = time.time() + data.get("expires_in", 3600) - 60
        logger.info("Access token refreshed successfully.")
        return self.access_token

    def _get_valid_token(self) -> str:
        if not self.access_token or time.time() >= self.token_expires_at:
            self._refresh_access_token()
        return self.access_token

    def _headers(self) -> Dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._get_valid_token()}",
            "Amazon-Advertising-API-ClientId": self.client_id,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self.profile_id:
            headers["Amazon-Advertising-API-Scope"] = str(self.profile_id)
        return headers

    # ──────────────────────────────────────────────────────────
    # Generic request helpers with retry logic
    # ──────────────────────────────────────────────────────────

    def _request(
        self,
        method: str,
        path: str,
        retries: int = 3,
        backoff: float = 2.0,
        **kwargs,
    ) -> requests.Response:
        url = f"{AMAZON_ADS_BASE_URL}{path}"
        for attempt in range(retries):
            try:
                resp = self.session.request(
                    method, url, headers=self._headers(), timeout=60, **kwargs
                )
                if resp.status_code == 429:
                    wait = backoff ** attempt
                    logger.warning("Rate limited. Waiting %.1f s…", wait)
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
                return resp
            except requests.exceptions.RequestException as exc:
                if attempt == retries - 1:
                    raise
                wait = backoff ** attempt
                logger.warning("Request failed (%s). Retry in %.1f s…", exc, wait)
                time.sleep(wait)
        raise RuntimeError(f"All {retries} retries exhausted for {path}")

    def get(self, path: str, **kwargs) -> Any:
        return self._request("GET", path, **kwargs).json()

    def post(self, path: str, **kwargs) -> Any:
        return self._request("POST", path, **kwargs).json()

    def put(self, path: str, **kwargs) -> Any:
        return self._request("PUT", path, **kwargs).json()

    # ──────────────────────────────────────────────────────────
    # Profiles
    # ──────────────────────────────────────────────────────────

    def list_profiles(self) -> List[Dict]:
        return self.get("/v2/profiles")

    def set_profile(self, profile_id: str):
        self.profile_id = profile_id
        logger.info("Active profile set to %s", profile_id)

    # ──────────────────────────────────────────────────────────
    # Campaigns
    # ──────────────────────────────────────────────────────────

    def list_campaigns(self) -> List[Dict]:
        return self.get("/v2/sp/campaigns")

    def update_campaign(self, campaign_id: str, updates: Dict) -> Dict:
        payload = [{"campaignId": campaign_id, **updates}]
        return self.put("/v2/sp/campaigns", json=payload)

    # ──────────────────────────────────────────────────────────
    # Ad Groups
    # ──────────────────────────────────────────────────────────

    def list_ad_groups(self, campaign_id: Optional[str] = None) -> List[Dict]:
        params = {}
        if campaign_id:
            params["campaignId"] = campaign_id
        return self.get("/v2/sp/adGroups", params=params)

    # ──────────────────────────────────────────────────────────
    # Keywords
    # ──────────────────────────────────────────────────────────

    def list_keywords(self, campaign_id: Optional[str] = None) -> List[Dict]:
        params = {}
        if campaign_id:
            params["campaignId"] = campaign_id
        return self.get("/v2/sp/keywords", params=params)

    def update_keywords(self, updates: List[Dict]) -> Dict:
        return self.put("/v2/sp/keywords", json=updates)

    def create_keywords(self, keywords: List[Dict]) -> Dict:
        return self.post("/v2/sp/keywords", json=keywords)

    # ──────────────────────────────────────────────────────────
    # Product Ads (ASINs)
    # ──────────────────────────────────────────────────────────

    def list_product_ads(self, campaign_id: Optional[str] = None) -> List[Dict]:
        params = {}
        if campaign_id:
            params["campaignId"] = campaign_id
        return self.get("/v2/sp/productAds", params=params)

    def update_product_ads(self, updates: List[Dict]) -> Dict:
        return self.put("/v2/sp/productAds", json=updates)

    def create_product_ads(self, ads: List[Dict]) -> Dict:
        return self.post("/v2/sp/productAds", json=ads)

    # ──────────────────────────────────────────────────────────
    # Targets (ASIN targeting)
    # ──────────────────────────────────────────────────────────

    def list_targets(self, campaign_id: Optional[str] = None) -> List[Dict]:
        params = {}
        if campaign_id:
            params["campaignId"] = campaign_id
        return self.get("/v2/sp/targets", params=params)

    def update_targets(self, updates: List[Dict]) -> Dict:
        return self.put("/v2/sp/targets", json=updates)

    def create_targets(self, targets: List[Dict]) -> Dict:
        return self.post("/v2/sp/targets", json=targets)

    # ──────────────────────────────────────────────────────────
    # Reports
    # ──────────────────────────────────────────────────────────

    def request_report(
        self,
        record_type: str,
        report_date: str,
        metrics: List[str],
        segment: Optional[str] = None,
    ) -> Dict:
        """Request an async report. Returns reportId."""
        payload: Dict[str, Any] = {
            "reportDate": report_date,
            "metrics": ",".join(metrics),
        }
        if segment:
            payload["segment"] = segment
        return self.post(f"/v2/sp/{record_type}/report", json=payload)

    def get_report_status(self, report_id: str) -> Dict:
        return self.get(f"/v2/reports/{report_id}")

    def download_report(self, location: str) -> bytes:
        """Download the gzipped report from S3 location."""
        resp = requests.get(location, timeout=120)
        resp.raise_for_status()
        return resp.content

    def wait_for_report(self, report_id: str, max_wait: int = 300) -> Dict:
        """Poll until report is ready. Returns the status dict with location."""
        deadline = time.time() + max_wait
        while time.time() < deadline:
            status = self.get_report_status(report_id)
            if status.get("status") == "SUCCESS":
                return status
            if status.get("status") == "FAILURE":
                raise RuntimeError(f"Report {report_id} failed: {status}")
            time.sleep(10)
        raise TimeoutError(f"Report {report_id} not ready after {max_wait}s")

    # ──────────────────────────────────────────────────────────
    # Search Term Report
    # ──────────────────────────────────────────────────────────

    def get_search_term_report(self, report_date: str) -> bytes:
        metrics = [
            "campaignId", "campaignName", "adGroupId", "adGroupName",
            "keywordId", "keywordText", "query", "impressions", "clicks",
            "cost", "attributedSales14d", "attributedConversions14d",
        ]
        resp = self.request_report("keywords", report_date, metrics, segment="query")
        report_id = resp["reportId"]
        status = self.wait_for_report(report_id)
        return self.download_report(status["location"])

    def get_campaign_report(self, report_date: str) -> bytes:
        metrics = [
            "campaignId", "campaignName", "impressions", "clicks",
            "cost", "attributedSales14d", "attributedConversions14d",
        ]
        resp = self.request_report("campaigns", report_date, metrics)
        report_id = resp["reportId"]
        status = self.wait_for_report(report_id)
        return self.download_report(status["location"])

    def get_keyword_report(self, report_date: str) -> bytes:
        metrics = [
            "campaignId", "campaignName", "adGroupId", "keywordId",
            "keywordText", "matchType", "impressions", "clicks",
            "cost", "attributedSales14d", "attributedConversions14d",
            "bid",
        ]
        resp = self.request_report("keywords", report_date, metrics)
        report_id = resp["reportId"]
        status = self.wait_for_report(report_id)
        return self.download_report(status["location"])

    def get_target_report(self, report_date: str) -> bytes:
        """ASIN targeting report."""
        metrics = [
            "campaignId", "campaignName", "adGroupId", "targetId",
            "targetingText", "impressions", "clicks",
            "cost", "attributedSales14d", "attributedConversions14d",
            "bid",
        ]
        resp = self.request_report("targets", report_date, metrics)
        report_id = resp["reportId"]
        status = self.wait_for_report(report_id)
        return self.download_report(status["location"])
