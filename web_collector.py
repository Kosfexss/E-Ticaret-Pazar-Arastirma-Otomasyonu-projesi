"""Canlı toplayıcıyı uygulamanın kararlı callback arayüzü üzerinden sunar.

Bu uyumluluk katmanı, toplama ve kalıcılık görevlerini ajan ve veritabanı
modüllerine aktarmadan önce bilinen mağaza adlarını standartlaştırır.
"""

import logging
import sqlite3
from typing import Any

import agents
from connectors import resolve_site_name
from database import insert_product_review, insert_raw_product


logger = logging.getLogger(__name__)


def collect_live_market_data(
    conn: sqlite3.Connection,
    run_id: str,
    query: str,
    max_results: int = 6,
    *,
    selected_sources: list[str] | None = None,
    category: str | None = None,
    analysis_criteria: str | None = None,
    campaign_context: str | None = None,
) -> list[str]:
    """Collect live market data while preserving the original collector API."""
    # Bilinen mağaza hostlarını kayıtlı ürün/yorumlarda ortak, kullanıcıya dönük adla saklar.
    def insert_product_with_standard_source(**kwargs: Any) -> str:
        """Ürün eklenmeden önce bilinen mağaza adını standartlaştırır."""
        _domain, display_name = resolve_site_name(str(kwargs.get("source_name") or ""))
        kwargs["source_name"] = display_name
        return insert_raw_product(**kwargs)

    def insert_review_with_standard_source(**kwargs: Any) -> str:
        """Yorum eklenmeden önce bilinen mağaza adını standartlaştırır."""
        _domain, display_name = resolve_site_name(str(kwargs.get("source_name") or ""))
        kwargs["source_name"] = display_name
        return insert_product_review(**kwargs)

    record_ids = agents.collect_live_market_data(
        conn,
        run_id,
        query,
        max_results,
        insert_product=insert_product_with_standard_source,
        insert_review=insert_review_with_standard_source,
        selected_sources=selected_sources,
        category=category,
        analysis_criteria=analysis_criteria,
        campaign_context=campaign_context,
    )
    if not record_ids:
        logger.warning(
            "Web toplayıcısı kayıt oluşturmadı: run_id=%s sorgu=%r kaynaklar=%s",
            run_id,
            query,
            selected_sources or ["genel arama"],
        )
    return record_ids
