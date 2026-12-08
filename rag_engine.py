"""Agent/Workflow Katmanı için RAG kanıt erişimi ve rapor taslağı desteği.

Bu modül bağımsız bir mimari katmanı değildir: kaynaklı kanıtı uzman analizlerine
ve workflow rapor aşamasına sunar; URL ve zaman damgalarını korur.
"""

import json
import re
import sqlite3
from typing import Any

import agents
from llm_client import generate_grounded_summary


# Yaygın bağlaçlar ve araştırma şablonları arama puanında ürün ayırt edici kelime sayılmaz.
_RAG_QUERY_STOP_WORDS = frozenset(
    {
        "ve", "ile", "için", "icin", "bir", "bu", "şu", "su", "mi", "mı", "mu", "mü",
        "en", "çok", "cok", "fiyat", "fiyatı", "fiyati", "ürün", "urun", "model",
        "yorum", "inceleme", "araştır", "arastir", "araştırma", "arastirma",
        "karşılaştır", "karsilastir",
    }
)


# Katman: RAG kanıt erişimi. Sorgu, DB bağlantısı ve opsiyonel kategori/tarih/sınır filtrelerini alır.
# Dönüş: ürün kayıtları ile doğrudan bağlı yorumları ayrı listeler; kaynak URL ve zaman damgalarını korur.
def retrieve_relevant_evidence(
    conn: sqlite3.Connection,
    query: str,
    *,
    category: str | None = None,
    date_start: str | None = None,
    date_end: str | None = None,
    limit: int = 100,
) -> dict[str, list[dict[str, Any]]]:
    """Kapsama uyan ürün kayıtlarını ve doğrudan bağlı yorumlarını getirir."""
    # Parametreli SQL ile metin/kategori/tarih kapsamını uygular; üst sınır kayıt sayısını kısıtlar.
    # Sorgu terimleri, kategori ve tarih sınırları SQL parametreleriyle güvenli filtrelenir.
    # Noktalama ayıklanır, tekrarlar ve genel sözcükler çıkarılır; eşleşme skoru ayırt edici terimlerle kurulur.
    raw_terms = re.findall(r"[^\W_]{2,}", query.casefold())
    meaningful_terms = [
        term
        for term in dict.fromkeys(raw_terms)
        if term not in _RAG_QUERY_STOP_WORDS
    ]
    terms = (meaningful_terms or list(dict.fromkeys(raw_terms)))[:8]
    base_filters: list[str] = []
    base_params: list[Any] = []
    match_score_clauses: list[str] = []
    match_score_params: list[str] = []
    if terms:
        search_clauses: list[str] = []
        for term in terms:
            pattern = f"%{term}%"
            term_clause = (
                "(r.raw_title LIKE ? OR r.raw_brand LIKE ? OR r.raw_model LIKE ? "
                "OR r.raw_variant LIKE ? OR r.raw_category LIKE ? "
                "OR cp.canonical_name LIKE ? OR cp.brand LIKE ? OR cp.model LIKE ?)"
            )
            search_clauses.append(term_clause)
            match_score_clauses.append(
                f"CASE WHEN {term_clause} THEN 1 ELSE 0 END"
            )
            base_params.extend([pattern] * 8)
            match_score_params.extend([pattern] * 8)
        base_filters.append("(" + " OR ".join(search_clauses) + ")")
    if category:
        base_filters.append("(r.raw_category LIKE ? OR cp.category LIKE ?)")
        base_params.extend([f"%{category}%", f"%{category}%"])
    # Yinelenen veya eksik olarak işaretlenmiş ürün kayıtları hem ilk sorguda hem tarih yedeğinde dışarıda kalır.
    base_filters.append(
        "COALESCE(r.missing_duplicate_flag, 'none') "
        "NOT IN ('duplicate', 'missing_and_duplicate')"
    )
    # Tarih filtresi yedek sorgudan çıkarılabilsin diye temel ürün/kategori filtreleri ayrı tutulur.
    filters = list(base_filters)
    params = list(base_params)
    if date_start:
        filters.append("r.fetched_at >= ?")
        params.append(date_start)
    if date_end:
        filters.append("r.fetched_at <= ?")
        params.append(date_end + "T23:59:59.999999")
    # Ürün kayıt sorgusu aynı seçili kapsama önce tarihli, sonra gerekirse tarihsiz uygulanır.
    # Her terim en fazla bir puan verir; birden çok terim eşleşen kayıtlar üst sıralara çıkar.
    match_score_expression = " + ".join(match_score_clauses) or "0"
    records_query = """
        SELECT r.record_id, r.product_id, r.canonical_id, r.raw_title,
               r.raw_brand, r.raw_model, r.raw_variant, r.raw_category,
               r.price, r.currency, r.stock_status, r.rating_avg, r.review_count,
               r.source_name, r.source_url,
               r.fetched_at, r.match_confidence, cp.canonical_name
        FROM raw_product_records r
        LEFT JOIN canonical_products cp ON cp.canonical_id = r.canonical_id
    """
    result_limit = max(1, min(limit, 500))
    where_clause = "WHERE " + " AND ".join(filters) if filters else ""
    rows = conn.execute(
        f"{records_query} {where_clause} "
        f"ORDER BY {match_score_expression} DESC, r.fetched_at DESC LIMIT ?",
        [*params, *match_score_params, result_limit],
    ).fetchall()
    # Seçilen aralıkta eşleşme bulunmadıysa aynı sorgu/kategori kayıtlarının tarihli koşu verisi korunur.
    date_scope_fallback = False
    if not rows and (date_start or date_end):
        base_where_clause = (
            "WHERE " + " AND ".join(base_filters) if base_filters else ""
        )
        fallback_rows = conn.execute(
            f"{records_query} {base_where_clause} "
            f"ORDER BY {match_score_expression} DESC, r.fetched_at DESC LIMIT ?",
            [*base_params, *match_score_params, result_limit],
        ).fetchall()
        rows, _date_scope_fallback = agents._apply_run_date_scope(
            fallback_rows,
            date_start,
            date_end,
        )
    records = [dict(row) for row in rows]
    record_ids = [record["record_id"] for record in records]
    reviews: list[dict[str, Any]] = []
    # Yorumlar sadece bulunan ürün kayıtlarına bağlanır; böylece kaynak zinciri korunur.
    if record_ids:
        placeholders = ",".join("?" for _ in record_ids)
        review_filters = [f"record_id IN ({placeholders})"]
        review_params: list[Any] = list(record_ids)
        if date_start:
            review_filters.append("COALESCE(review_date, fetched_at) >= ?")
            review_params.append(date_start)
        if date_end:
            review_filters.append("COALESCE(review_date, fetched_at) <= ?")
            review_params.append(date_end + "T23:59:59.999999")
        review_rows = conn.execute(
            f"""
            SELECT review_id, record_id, canonical_id, source_name, source_url,
                   review_text, rating, review_date, fetched_at, extracted_aspects
            FROM product_reviews
            WHERE {" AND ".join(review_filters)}
            ORDER BY COALESCE(review_date, fetched_at) DESC
            """,
            review_params,
        ).fetchall()
        reviews = [dict(row) for row in review_rows]
    # Var olan RAG kanıt sözleşmesi korunur; kapsam uyarısı rapor taslağında kayıt tarihlerinden hesaplanır.
    return {"records": records, "reviews": reviews}


def _historical_comparison_text(
    comparison: dict[str, Any] | None,
) -> str:
    """Render an optional stored-run comparison without implying current-source proof."""
    if comparison is None:
        return ""
    # Bu özet yalnızca veritabanındaki önceki koşudan gelir; canlı kaynak alıntısı gibi sunulmaz.
    percent_change = comparison.get("average_price_change_percent")
    currency = comparison.get("currency") or "ortak para birimi"
    if percent_change is None:
        price_text = "ortak ürün/para biriminde karşılaştırılabilir fiyat yok"
    else:
        price_text = (
            f"{comparison.get('comparable_product_count', 0)} ortak ürün için "
            f"ortalama fiyat değişimi %{percent_change:+.2f}"
        )
    lowest_difference = comparison.get("lowest_price_difference")
    if lowest_difference is not None:
        price_text += f"; en düşük fiyat farkı {lowest_difference:+.2f} {currency}"
    source_changes = []
    added_sources = comparison.get("added_sources") or []
    removed_sources = comparison.get("removed_sources") or []
    if added_sources:
        source_changes.append("yeni kaynaklar: " + ", ".join(added_sources))
    if removed_sources:
        source_changes.append("artık görünmeyen kaynaklar: " + ", ".join(removed_sources))
    if not source_changes:
        source_changes.append("kaynak kümesinde belirgin değişiklik yok")
    return (
        f"Geçmiş koşu karşılaştırması (koşu {comparison.get('previous_run_id')}): "
        f"{price_text} ({currency}); {'; '.join(source_changes)}. "
        "Bu değerler veritabanındaki önceki tamamlanmış koşudan hesaplanmıştır."
    )


# Katman: RAG rapor taslağı üretimi. Sorgu ve opsiyonel kapsam/analist bağlamını alır.
# Dönüş: taslak metni, birleşik kanıt referansları ve ham kanıt listelerini içeren sözlük.
# Model çıktısı kaynak kanıtı yerine geçmez; yoksa yerel fallback ile URL/tarih atıfları kullanılır.
def build_report_draft(
    conn: sqlite3.Connection,
    query: str,
    *,
    category: str | None = None,
    date_start: str | None = None,
    date_end: str | None = None,
    analysis_criteria: str | None = None,
    campaign_context: str | None = None,
    historical_comparison: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Rapor taslağı oluşturur ve hazırlarken kullanılan kanıt kayıtlarını korur."""
    # Ürün ve yorum kayıtlarını taslak için ortak, tarihli kanıt listesine dönüştürür.
    evidence = retrieve_relevant_evidence(
        conn,
        query,
        category=category,
        date_start=date_start,
        date_end=date_end,
    )
    records = evidence["records"]
    reviews = evidence["reviews"]
    # Kayıt listesi zaten yedeklenmiş olabilir; ortak yardımcı bu durumu aynı tarihlerden tekrar belirler.
    _scoped_records, date_scope_fallback = agents._apply_run_date_scope(
        records,
        date_start,
        date_end,
    )
    date_scope_warning = (
        agents._date_scope_warning(date_start, date_end)
        if date_scope_fallback
        else None
    )
    history_text = _historical_comparison_text(historical_comparison)
    # Ürün ve yorum referansları aynı raporda URL/tarih bilgileriyle saklanır.
    evidence_refs = [
        {
            "record_id": record["record_id"],
            "canonical_id": record["canonical_id"],
            "source_name": record["source_name"],
            "source_url": record["source_url"],
            "fetched_at": record["fetched_at"],
            "price": record["price"],
            "currency": record["currency"],
            "stock_status": record["stock_status"],
            "rating_avg": record["rating_avg"],
            "review_count": record["review_count"],
        }
        for record in records
    ]
    evidence_refs.extend(
        {
            "review_id": review["review_id"],
            "record_id": review["record_id"],
            "source_name": review["source_name"],
            "source_url": review["source_url"],
            "review_date": review["review_date"],
            "fetched_at": review["fetched_at"],
            "review_text": review["review_text"],
            "rating": review["rating"],
        }
        for review in reviews
    )
    # Kanıt yokken model çağrısı yapmadan açık bir taslak ve boş referans listesi döndürür.
    if not evidence_refs:
        # Kanıt yoksa uyarı, sonuç boş görünse bile seçilen dönem uyuşmazlığını belirtir.
        empty_draft = (
            "Seçilen ürün, kategori ve tarih aralığı için veritabanında kanıt bulunamadı."
        )
        if date_scope_warning:
            empty_draft = f"{date_scope_warning}\n{empty_draft}"
        return {
            "draft": (
                empty_draft + (f"\n\n{history_text}" if history_text else "")
            ),
            "evidence_refs": [],
            "evidence": evidence,
            "historical_comparison": historical_comparison,
        }

    fallback = (
        f"İlgili ürün kayıtları: {len(records)}; doğrudan bağlı müşteri yorumları: "
        f"{len(reviews)}. Yalnızca aşağıdaki kayıtlı kanıtlardan çıkarım yapılmalıdır."
    )
    # Model özeti yalnızca sağlanan kanıtla sınırlandırılır; bağlamın kaynak kanıtı olmadığı belirtilir.
    summary = generate_grounded_summary(
        prompt=(
            "Önce kanıtların araştırma sorusuyla ilgisini ve kapsamını değerlendir; "
            "yetersiz veya çelişkili kanıtı açıkça belirt. Araştırma sorusunu ürün "
            "kayıtları, fiyat/stok tarihçesi ve yorum kanıtlarına dayanarak taslak "
            "olarak yanıtla. Kaynak URL'si ve kayıt tarihini koru; kanıtın "
            "desteklemediği sonuçları çıkarma. "
            + (
                f"Analiz ölçütleri: {analysis_criteria}. "
                if analysis_criteria
                else ""
            )
            + (
                "Aşağıdaki kampanya bağlamı analistin girdisidir; kaynak kanıtı değil, "
                f"doğrulanmış kampanya olgusu olarak sunma: {campaign_context}"
                if campaign_context
                else ""
            )
            + (
                " Önceki tamamlanmış koşuyla veritabanından hesaplanan karşılaştırmayı "
                "ayrı bir tarihsel metrik olarak aktar; güncel kaynak kanıtı gibi sunma: "
                f"{history_text}"
                if history_text
                else ""
            )
        ),
        evidence_payload=(
            evidence_refs
            + (
                # Tarihsel metrik kanıt kayıtlarından ayrı türlenir; kaynak URL'si gibi gösterilmez.
                [
                    {
                        "evidence_type": "database_historical_comparison",
                        **historical_comparison,
                    }
                ]
                if historical_comparison
                else []
            )
        ),
        fallback_summary=fallback,
    )
    # Üretken özet, tarih uyuşmazlığı uyarısını silemesin diye sonuç metnine kaynaklı sabit not eklenir.
    if date_scope_warning:
        summary = f"{date_scope_warning}\n\n{summary}"
    if analysis_criteria:
        summary += f"\nAnaliz ölçütü: {analysis_criteria}"
    if campaign_context:
        summary += (
            "\nAnalist kampanya bağlamı (kaynak kanıtı değildir): "
            + campaign_context
        )
    if history_text:
        summary += f"\n\n{history_text}"
    # Rapor sonuna her kanıt için kaynak ve tarih satırı ekler; tekrarları tekilleştirir.
    # Alıntı yorum metni yalnızca gösterim için 300 karakterle kesilir.
    citation_lines = []
    for item in evidence_refs:
        citation = (
            f"- {item.get('fetched_at') or item.get('review_date') or 'tarih yok'} — "
            f"{item.get('source_name') or 'kaynak'} — "
            f"{item.get('source_url') or 'URL yok'}"
        )
        if item.get("review_text"):
            citation += f" — Yorum kanıtı: \"{item['review_text'][:300]}\""
        citation_lines.append(citation)
    draft = (
        f"{summary}\n\nKanıt kaynakları ve tarihleri:\n"
        + "\n".join(dict.fromkeys(citation_lines))
    )
    return {
        "draft": draft,
        "evidence_refs": evidence_refs,
        "evidence": evidence,
        "historical_comparison": historical_comparison,
    }


# Katman: RAG raporu kalıcılaştırma. Koşu/sorgu ve kapsam parametrelerini alır.
# Dönüş: rapor kimliği; farklı URL sayısı ikiden azsa kanıt durumu insufficient olarak insan incelemesine bırakılır.
def save_report_draft(
    conn: sqlite3.Connection,
    run_id: str,
    query: str,
    *,
    category: str | None = None,
    date_start: str | None = None,
    date_end: str | None = None,
    analysis_criteria: str | None = None,
    campaign_context: str | None = None,
    historical_comparison: dict[str, Any] | None = None,
) -> str:
    """Kaynaklı taslağı mevcut kanıt yeterliliği durumuyla birlikte saklar."""
    # Taslağın bağımsız URL sayısını ölçüp kanıt yeterliliğini insan incelemesine kaydeder.
    from agents import _save_or_update_pending_analysis_report

    result = build_report_draft(
        conn,
        query,
        category=category,
        date_start=date_start,
        date_end=date_end,
        analysis_criteria=analysis_criteria,
        campaign_context=campaign_context,
        historical_comparison=historical_comparison,
    )
    # Aynı URL'yi tekrarlayan kayıtlar bağımsız kaynak sayılmaz; yeterlilik URL sayısıyla ölçülür.
    distinct_sources = {
        item.get("source_url")
        for item in result["evidence_refs"]
        if item.get("source_url")
    }
    return _save_or_update_pending_analysis_report(
        conn,
        run_id,
        "research_rag",
        result["draft"],
        result["evidence_refs"],
        "sufficient" if len(distinct_sources) >= 2 else "insufficient",
        (
            "Yayın taslağı için en az 2 bağımsız kaynak kanıtı önerilir."
            if len(distinct_sources) < 2
            else None
        ),
    )
