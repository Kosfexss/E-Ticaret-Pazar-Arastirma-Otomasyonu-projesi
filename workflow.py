"""Katman 3 — Workflow Katmanı.

Veri toplama, temizleme/normalizasyon, eşleştirme ve analiz/rapor adımlarını
koordine eder; her aşamanın sonucunu ve hata durumunu izlenebilir kılar.
"""

import json
import logging
import math
import re
import sqlite3
import unicodedata
from datetime import date
from difflib import SequenceMatcher
from typing import Any
from urllib.parse import urlparse
import uuid

import agents
from connectors import collect_selected_sources, resolve_site_name
from database import (
    insert_raw_product,
    now_iso,
    record_agent_trace,
    record_workflow_event,
)
from llm_client import generate_research_plan
from rag_engine import save_report_draft


logger = logging.getLogger(__name__)


_PRODUCT_TITLE_STOP_WORDS = {
    "akilli",
    "and",
    "beyaz",
    "buy",
    "brand",
    "cep",
    "color",
    "4g",
    "5g",
    "new",
    "official",
    "phone",
    "product",
    "renk",
    "siyah",
    "smartphone",
    "telefon",
    "urun",
    "yeni",
    "with",
}
_PRODUCT_VARIANTS = {"air", "fe", "lite", "max", "mini", "plus", "pro", "se", "ultra"}


def _identity_text(value: Any) -> str:
    """Normalize title/model text for deterministic product matching."""
    text = str(value or "").casefold().replace("ı", "i")
    text = "".join(
        character
        for character in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(character)
    )
    text = re.sub(r"(\d+)\s+(gb|tb)\b", r"\1\2", text)
    return re.sub(r"\s+", " ", text).strip()


def _product_similarity(left: dict[str, Any], right: dict[str, Any]) -> float | None:
    """Return a conservative title/model similarity, or None for a likely distinct SKU."""
    left_canonical = left.get("canonical_id")
    right_canonical = right.get("canonical_id")
    # Ortak kanonik kimlik güçlü eşleşmedir; aksi durumda SKU farklarını yanlış birleştirmemek için temkinli davran.
    if left_canonical and left_canonical == right_canonical:
        return 1.0

    left_brand = _identity_text(left.get("raw_brand"))
    right_brand = _identity_text(right.get("raw_brand"))
    if left_brand and right_brand and left_brand != right_brand:
        return None

    left_model = _identity_text(left.get("raw_model"))
    right_model = _identity_text(right.get("raw_model"))
    if left_model and right_model:
        model_similarity = SequenceMatcher(None, left_model, right_model).ratio()
        if model_similarity >= 0.9:
            return 0.99
        if re.search(r"\d", left_model) and re.search(r"\d", right_model):
            return None

    left_title = _identity_text(left.get("raw_title"))
    right_title = _identity_text(right.get("raw_title"))
    left_tokens = set(re.findall(r"[a-z0-9]+", left_title))
    right_tokens = set(re.findall(r"[a-z0-9]+", right_title))
    left_capacity = set(re.findall(r"\b\d+\s?(?:gb|tb)\b", left_title))
    right_capacity = set(re.findall(r"\b\d+\s?(?:gb|tb)\b", right_title))
    # Depolama kapasitesi veya Pro/Ultra gibi varyant farkları ayrı ürün kabul edilir.
    if left_capacity and right_capacity and left_capacity != right_capacity:
        return None
    left_variants = left_tokens & _PRODUCT_VARIANTS
    right_variants = right_tokens & _PRODUCT_VARIANTS
    if left_variants != right_variants:
        return None

    left_model_tokens = {
        token for token in left_tokens if re.search(r"\d", token)
    }
    right_model_tokens = {
        token for token in right_tokens if re.search(r"\d", token)
    }
    if left_model_tokens and right_model_tokens and not (
        left_model_tokens & right_model_tokens
    ):
        return None

    # Marka/model/kapasite kontrollerinden sonra genel sözcükleri çıkarıp başlık yakınlığını ölçer.
    left_tokens -= _PRODUCT_TITLE_STOP_WORDS
    right_tokens -= _PRODUCT_TITLE_STOP_WORDS
    if len(left_tokens) < 2 or len(right_tokens) < 2:
        return None
    shared = len(left_tokens & right_tokens)
    containment = shared / min(len(left_tokens), len(right_tokens))
    union = len(left_tokens | right_tokens)
    jaccard = shared / union if union else 0
    title_ratio = SequenceMatcher(None, left_title, right_title).ratio()
    if containment >= 0.85 and (jaccard >= 0.5 or title_ratio >= 0.82):
        return max(containment, title_ratio)
    return None


def _record_confidence_score(record: dict[str, Any]) -> float:
    """Convert match confidence and record-quality indicators into 0–100 trust."""
    try:
        confidence = float(record.get("match_confidence"))
    except (TypeError, ValueError, OverflowError):
        confidence = 0.5
    if not math.isfinite(confidence):
        confidence = 0.5
    # Eski kayıtlardaki 0–100 değerleri yüzde, 0–1 değerleri oran olarak kabul edilir.
    if confidence > 1:
        confidence /= 100
    score = min(1.0, max(0.0, confidence)) * 100
    flags = record.get("data_quality_flags") or []
    if isinstance(flags, str):
        try:
            flags = json.loads(flags)
        except json.JSONDecodeError:
            flags = []
    if isinstance(flags, list):
        # Her kalite uyarısı güveni düşürür; toplam ceza aşırı etkilenmeyi önlemek için sınırlıdır.
        score -= min(40, len(flags) * 8)
    status = str(record.get("review_status") or "").casefold()
    if status == "needs_review":
        score -= 12
    elif status == "analyst_approved":
        score += 5
    if not record.get("source_url"):
        score -= 15
    return round(min(100.0, max(0.0, score)), 2)


def _deduplicate_product_candidates(
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Collapse near-identical offers while retaining source and price alternatives."""
    # Önce güvenilir gözlemleri sırala; benzerlik grupları bu kayıtları temsilci olarak kullanır.
    ordered = sorted(
        candidates,
        key=lambda item: (
            item["data_confidence_score"],
            item.get("match_confidence") or 0,
            bool(item.get("price") is not None),
            bool(item.get("quality_score") is not None),
            item["fetched_at"],
            item["record_id"],
        ),
        reverse=True,
    )
    groups: list[list[dict[str, Any]]] = []
    for candidate in ordered:
        matches = [
            (_product_similarity(candidate, group[0]), index)
            for index, group in enumerate(groups)
        ]
        matches = [(score, index) for score, index in matches if score is not None]
        if matches:
            _score, group_index = max(matches)
            groups[group_index].append(candidate)
        else:
            groups.append([candidate])

    products = []
    for group in groups:
        # Temsilci kayıt kalite/güven bakımından en iyisidir; diğer kaynak teklifleri ayrıca korunur.
        primary = max(
            group,
            key=lambda item: (
                item["data_confidence_score"],
                bool(item.get("price") is not None),
                bool(item.get("quality_score") is not None),
                item.get("match_confidence") or 0,
                item["fetched_at"],
            ),
        )
        price_options = [item for item in group if item.get("price") is not None]
        currency_counts: dict[str, int] = {}
        for item in price_options:
            currency = str(item.get("currency") or "TRY")
            currency_counts[currency] = currency_counts.get(currency, 0) + 1
        price_currency = (
            primary.get("currency")
            if any(
                item.get("currency") == primary.get("currency")
                for item in price_options
            )
            else (
                max(currency_counts, key=lambda value: (currency_counts[value], value))
                if currency_counts
                else None
            )
        )
        # En düşük fiyat yalnızca aynı para birimindeki teklifler arasında anlamlıdır.
        comparable_prices = [
            item
            for item in price_options
            if str(item.get("currency") or "TRY") == str(price_currency or "TRY")
        ]
        lowest_price_item = (
            min(comparable_prices, key=lambda item: item["price"])
            if comparable_prices
            else None
        )
        rated_options = [item for item in group if item.get("quality_score") is not None]
        rating_item = max(
            rated_options,
            key=lambda item: (
                item["data_confidence_score"],
                item["quality_score"],
            ),
            default=None,
        )
        source_names = list(
            dict.fromkeys(
                item["source_name"]
                for item in group
                if item.get("source_name")
            )
        )
        alternatives = [
            {
                "record_id": item["record_id"],
                "source_name": item["source_name"],
                "source_url": item["source_url"],
                "price": item["price"],
                "currency": item["currency"],
                "quality_score": item["quality_score"],
                "fetched_at": item["fetched_at"],
                "data_confidence_score": item["data_confidence_score"],
            }
            for item in group
            if item["record_id"] != primary["record_id"]
        ]
        product = {
            **primary,
            "primary_record_id": primary["record_id"],
            "primary_source_name": primary["source_name"],
            "primary_price": primary["price"],
            "alternatives": alternatives,
            "alternative_sources": source_names,
            "price_options": [
                {
                    "record_id": item["record_id"],
                    "source_name": item["source_name"],
                    "source_url": item["source_url"],
                    "price": item["price"],
                    "currency": item["currency"],
                    "fetched_at": item["fetched_at"],
                }
                for item in comparable_prices
            ],
            "lowest_price": (
                lowest_price_item["price"] if lowest_price_item else None
            ),
            "lowest_price_currency": (
                lowest_price_item["currency"] if lowest_price_item else None
            ),
            "lowest_price_source_name": (
                lowest_price_item["source_name"] if lowest_price_item else None
            ),
            "lowest_price_source_url": (
                lowest_price_item["source_url"] if lowest_price_item else None
            ),
            "lowest_price_record_id": (
                lowest_price_item["record_id"] if lowest_price_item else None
            ),
            "rating_record_id": rating_item["record_id"] if rating_item else None,
            "rating_source_name": rating_item["source_name"] if rating_item else None,
            "rating_source_url": rating_item["source_url"] if rating_item else None,
            "rating_fetched_at": rating_item["fetched_at"] if rating_item else None,
            "rating_score": (
                rating_item["quality_score"] if rating_item else None
            ),
            "has_price": bool(price_options),
            "has_rating": bool(rated_options),
        }
        products.append(product)
    return products


def _reuse_previous_query_records(
    conn: sqlite3.Connection,
    run_id: str,
    query: str,
    sources: list[str],
    category: str | None,
    max_results: int,
) -> tuple[list[str], str | None]:
    """En son eşleşen tamamlanmış koşudaki geçerli kaynaklı kayıtları yeniden kullanır."""
    generic_sources = {
        "canlı web araması",
        "web araması",
        "web search",
        "web_search",
        "live web search",
    }
    allowed_sources = {
        resolve_site_name(source)[0].casefold()
        for source in sources
        if source.strip().casefold() not in generic_sources
    }
    fallback_limit = min(max(max_results, 1) * max(1, len(allowed_sources)), 100)
    previous_runs = conn.execute(
        """
        SELECT run_id, researcher_query
        FROM research_runs
        WHERE run_id != ? AND status = 'completed'
        ORDER BY created_at DESC
        """,
        (run_id,),
    ).fetchall()

    for previous_run in previous_runs:
        if previous_run["researcher_query"].strip().casefold() != query.strip().casefold():
            continue
        previous_rows = conn.execute(
            """
            SELECT source_name, source_url, raw_title, raw_brand, raw_model,
                   raw_variant, raw_category, price, currency, stock_status,
                   rating_avg, review_count, fetched_at, data_quality_flags,
                   missing_duplicate_flag, review_status
            FROM raw_product_records
            WHERE run_id = ?
              AND review_status != 'analyst_rejected'
              AND missing_duplicate_flag NOT IN ('duplicate', 'missing_and_duplicate')
              AND (price > 0 OR rating_avg BETWEEN 0 AND 5)
            ORDER BY fetched_at DESC
            LIMIT 100
            """,
            (previous_run["run_id"],),
        ).fetchall()
        fallback_ids: list[str] = []
        for row in previous_rows:
            if (
                row["review_status"] == "analyst_rejected"
                or row["missing_duplicate_flag"] in {"duplicate", "missing_and_duplicate"}
            ):
                continue
            if category and str(row["raw_category"] or "").casefold() != category.casefold():
                continue
            source_url = str(row["source_url"] or "").strip()
            fetched_at = str(row["fetched_at"] or "")
            parsed_url = urlparse(source_url)
            if (
                not str(row["raw_title"] or "").strip()
                or parsed_url.scheme not in {"http", "https"}
                or not parsed_url.hostname
            ):
                continue
            try:
                date.fromisoformat(fetched_at[:10])
            except ValueError:
                continue
            source_domain, _display_name = resolve_site_name(
                str(row["source_name"] or parsed_url.hostname)
            )
            if allowed_sources and not any(
                source_domain.casefold() == selected
                or source_domain.casefold().endswith("." + selected)
                for selected in allowed_sources
            ):
                continue
            try:
                price = float(row["price"]) if row["price"] is not None else None
            except (TypeError, ValueError, OverflowError):
                price = None
            try:
                rating_avg = (
                    float(row["rating_avg"])
                    if row["rating_avg"] is not None
                    else None
                )
            except (TypeError, ValueError, OverflowError):
                rating_avg = None
            has_valid_price = price is not None and math.isfinite(price) and price > 0
            has_valid_rating = (
                rating_avg is not None
                and math.isfinite(rating_avg)
                and 0 <= rating_avg <= 5
            )
            if not (has_valid_price or has_valid_rating):
                continue

            try:
                existing_flags = json.loads(row["data_quality_flags"] or "[]")
            except (TypeError, json.JSONDecodeError):
                existing_flags = []
            if not isinstance(existing_flags, list):
                existing_flags = []
            if "duplicate_in_run" in existing_flags:
                continue
            flags = [
                flag
                for flag in existing_flags
                if isinstance(flag, str) and flag != "duplicate_in_run"
            ]
            flags.extend(
                [
                    "historical_database_fallback",
                    f"historical_fallback_from_run:{previous_run['run_id']}",
                ]
            )
            fallback_ids.append(
                insert_raw_product(
                    conn,
                    run_id,
                    str(row["source_name"] or parsed_url.hostname),
                    source_url,
                    str(row["raw_title"]),
                    price,
                    raw_brand=row["raw_brand"],
                    raw_model=row["raw_model"],
                    raw_variant=row["raw_variant"],
                    raw_category=row["raw_category"],
                    currency=row["currency"] or "TRY",
                    stock_status=row["stock_status"] or "unknown",
                    quality_flags=flags,
                    rating_avg=rating_avg,
                    review_count=row["review_count"],
                    fetched_at=fetched_at,
                )
            )
            if len(fallback_ids) >= fallback_limit:
                break
        if fallback_ids:
            return fallback_ids, previous_run["run_id"]
    return [], None


# Katman: workflow orkestrasyonu. SQLite bağlantısı, koşu kimliği ve collect/max_results seçeneklerini alır.
# Dönüş: toplama, temizleme, eşleştirme ve rapor kimliklerini içeren sonuç sözlüğü; hata halinde koşuyu failed yapar.
def run_research_workflow(
    conn: sqlite3.Connection,
    run_id: str,
    *,
    collect: bool = False,
    max_results: int = 6,
) -> dict[str, Any]:
    """Bir koşu için toplama, kayıt işleme, analiz ve durum takibini yürütür."""
    # Seçili kaynak ve kapsamı doğrulayıp toplama, temizleme, eşleştirme ve analiz adımlarını yürütür.
    run = conn.execute(
        "SELECT * FROM research_runs WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    if run is None:
        raise ValueError(f"Araştırma koşusu bulunamadı: {run_id}")

    try:
        sources = json.loads(run["selected_sources"] or "[]")
    except json.JSONDecodeError as exc:
        raise ValueError("Araştırma kaynağı listesi geçersiz JSON içeriyor.") from exc
    if not isinstance(sources, list) or any(not isinstance(item, str) for item in sources):
        raise ValueError("Araştırma kaynakları metin listesi olmalıdır.")
    if not sources:
        sources = ["Canlı Web Araması"]

    query = run["researcher_query"]
    category = run["selected_category"]
    date_start = run["date_range_start"]
    date_end = run["date_range_end"]
    plan = generate_research_plan(query, sources)
    planned_sources = list(dict.fromkeys([*plan["sources"], *sources]))
    available_sources = set(sources)
    if any(source not in available_sources for source in planned_sources):
        raise ValueError("LLM planı araştırmacının seçmediği bir kaynak içeriyor.")

    # Her ajanın raporunu kanıtlarıyla eşleyip başarı/hata bilgisini iz tablosuna yazar.
    # Girdi: ajan adı, giriş payload'ı ve çalıştırma fonksiyonu; dönüş: ilgili analysis report_id.
    # Başarılı ve başarısız çalıştırmaları aynı koşu altında agent_traces tablosuna kaydeder.
    def run_traced_agent(
        agent_name: str,
        input_payload: dict[str, Any],
        operation: Any,
    ) -> str:
        # İç yardımcı: ajan adı, izlenecek giriş ve çalıştırılabilir operasyonu alır; report_id döndürür.
        # Başarı/hata yollarının ikisinde de kaynak, payload ve çalışma zamanlarını agent_traces'e yazar.
        """Ajan çağrısını mevcut iz ve hata kaydı düzeniyle çalıştırır."""
        trace_id = str(uuid.uuid4())
        started_at = now_iso()
        # Rapor kanıtlarını iz kaydına aktarılabilir JSON listesi olarak çözer.
        try:
            report_id = operation()
            report = conn.execute(
                """
                SELECT generated_insight, evidence_refs, evidence_status, evidence_notes
                FROM analysis_reports
                WHERE report_id = ?
                """,
                (report_id,),
            ).fetchone()
            if report is None:
                raise RuntimeError(f"Ajan raporu oluşturulmadı: {report_id}")
            try:
                source_refs = json.loads(report["evidence_refs"] or "[]")
            except json.JSONDecodeError:
                source_refs = []
            if not isinstance(source_refs, list):
                source_refs = []
            record_agent_trace(
                conn,
                run_id,
                agent_name,
                input_payload,
                {
                    "report_id": report_id,
                    "insight": report["generated_insight"],
                    "evidence_status": report["evidence_status"],
                    "evidence_notes": report["evidence_notes"],
                },
                source_refs,
                "completed",
                trace_id=trace_id,
                started_at=started_at,
            )
            return report_id
        except Exception as exc:
            # Başarısız ajanı da giriş ve hata mesajıyla izler, ardından hatayı gizlemeden yükseltir.
            record_agent_trace(
                conn,
                run_id,
                agent_name,
                input_payload,
                None,
                [],
                "failed",
                trace_id=trace_id,
                error_message=str(exc),
                started_at=started_at,
            )
            raise

    try:
        # 1. Seçili bağlayıcılardan ham kayıtları toplar; collect=False mevcut kayıtlarla devam eder.
        record_ids: list[str] = []
        fallback_record_ids: list[str] = []
        fallback_source_run_id: str | None = None
        if collect:
            try:
                record_ids = collect_selected_sources(
                    conn,
                    run_id,
                    query,
                    planned_sources,
                    category=category,
                    max_results=max_results,
                    analysis_criteria=run["analysis_criteria"],
                    campaign_context=run["campaign_context"],
                )
            except Exception as exc:
                record_workflow_event(
                    conn,
                    run_id,
                    "collection_failed",
                    {
                        "planned_sources": planned_sources,
                        "error": str(exc),
                    },
                )
                raise
        current_count = conn.execute(
            "SELECT COUNT(*) FROM raw_product_records WHERE run_id = ?",
            (run_id,),
        ).fetchone()[0]
        if collect and current_count == 0:
            fallback_record_ids, fallback_source_run_id = _reuse_previous_query_records(
                conn,
                run_id,
                query,
                sources,
                category,
                max_results,
            )
            current_count = conn.execute(
                "SELECT COUNT(*) FROM raw_product_records WHERE run_id = ?",
                (run_id,),
            ).fetchone()[0]
            if fallback_record_ids:
                logger.warning(
                    "Canlı arama kayıt üretmedi; aynı sorgunun önceki veritabanı "
                    "kayıtları insan incelemesi için yedek alındı: run_id=%s "
                    "yedek_run_id=%s kayıt=%d",
                    run_id,
                    fallback_source_run_id,
                    len(fallback_record_ids),
                )
                record_workflow_event(
                    conn,
                    run_id,
                    "collection_fallback",
                    {
                        "source_run_id": fallback_source_run_id,
                        "fallback_record_ids": fallback_record_ids,
                        "reason": "live_collection_empty",
                        "human_review_required": True,
                    },
                )
        if collect and current_count == 0:
            logger.warning(
                "Araştırma koşusu ürün kaydı toplamadan devam ediyor: run_id=%s "
                "sorgu=%r kaynaklar=%s",
                run_id,
                query,
                planned_sources,
            )
            record_workflow_event(
                conn,
                run_id,
                "collection_empty",
                {
                    "query": query,
                    "planned_sources": planned_sources,
                    "message": "Canlı kaynaklar bu koşuda ürün kaydı döndürmedi.",
                },
            )
        record_workflow_event(
            conn,
            run_id,
            "collection",
            {
                "collected_record_ids": record_ids,
                "fallback_record_ids": fallback_record_ids,
                "run_record_count": current_count,
                "selected_sources": sources,
                "planned_sources": planned_sources,
                "planned_agents": plan["agents"],
                "category": category,
                "date_range": [date_start, date_end],
            },
        )

        # 2. Başlıkları/alanları normalize eder ve eksik ya da yinelenen kayıtları işaretler.
        cleaned = agents.clean_records(conn, run_id)
        record_workflow_event(
            conn, run_id, "cleaning", {"normalized_records": len(cleaned)}
        )

        # 3. Kayıtları kanonik ürünlere eşler ve insan incelemesi gerektirenleri sayar.
        matches = agents.match_records(conn, run_id)
        historical_comparison = agents.compare_query_history(conn, run_id)
        # Workflow çıktısındaki uyarı ajan raporları ve sıralama ile aynı koşu/kategori tarih kapsamını temel alır.
        date_scope_query = (
            "SELECT fetched_at FROM raw_product_records WHERE run_id = ? "
            "AND COALESCE(missing_duplicate_flag, 'none') "
            "NOT IN ('duplicate', 'missing_and_duplicate')"
        )
        date_scope_params: list[Any] = [run_id]
        if category:
            date_scope_query += " AND LOWER(raw_category) = LOWER(?)"
            date_scope_params.append(category)
        run_scope_rows = conn.execute(
            date_scope_query,
            date_scope_params,
        ).fetchall()
        _scoped_run_rows, date_scope_fallback = agents._apply_run_date_scope(
            run_scope_rows,
            date_start,
            date_end,
        )
        date_scope_warning = (
            agents._date_scope_warning(date_start, date_end)
            if date_scope_fallback
            else None
        )
        # Kapsam uyuşmazlığı workflow olay günlüğüne de yazılarak sonuç sonrası izlenebilir tutulur.
        if date_scope_warning:
            record_workflow_event(
                conn,
                run_id,
                "date_scope_fallback",
                {
                    "date_range": [date_start, date_end],
                    "warning": date_scope_warning,
                    "run_record_count": len(run_scope_rows),
                },
            )
        record_workflow_event(
            conn,
            run_id,
            "matching",
            {
                "matched_records": len(matches),
                "needs_review": sum(
                    1 for item in matches if item["review_status"] == "needs_review"
                ),
                "category": category,
                "date_range": [date_start, date_end],
                "date_scope_fallback": date_scope_fallback,
                "date_scope_warning": date_scope_warning,
            },
        )

        # 4. Analiz/rapor aşaması üç uzman ajanı ve workflow RAG taslağını izler.
        product_agent = agents.ProductCategoryAgent(conn)
        price_agent = agents.PriceCompetitorAgent(conn)
        review_agent = agents.ReviewDemandAgent(conn)
        agent_operations = {
            "product_category": (
                {
                    "query": query,
                    "category": category,
                    "record_count": len(cleaned),
                    "analysis_criteria": run["analysis_criteria"],
                },
                lambda: product_agent.run(run_id),
            ),
            "price_competitor": (
                {
                    "query": query,
                    "date_range": [date_start, date_end],
                    "campaign_context": run["campaign_context"],
                    "analysis_criteria": run["analysis_criteria"],
                    "historical_comparison": historical_comparison,
                },
                lambda: price_agent.run(run_id),
            ),
            "review_demand": (
                {
                    "query": query,
                    "review_count": len(agents.retrieve_evidence_reviews(conn, run_id)),
                    "analysis_criteria": run["analysis_criteria"],
                },
                lambda: review_agent.run(run_id),
            ),
        }
        # Planlanan ajanları dahil ederken uzman ajanların her koşuda çalışmasını garanti eder.
        # Plan çıktısı seçili kaynaklarla daha önce doğrulanmıştır; listede bilinmeyen ajan çalıştırılmaz.
        agent_order = list(
            dict.fromkeys(
                [
                    *plan["agents"],
                    "product_category",
                    "price_competitor",
                    "review_demand",
                ]
            )
        )
        report_ids: list[str] = []
        # Ajanları belirlenen sırada çalıştırıp her rapor kimliğini koşuya bağlar.
        # Her operasyon trace katmanından geçer; başarısız işlem üst seviyede koşuyu failed yapar.
        for agent_name in agent_order:
            input_payload, operation = agent_operations[agent_name]
            report_ids.append(
                run_traced_agent(agent_name, input_payload, operation)
            )
        report_ids.append(
            run_traced_agent(
                "research_rag",
                {
                    "query": query,
                    "category": category,
                    "date_range": [date_start, date_end],
                    "historical_comparison": historical_comparison,
                },
                lambda: save_report_draft(
                    conn,
                    run_id,
                    query,
                    category=category,
                    date_start=date_start,
                    date_end=date_end,
                    analysis_criteria=run["analysis_criteria"],
                    campaign_context=run["campaign_context"],
                    historical_comparison=historical_comparison,
                ),
            )
        )
        record_workflow_event(
            conn, run_id, "analysis", {"report_ids": report_ids}
        )
        conn.execute(
            "UPDATE research_runs SET status = 'completed' WHERE run_id = ?",
            (run_id,),
        )
        conn.commit()
        return {
            "run_id": run_id,
            "record_ids": record_ids,
            "fallback_record_ids": fallback_record_ids,
            "cleaned_records": len(cleaned),
            "matched_records": len(matches),
            "report_ids": report_ids,
            "historical_comparison": historical_comparison,
            "date_scope_fallback": date_scope_fallback,
            "date_scope_warning": date_scope_warning,
            "status": "completed",
        }
    except Exception:
        # Herhangi bir aşama başarısız olursa koşuyu failed olarak işaretler ve hatayı yeniden yükseltir.
        conn.execute(
            "UPDATE research_runs SET status = 'failed' WHERE run_id = ?",
            (run_id,),
        )
        conn.commit()
        raise


# Katman: geriye dönük workflow alias'ı. Bağlantı, koşu ve aynı opsiyonel toplama parametrelerini alır.
# Dönüş: run_research_workflow sonuç sözlüğü; ayrı bir iş akışı veya yazma davranışı üretmez.
def rank_run_records(
    conn: sqlite3.Connection,
    run_id: str,
    priority_mode: str = "dengeli",
) -> dict[str, Any]:
    """Return de-duplicated price, rating, and weighted-value top tens for a run."""
    normalized_priority = priority_mode.strip().casefold()
    # Üç öncelik modu aynı 0–100 bileşenleri farklı ağırlıklarla birleştirir.
    score_weights = {
        "dengeli": {"price": 1 / 3, "rating": 1 / 3, "confidence": 1 / 3},
        "fiyat_odakli": {"price": 0.6, "rating": 0.2, "confidence": 0.2},
        "puan_odakli": {"price": 0.2, "rating": 0.6, "confidence": 0.2},
    }
    if normalized_priority not in score_weights:
        raise ValueError(
            "Öncelik modu dengeli, fiyat_odakli veya puan_odakli olmalıdır."
        )
    run = conn.execute(
        """
        SELECT researcher_query, selected_sources, selected_category,
               date_range_start, date_range_end
        FROM research_runs
        WHERE run_id = ?
        """,
        (run_id,),
    ).fetchone()
    if run is None:
        raise ValueError(f"Araştırma koşusu bulunamadı: {run_id}")

    rows_query = """
        SELECT record_id, canonical_id, raw_title, raw_brand, raw_model,
               raw_variant, price, currency, rating_avg, source_name,
               source_url, fetched_at, review_status, match_confidence,
               missing_duplicate_flag, data_quality_flags
        FROM raw_product_records
        WHERE run_id = ?
    """
    row_params: list[Any] = [run_id]
    if run["selected_category"]:
        rows_query += " AND LOWER(raw_category) = LOWER(?)"
        row_params.append(run["selected_category"])
    rows = conn.execute(rows_query, row_params).fetchall()
    # Sıralama ajan raporlarıyla aynı ortak tarih aralığı/yedek kapsam kararını kullanır.
    # Yinelenenler ajan raporunda zaten dışlandığından, tarih yedeği kararı aynı geçerli kayıtlarla alınır.
    date_scope_rows = [
        row
        for row in rows
        if row["missing_duplicate_flag"]
        not in {"duplicate", "missing_and_duplicate"}
    ]
    _date_scoped_rows, date_scope_fallback = agents._apply_run_date_scope(
        date_scope_rows,
        run["date_range_start"],
        run["date_range_end"],
    )
    date_scope_warning = (
        agents._date_scope_warning(
            run["date_range_start"],
            run["date_range_end"],
        )
        if date_scope_fallback
        else None
    )
    price_candidates: list[dict[str, Any]] = []
    quality_candidates: list[dict[str, Any]] = []
    excluded_records: list[dict[str, Any]] = []
    pending_review_records: list[dict[str, Any]] = []

    for row in rows:
        record = dict(row)
        source_name = str(record["source_name"] or "").strip()
        _site_domain, standard_source_name = resolve_site_name(source_name)
        fetched_at = str(record["fetched_at"] or "")
        observation_day = fetched_at[:10]
        review_status = str(record["review_status"] or "unknown")
        flags = record["data_quality_flags"]
        try:
            flags = json.loads(flags or "[]") if isinstance(flags, str) else flags or []
        except (TypeError, json.JSONDecodeError):
            flags = []
        if not isinstance(flags, list):
            flags = []

        shared_reasons: list[str] = []
        if not str(record["raw_title"] or "").strip():
            shared_reasons.append("Ürün adı eksik")
        if not standard_source_name:
            shared_reasons.append("Kaynak site bilgisi eksik")
        if not str(record["source_url"] or "").strip():
            shared_reasons.append("Kaynak bağlantısı eksik")
        if not observation_day:
            shared_reasons.append("Gözlem tarihi eksik")
        else:
            try:
                date.fromisoformat(observation_day)
            except ValueError:
                shared_reasons.append("Gözlem tarihi geçersiz")
        if not date_scope_fallback:
            if run["date_range_start"] and observation_day < run["date_range_start"]:
                shared_reasons.append("Seçili tarih aralığının öncesinde")
            if run["date_range_end"] and observation_day > run["date_range_end"]:
                shared_reasons.append("Seçili tarih aralığının sonrasında")
        if record["missing_duplicate_flag"] in {"duplicate", "missing_and_duplicate"}:
            shared_reasons.append("Yinelenen kayıt")
        if isinstance(flags, list) and "duplicate_in_run" in flags:
            shared_reasons.append("Yinelenen kayıt")
        if review_status == "analyst_rejected":
            shared_reasons.append("Analist tarafından reddedildi")
        out_of_scope = any(
            reason in shared_reasons
            for reason in {
            "Gözlem tarihi geçersiz",
                "Seçili tarih aralığının öncesinde",
                "Seçili tarih aralığının sonrasında",
                "Yinelenen kayıt",
                "Analist tarafından reddedildi",
            }
        )

        try:
            price = float(record["price"]) if record["price"] is not None else None
        except (TypeError, ValueError, OverflowError):
            price = None
        valid_price = price is not None and math.isfinite(price) and price > 0

        try:
            quality_score = (
                float(record["rating_avg"])
                if record["rating_avg"] is not None
                else None
            )
        except (TypeError, ValueError, OverflowError):
            quality_score = None
        valid_quality = (
            quality_score is not None
            and math.isfinite(quality_score)
            and 0 <= quality_score <= 5
        )
        fallback_source_run_id = next(
            (
                flag.partition(":")[2]
                for flag in flags
                if isinstance(flag, str)
                and flag.startswith("historical_fallback_from_run:")
            ),
            None,
        )

        result_row = {
            "record_id": record["record_id"],
            "canonical_id": record["canonical_id"],
            "raw_title": str(record["raw_title"] or "").strip(),
            "raw_brand": record["raw_brand"],
            "raw_model": record["raw_model"],
            "raw_variant": record["raw_variant"],
            "price": price,
            "currency": str(record["currency"] or "TRY").strip().upper(),
            "quality_score": quality_score,
            "source_name": standard_source_name,
            "source_url": record["source_url"],
            "fetched_at": fetched_at,
            "review_status": review_status,
            "match_confidence": record["match_confidence"],
            "data_quality_flags": flags,
            "data_confidence_score": _record_confidence_score(
                {
                    **record,
                    "data_quality_flags": flags,
                    "source_url": record["source_url"],
                    "review_status": review_status,
                }
            ),
            "is_database_fallback": "historical_database_fallback" in flags,
            "fallback_source_run_id": fallback_source_run_id,
        }

        reasons = list(dict.fromkeys(shared_reasons))
        if not valid_price:
            reasons.append("Fiyat tablosuna alınmadı: geçerli fiyat verisi yok")
        if not valid_quality:
            reasons.append("Kalite tablosuna alınmadı: geçerli puan/kalite verisi yok")
        # Tek metriği bulunan kayıt sıralamada kendi metriğiyle yer alır; burada yalnızca
        # fiyatı da puanı da bulunmayanlar eksik veri kuyruğuna eklenir.
        if not valid_price and not valid_quality:
            excluded_records.append(
                {
                    **result_row,
                    "exclusion_reasons": " · ".join(reasons),
                }
            )

        if review_status == "needs_review" and not out_of_scope:
            pending_review_records.append(result_row)
        if shared_reasons:
            continue
        if valid_price:
            price_candidates.append(result_row)
        if valid_quality:
            quality_candidates.append(result_row)

    candidate_records = {
        item["record_id"]: item
        for item in [*price_candidates, *quality_candidates]
    }
    product_candidates = _deduplicate_product_candidates(
        list(candidate_records.values())
    )
    price_ranges: dict[str, tuple[float, float]] = {}
    # Eksik puan/fiyat bileşeni ortalamadan çıkarılır; kalan ağırlıklar yeniden normalize edilir.
    for product in product_candidates:
        if product["lowest_price"] is None:
            continue
        currency = str(
            product.get("lowest_price_currency") or product.get("currency") or "TRY"
        )
        current_range = price_ranges.get(currency)
        if current_range is None:
            price_ranges[currency] = (
                product["lowest_price"],
                product["lowest_price"],
            )
        else:
            price_ranges[currency] = (
                min(current_range[0], product["lowest_price"]),
                max(current_range[1], product["lowest_price"]),
            )

    weights = score_weights[normalized_priority]
    for product in product_candidates:
        price_advantage = None
        if product["lowest_price"] is not None:
            currency = str(
                product.get("lowest_price_currency")
                or product.get("currency")
                or "TRY"
            )
            minimum, maximum = price_ranges[currency]
            price_advantage = (
                100.0
                if maximum == minimum
                else (maximum - product["lowest_price"])
                / (maximum - minimum)
                * 100
            )
        rating_score = (
            min(100.0, max(0.0, product["rating_score"] * 20))
            if product["rating_score"] is not None
            else None
        )
        confidence_score = product["data_confidence_score"]
        score_parts = [
            (price_advantage, weights["price"]),
            (rating_score, weights["rating"]),
            (confidence_score, weights["confidence"]),
        ]
        available_parts = [
            (score, weight)
            for score, weight in score_parts
            if score is not None
        ]
        total_weight = sum(weight for _score, weight in available_parts)
        product["price_advantage_score"] = (
            round(price_advantage, 2) if price_advantage is not None else None
        )
        product["normalized_rating_score"] = (
            round(rating_score, 2) if rating_score is not None else None
        )
        product["deger_skoru"] = round(
            sum(score * weight for score, weight in available_parts) / total_weight,
            2,
        )

    price_candidates = []
    quality_candidates = []
    for product in product_candidates:
        if product["has_price"]:
            price_candidates.append(
                {
                    **product,
                    "record_id": product["lowest_price_record_id"],
                    "source_name": product["lowest_price_source_name"],
                    "source_url": product["lowest_price_source_url"],
                    "price": product["lowest_price"],
                    "currency": (
                        product.get("lowest_price_currency")
                        or product.get("currency")
                        or "TRY"
                    ),
                    "fetched_at": next(
                        (
                            item["fetched_at"]
                            for item in product["price_options"]
                            if item["record_id"] == product["lowest_price_record_id"]
                        ),
                        product["fetched_at"],
                    ),
                }
            )
        if product["has_rating"]:
            quality_candidates.append(
                {
                    **product,
                    "record_id": product["rating_record_id"],
                    "source_name": product["rating_source_name"],
                    "source_url": product["rating_source_url"],
                    "fetched_at": product["rating_fetched_at"],
                    "quality_score": product["rating_score"],
                }
            )
    price_candidates.sort(
        key=lambda item: (
            item["lowest_price"],
            item["source_name"].casefold(),
            item["fetched_at"],
            item["record_id"],
        )
    )
    quality_candidates.sort(
        key=lambda item: (
            -item["quality_score"],
            -item["data_confidence_score"],
            item["source_name"].casefold(),
            item["fetched_at"],
            item["record_id"],
        )
    )
    product_candidates.sort(
        key=lambda item: (
            -item["deger_skoru"],
            -item["data_confidence_score"],
            item["raw_title"].casefold(),
            item["record_id"],
        )
    )

    if rows and not price_candidates:
        logger.warning(
            "Koşuda sıralanabilir fiyat yok: run_id=%s kayıt=%d tarih_yedeği=%s",
            run_id,
            len(rows),
            date_scope_fallback,
        )
    if rows and not quality_candidates:
        logger.warning(
            "Koşuda sıralanabilir puan yok: run_id=%s kayıt=%d tarih_yedeği=%s",
            run_id,
            len(rows),
            date_scope_fallback,
        )

    def top_ten(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Sıralı adayların ilk onuna birden başlayan sıra numarası ekler."""
        return [
            {"rank": index, **item}
            for index, item in enumerate(items[:10], start=1)
        ]

    historical_comparison = agents.compare_query_history(conn, run_id)
    return {
        "price_rankings": top_ten(price_candidates),
        "quality_rankings": top_ten(quality_candidates),
        "value_rankings": top_ten(product_candidates),
        "priority_mode": normalized_priority,
        "score_weights": weights,
        "excluded_records": excluded_records,
        "pending_review_records": pending_review_records,
        "total_records": len(rows),
        "date_range_start": run["date_range_start"],
        "date_range_end": run["date_range_end"],
        "date_scope_fallback": date_scope_fallback,
        "date_scope_warning": date_scope_warning,
        "historical_comparison": historical_comparison,
    }


def run_workflow(
    conn: sqlite3.Connection,
    run_id: str,
    *,
    collect: bool = False,
    max_results: int = 6,
) -> dict[str, Any]:
    """Eski workflow giriş noktasını doğrudan uyumluluk yönlendirmesi olarak korur."""
    # Önceki çağrı noktaları için ana workflow fonksiyonuna uyumlu yönlendirme sağlar.
    return run_research_workflow(
        conn, run_id, collect=collect, max_results=max_results
    )
