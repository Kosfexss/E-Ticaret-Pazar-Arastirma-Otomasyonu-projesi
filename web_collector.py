"""Katman 5 — Araç Katmanı: canlı web toplayıcısı.

Kanıtları mevcut callback sözleşmesiyle toplar; bilinen mağaza adlarını
standartlaştırıp kayıt işlemlerini ajan ve veri katmanlarına aktarır.
"""

import logging
import re
import sqlite3
import unicodedata
from typing import Any

import agents
from connectors import _parse_average_rating, _parse_price, resolve_site_name
from database import insert_product_review, insert_raw_product


logger = logging.getLogger(__name__)
_ACCESSORY_TERMS = {
    "aksesuar",
    "batarya",
    "battery",
    "cable",
    "case",
    "charger",
    "cover",
    "koruyucu",
    "kilif",
    "kablo",
    "kapak",
    "sarj",
    "yedek",
    "parca",
    "adaptör",
    "adaptor",
    "adapter",
}
_USED_PRODUCT_TERMS = {
    "2el",
    "arizali",
    "bozuk",
    "broken",
    "cracked",
    "hasarli",
    "kirik",
    "used",
    "yenilenmis",
}
_QUERY_STOP_WORDS = {
    "al",
    "arastir",
    "arastirma",
    "fiyat",
    "inceleme",
    "kampanya",
    "karsilastirma",
    "ki",
    "model",
    "urun",
    "yorum",
    "puan",
}
_PLACEHOLDER_TITLES = {"", "none", "null", "unknown", "urun", "product", "n/a"}


def _match_text(value: str) -> str:
    """Normalize text for conservative query-to-title matching."""
    value = value.casefold().replace("ı", "i")
    return "".join(
        character
        for character in unicodedata.normalize("NFKD", value)
        if not unicodedata.combining(character)
    )


def _candidate_rejection(
    query: str, title: str, price: Any
) -> str | None:
    """Return a rejection reason for obvious non-product or unusable results."""
    # Başlık tabanlı eleme fiyat ayrıştırmadan önce yapılır; kılıf/ikinci el sonucu gerçek ürün gibi sıralanmaz.
    normalized_title = _match_text(title)
    title_tokens = set(re.findall(r"[a-z0-9]+", normalized_title))
    if normalized_title.strip() in _PLACEHOLDER_TITLES or not title_tokens:
        return "boş veya yer tutucu başlık"
    if title_tokens & _USED_PRODUCT_TERMS or re.search(
        r"\b2[\s.-]*el\b",
        normalized_title,
    ) or any(
        phrase in f" {normalized_title} "
        for phrase in (" ikinci el ", " second hand ", " yenilenmis ")
    ):
        return "ikinci el, yenilenmiş, hasarlı veya arızalı ürün"
    if title_tokens & _ACCESSORY_TERMS:
        return "aksesuar/kılıf/kablo odaklı başlık"

    parsed_price = _parse_price(price)
    if parsed_price is None:
        return "fiyat eksik ya da geçersiz"
    if parsed_price < 50:
        return f"muhtemel kargo/aksesuar fiyatı ({parsed_price:g} TL)"
    if parsed_price > 10_000_000:
        return f"mantıksız yüksek fiyat aykırısı ({parsed_price:g} TL)"

    query_tokens = {
        token
        for token in re.findall(r"[a-z0-9]+", _match_text(query))
        if token not in _QUERY_STOP_WORDS and len(token) > 1
    }
    if query_tokens:
        # Eşleşme oranı sorgudaki anlamlı tokenlara göre ölçülür; genel arama terimleri paydada tutulmaz.
        overlap = len(query_tokens & title_tokens) / len(query_tokens)
        if overlap < 0.6:
            return f"sorgu başlık uyumu düşük ({overlap:.0%})"
    return None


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
    skipped_candidates = 0

    # Bilinen mağaza hostlarını kayıtlı ürün/yorumlarda ortak, kullanıcıya dönük adla saklar.
    def insert_product_with_standard_source(**kwargs: Any) -> str:
        """Ürün eklenmeden önce bilinen mağaza adını standartlaştırır."""
        nonlocal skipped_candidates
        title = str(kwargs.get("raw_title") or "").strip()
        reason = _candidate_rejection(query, title, kwargs.get("price"))
        if reason:
            skipped_candidates += 1
            logger.info(
                "Canlı arama adayı elendi: kaynak=%s sorgu=%r başlık=%r neden=%s",
                kwargs.get("source_name") or "bilinmeyen kaynak",
                query,
                title,
                reason,
            )
            return ""
        # Veritabanına yazmadan önce callback'in mevcut alan sözleşmesine uygun ortak tipleri sağlar.
        kwargs["price"] = _parse_price(kwargs.get("price"))
        kwargs["rating_avg"] = _parse_average_rating(kwargs.get("rating_avg"))
        _domain, display_name = resolve_site_name(str(kwargs.get("source_name") or ""))
        kwargs["source_name"] = display_name
        return insert_raw_product(**kwargs)

    def insert_review_with_standard_source(**kwargs: Any) -> str:
        """Yorum eklenmeden önce bilinen mağaza adını standartlaştırır."""
        if not kwargs.get("record_id"):
            logger.debug("Elenecek ürün adayının yorumu da atlandı.")
            return ""
        _domain, display_name = resolve_site_name(str(kwargs.get("source_name") or ""))
        kwargs["source_name"] = display_name
        return insert_product_review(**kwargs)

    record_ids = [
        record_id
        for record_id in agents.collect_live_market_data(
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
        if record_id
    ]
    if skipped_candidates:
        logger.info(
            "Canlı arama kalite filtresi aday eledi: run_id=%s elenen=%d",
            run_id,
            skipped_candidates,
        )
    if not record_ids:
        logger.warning(
            "Web toplayıcısı kayıt oluşturmadı: run_id=%s sorgu=%r kaynaklar=%s",
            run_id,
            query,
            selected_sources or ["genel arama"],
        )
    return record_ids
