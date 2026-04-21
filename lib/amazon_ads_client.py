"""
Amazon Ads API Client — v3
Handles authentication, token refresh, and all API calls.
"""

import logging
import time
from typing import Any, Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

AMAZON_ADS_AUTH_URL = "https://api.amazon.com/auth/o2/token"
AMAZON_ADS_BASE_URL = "https://advertising-api-eu.amazon.com"


class AmazonAdsClient:
    def __init__(self, client_id: str, client_secret: str, refresh_token: str, profile_id: Optional[str] = None):
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self.profile_id = profile_id
        self.access_token: Optional[str] = None
        self.token_expires_at: float = 0
        self.session = requests.Session()

    # ── Auth ──────────────────────────────────────────────────────────────────

    def _refresh_access_token(self) -> str:
        resp = requests.post(AMAZON_ADS_AUTH_URL, data={
            "grant_type": "refresh_token",
            "refresh_token": self.refresh_token,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
        }, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        self.access_token = data["access_token"]
        self.token_expires_at = time.time() + data.get("expires_in", 3600) - 60
        logger.info("Access token refreshed.")
        return self.access_token

    def _get_valid_token(self) -> str:
        if not self.access_token or time.time() >= self.token_expires_at:
            self._refresh_access_token()
        return self.access_token

    def _headers(self, content_type: str = "application/json") -> Dict[str, str]:
        h = {
            "Authorization": f"Bearer {self._get_valid_token()}",
            "Amazon-Advertising-API-ClientId": self.client_id,
            "Content-Type": content_type,
            "Accept": content_type,
        }
        if self.profile_id:
            h["Amazon-Advertising-API-Scope"] = str(self.profile_id)
        return h

    # ── Generic request with retry ────────────────────────────────────────────

    def _request(self, method: str, path: str, retries: int = 3, backoff: float = 2.0, **kwargs) -> requests.Response:
        url = f"{AMAZON_ADS_BASE_URL}{path}"
        for attempt in range(retries):
            try:
                resp = self.session.request(method, url, timeout=60, **kwargs)
                if resp.status_code == 429:
                    wait = backoff ** attempt
                    logger.warning("Rate limited. Waiting %.1fs…", wait)
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
                return resp
            except requests.exceptions.RequestException as exc:
                if attempt == retries - 1:
                    raise
                wait = backoff ** attempt
                logger.warning("Request failed (%s). Retry in %.1fs…", exc, wait)
                time.sleep(wait)
        raise RuntimeError(f"All retries exhausted for {path}")

    # ── Profiles ──────────────────────────────────────────────────────────────

    def list_profiles(self) -> List[Dict]:
        resp = self._request("GET", "/v2/profiles", headers=self._headers())
        return resp.json()

    def set_profile(self, profile_id: str):
        self.profile_id = profile_id

    # ── Campaigns (v3) ────────────────────────────────────────────────────────

    def list_campaigns(self) -> List[Dict]:
        ct = "application/vnd.spCampaign.v3+json"
        resp = self._request("POST", "/sp/campaigns/list",
                             headers=self._headers(ct), json={})
        return resp.json().get("campaigns", [])

    def update_campaigns(self, updates: List[Dict]) -> Dict:
        ct = "application/vnd.spCampaign.v3+json"
        resp = self._request("PUT", "/sp/campaigns",
                             headers=self._headers(ct), json={"campaigns": updates})
        return resp.json()

    # ── Ad Groups (v3) ────────────────────────────────────────────────────────

    def list_ad_groups(self, campaign_id: Optional[str] = None) -> List[Dict]:
        ct = "application/vnd.spAdGroup.v3+json"
        body = {}
        if campaign_id:
            body = {"campaignIdFilter": {"include": [campaign_id]}}
        resp = self._request("POST", "/sp/adGroups/list",
                             headers=self._headers(ct), json=body)
        return resp.json().get("adGroups", [])

    def update_ad_groups(self, updates: List[Dict]) -> Dict:
        ct = "application/vnd.spAdGroup.v3+json"
        resp = self._request("PUT", "/sp/adGroups",
                             headers=self._headers(ct), json={"adGroups": updates})
        return resp.json()

    # ── Keywords (v3) ─────────────────────────────────────────────────────────

    def list_keywords(self, campaign_id: Optional[str] = None) -> List[Dict]:
        ct = "application/vnd.spKeyword.v3+json"
        body = {}
        if campaign_id:
            body = {"campaignIdFilter": {"include": [campaign_id]}}
        resp = self._request("POST", "/sp/keywords/list",
                             headers=self._headers(ct), json=body)
        return resp.json().get("keywords", [])

    def update_keywords(self, updates: List[Dict]) -> Dict:
        ct = "application/vnd.spKeyword.v3+json"
        resp = self._request("PUT", "/sp/keywords",
                             headers=self._headers(ct), json={"keywords": updates})
        return resp.json()

    def create_keywords(self, keywords: List[Dict]) -> Dict:
        ct = "application/vnd.spKeyword.v3+json"
        resp = self._request("POST", "/sp/keywords",
                             headers=self._headers(ct), json={"keywords": keywords})
        return resp.json()

    # ── Product Ads (v3) ──────────────────────────────────────────────────────

    def list_product_ads(self, campaign_id: Optional[str] = None) -> List[Dict]:
        ct = "application/vnd.spProductAd.v3+json"
        body = {}
        if campaign_id:
            body = {"campaignIdFilter": {"include": [campaign_id]}}
        resp = self._request("POST", "/sp/productAds/list",
                             headers=self._headers(ct), json=body)
        return resp.json().get("productAds", [])

    def update_product_ads(self, updates: List[Dict]) -> Dict:
        ct = "application/vnd.spProductAd.v3+json"
        resp = self._request("PUT", "/sp/productAds",
                             headers=self._headers(ct), json={"productAds": updates})
        return resp.json()

    def create_product_ads(self, ads: List[Dict]) -> Dict:
        ct = "application/vnd.spProductAd.v3+json"
        resp = self._request("POST", "/sp/productAds",
                             headers=self._headers(ct), json={"productAds": ads})
        return resp.json()

    # ── Targets / ASIN targeting (v3) ─────────────────────────────────────────

    def list_targets(self, campaign_id: Optional[str] = None) -> List[Dict]:
        ct = "application/vnd.spTargetingClause.v3+json"
        body = {}
        if campaign_id:
            body = {"campaignIdFilter": {"include": [campaign_id]}}
        resp = self._request("POST", "/sp/targets/list",
                             headers=self._headers(ct), json=body)
        targets = resp.json().get("targetingClauses", [])
        # v3 API: targetingText is absent — extract ASIN from expression[0].value
        for t in targets:
            if not t.get("targetingText"):
                expr = t.get("expression", [])
                if expr:
                    t["targetingText"] = expr[0].get("value", "")
        return targets

    def update_targets(self, updates: List[Dict]) -> Dict:
        ct = "application/vnd.spTargetingClause.v3+json"
        resp = self._request("PUT", "/sp/targets",
                             headers=self._headers(ct), json={"targetingClauses": updates})
        return resp.json()

    def create_targets(self, targets: List[Dict]) -> Dict:
        ct = "application/vnd.spTargetingClause.v3+json"
        resp = self._request("POST", "/sp/targets",
                             headers=self._headers(ct), json={"targetingClauses": targets})
        return resp.json()

    # ── Reports (v3 async) ────────────────────────────────────────────────────

    def request_report(self, report_type: str, start_date: str, end_date: str, metrics: List[str], group_by: List[str], filters: Optional[List[Dict]] = None) -> Dict:
        """Request async report. Returns {reportId}."""
        body: Dict[str, Any] = {
            "name": f"{report_type}_{start_date}",
            "startDate": start_date,
            "endDate": end_date,
            "configuration": {
                "adProduct": "SPONSORED_PRODUCTS",
                "groupBy": group_by,
                "columns": metrics,
                "reportTypeId": report_type,
                "timeUnit": "SUMMARY",
                "format": "GZIP_JSON",
            },
        }
        if filters:
            body["configuration"]["filters"] = filters
        resp = self._request("POST", "/reporting/reports",
                             headers=self._headers(), json=body)
        return resp.json()

    def get_report_status(self, report_id: str) -> Dict:
        resp = self._request("GET", f"/reporting/reports/{report_id}",
                             headers=self._headers())
        return resp.json()

    def download_report(self, url: str) -> bytes:
        resp = requests.get(url, timeout=120)
        resp.raise_for_status()
        return resp.content

    def wait_for_report(self, report_id: str, max_wait: int = 300) -> Dict:
        deadline = time.time() + max_wait
        while time.time() < deadline:
            status = self.get_report_status(report_id)
            s = status.get("status", "")
            if s == "COMPLETED":
                return status
            if s == "FAILED":
                raise RuntimeError(f"Report {report_id} failed: {status}")
            logger.debug("Report %s status: %s", report_id, s)
            time.sleep(10)
        raise TimeoutError(f"Report {report_id} not ready after {max_wait}s")

    # ── Convenience report methods ────────────────────────────────────────────

    def _get_report(self, report_type: str, start_date: str, end_date: str, metrics: List[str], group_by: List[str]) -> bytes:
        r = self.request_report(report_type, start_date, end_date, metrics, group_by)
        report_id = r["reportId"]
        status = self.wait_for_report(report_id)
        url = status.get("url") or status.get("location")
        return self.download_report(url)

    def get_campaign_report(self, start_date: str, end_date: str) -> bytes:
        return self._get_report(
            "spCampaigns", start_date, end_date,
            metrics=["campaignId", "campaignName", "impressions", "clicks", "cost", "purchases14d", "sales14d"],
            group_by=["campaign"],
        )

    def get_keyword_report(self, start_date: str, end_date: str) -> bytes:
        return self._get_report(
            "spKeywords", start_date, end_date,
            metrics=["campaignId", "campaignName", "adGroupId", "keywordId", "keywordText", "matchType", "impressions", "clicks", "cost", "purchases14d", "sales14d", "bid"],
            group_by=["keyword"],
        )

    def get_target_report(self, start_date: str, end_date: str) -> bytes:
        return self._get_report(
            "spTargeting", start_date, end_date,
            metrics=["campaignId", "campaignName", "adGroupId", "targetId", "targetingText", "impressions", "clicks", "cost", "purchases14d", "sales14d", "bid"],
            group_by=["targeting"],
        )

    def get_monthly_campaign_report(self, start_date: str, end_date: str) -> bytes:
        """
        Returns a DAILY-grain campaign report for the full date range.
        Each row has a 'date' field so we can split today vs. month.
        Waits up to 240 seconds (leave headroom under the 300s Vercel limit).
        """
        body = {
            "name": f"monthly_daily_{start_date}_{end_date}",
            "startDate": start_date,
            "endDate": end_date,
            "configuration": {
                "adProduct": "SPONSORED_PRODUCTS",
                "groupBy": ["campaign"],
                "columns": ["date", "campaignId", "campaignName", "impressions",
                            "clicks", "cost", "purchases14d", "sales14d"],
                "reportTypeId": "spCampaigns",
                "timeUnit": "DAILY",
                "format": "GZIP_JSON",
            },
        }
        resp = self._request("POST", "/reporting/reports",
                             headers=self._headers(), json=body)
        report_id = resp.json()["reportId"]
        status = self.wait_for_report(report_id, max_wait=240)
        url = status.get("url") or status.get("location")
        return self.download_report(url)

    def get_search_term_report(self, start_date: str, end_date: str) -> bytes:
        return self._get_report(
            "spSearchTerm", start_date, end_date,
            metrics=["campaignId", "campaignName", "adGroupId", "keywordId", "keywordText", "query", "impressions", "clicks", "cost", "purchases14d", "sales14d"],
            group_by=["searchTerm"],
        )
