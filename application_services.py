"""Katman 1 — Kanallar için uygulama cephesi.

Komut satırı ve mevcut çağıranlar için kararlı giriş noktalarını sunar; temel
veri, ajan ve workflow kurallarını ilgili katmanlara yönlendirir.
"""

import argparse
import json
import math  # Değerlendirme oranlarında sonsuz ve NaN sayıları güvenle dışlar.
import sqlite3
from datetime import date
from urllib.parse import urlparse  # Kanıt URL'sinin HTTP(S) kaynağı olup olmadığını doğrular.

import agents
import database

DB_PATH = database.DB_PATH
SCHEMA_SQL = database.SCHEMA_SQL


# Boş veya genel yer tutucular ürün alanı dolu görünse bile değerlendirmede geçerli sayılmaz.
_EVALUATION_PLACEHOLDERS = frozenset(
    {
        "",
        "none",
        "null",
        "unknown",
        "bilinmiyor",
        "bilinmeyen",
        "bilinmeyen ürün",
        "n/a",
        "na",
        "urun",
        "ürün",
        "product",
        "tbd",
        "başlık yok",
        "not available",
        "undefined",
    }
)
# Stok tamlığı yalnızca toplayıcının tanıdığı ve raporlanabilir durum kodlarını kabul eder.
_EVALUATION_STOCK_STATUSES = frozenset({"in_stock", "out_of_stock", "preorder"})


def _is_valid_evaluation_text(value: object) -> bool:
    """Metriklerde boş veya yer tutucu ürün/kaynak metnini geçersiz kabul eder."""
    # Sayısal/boş değerleri geçerli göstermeden, yer tutucuları ve aşırı uzun kazınmış metni eler.
    if not isinstance(value, str):
        return False
    normalized = value.strip().casefold()
    return (
        normalized not in _EVALUATION_PLACEHOLDERS
        and len(normalized) <= 500
        and any(character.isalnum() for character in normalized)
    )


def _is_valid_evaluation_price(value: object) -> bool:
    """Metrikler için sonlu, pozitif ve makul üst sınır içindeki fiyatı doğrular."""
    # SQLite'tan gelen metin/sayı değerini güvenle okur; bozuk, sonsuz ve uç fiyatları dışlar.
    if isinstance(value, bool):
        return False
    try:
        price = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(price) and 0 < price <= 10_000_000


def _is_valid_evidence_reference(
    reference: object,
    known_sources: dict[str, str],
) -> bool:
    """Rapor kanıtını yalnızca koşuda kayıtlı kimlik ve ona ait HTTP(S) URL varsa sayar."""
    # Serbest metin, uydurma kimlik veya kayıttaki kaynakla uyuşmayan URL oranı yükseltemez.
    if not isinstance(reference, dict):
        return False
    reference_id = reference.get("record_id") or reference.get("review_id")
    source_url = reference.get("source_url")
    if (
        not isinstance(reference_id, str)
        or not reference_id.strip()
        or not isinstance(source_url, str)
        or known_sources.get(reference_id) != source_url.strip()
    ):
        return False
    try:
        parsed_url = urlparse(source_url.strip())
        hostname = parsed_url.hostname
    except ValueError:
        return False
    return (
        parsed_url.scheme.lower() in {"http", "https"}
        and bool(hostname)
        and isinstance(reference_id, str)
        and bool(reference_id.strip())
    )


# Aşağıdaki arayüz fonksiyonları mevcut çağrı noktalarını veritabanı/ajan katmanına yönlendirir.
# Katman: uygulama/DB cephe işlevi. İsteğe bağlı SQLite dosya yolunu alır.
# Dönüş: database katmanının hazırladığı bağlantı; çağrı noktalarının mevcut DB API'sini korur.
def get_conn(db_path=DB_PATH) -> sqlite3.Connection:
    """Ortak başlatıcıyı kullanarak uygulama veritabanını açar."""
    return database.init_db(db_path)


# Katman: geriye uyumlu DB başlatma arayüzü. Dosya yolunu alır; hazır SQLite bağlantısı döndürür.
def init_db(db_path=DB_PATH) -> sqlite3.Connection:
    """Eski veritabanı başlatma giriş noktasını korur."""
    # Eski ana modül arayüzünü koruyarak ortak DB başlatıcısını çağırır.
    return get_conn(db_path)


# Katman: geriye uyumlu zaman arayüzü. Girdi almaz; database katmanının UTC ISO-8601 metnini döndürür.
def now_iso() -> str:
    """Ortak veritabanı katmanının UTC zaman damgası biçimini döndürür."""
    # Zaman damgası üretimini veritabanı katmanında tek yerde tutar.
    return database.now_iso()


# Katman: koşu oluşturma cephesi. Sorgu, kaynaklar, tarih/kategori ve analist bağlamını alır.
# Dönüş: kalıcı araştırma koşusunun run_id'si; asıl doğrulama ve yazma database katmanındadır.
def create_research_run(
    conn: sqlite3.Connection,
    query: str,
    sources: list[str],
    date_start: str | None = None,
    date_end: str | None = None,
    category: str | None = None,
    analysis_criteria: str | None = None,
    campaign_context: str | None = None,
) -> str:
    """Veritabanı katmanı üzerinden araştırma koşusu oluşturup saklar."""
    # Araştırma koşusu oluşturma çağrısını aynı parametrelerle veritabanına aktarır.
    return database.create_research_run(
        conn,
        query,
        sources,
        date_start,
        date_end,
        category,
        analysis_criteria,
        campaign_context,
    )


# Katman: ham ürün yazma cephesi. Koşu/kaynak/URL, başlık/fiyat ve opsiyonel ürün alanlarını alır.
# Dönüş: yeni record_id; şema ve eksik/yinelenen işaretleri database.insert_raw_product'ta yönetilir.
def insert_raw_product(
    conn: sqlite3.Connection,
    run_id: str,
    source_name: str,
    source_url: str,
    raw_title: str,
    price: float | None,
    raw_brand: str | None = None,
    raw_model: str | None = None,
    raw_variant: str | None = None,
    raw_category: str | None = None,
    currency: str = "TRY",
    stock_status: str = "unknown",
    quality_flags: list[str] | None = None,
) -> str:
    """Ham ürün gözlemini veritabanı katmanı üzerinden saklar."""
    # Ham ürün eklemeyi mevcut veritabanı sözleşmesine yönlendirir.
    return database.insert_raw_product(
        conn,
        run_id,
        source_name,
        source_url,
        raw_title,
        price,
        raw_brand,
        raw_model,
        raw_variant,
        raw_category,
        currency,
        stock_status,
        quality_flags,
    )


# Katman: koşu kayıtlarını okuma. Bağlantı ve run_id alır; en yeni gözlem sıralı sözlük listesi döndürür.
def list_records_for_run(conn: sqlite3.Connection, run_id: str) -> list[dict]:
    """Bir koşunun ürün kayıtlarını en yeni gözlemden başlayarak döndürür."""
    # Seçilen koşunun ham kayıtlarını en yeni gözlemden başlayarak sözlük listesi verir.
    rows = conn.execute(
        """
        SELECT record_id, source_name, raw_title, price, currency, stock_status, fetched_at, review_status
        FROM raw_product_records
        WHERE run_id = ?
        ORDER BY fetched_at DESC
        """,
        (run_id,),
    ).fetchall()
    return [dict(row) for row in rows]


# Katman: ana modül uyumluluk cephesi. Opsiyonel metni alır; ajan normalizasyonunun sonucunu döndürür.
# Geriye uyumlu çağrı adı korunur; doğrudan agents aliası gereksiz sarmalayıcıyı kaldırır.
normalize_text = agents.normalize_text


# Katman: ana modül uyumluluk cephesi. Ham kaydı ve koşu içi yinelenen anahtar setini alır.
# Dönüş: ajan katmanının temizlenmiş kayıt sözlüğü; iş kuralı burada yinelenmez.
# Geriye uyumlu çağrı adı korunur; doğrudan agents aliası gereksiz sarmalayıcıyı kaldırır.
clean_and_flag_record = agents.clean_and_flag_record


# Katman: ana modül eşleştirme cephesi. Bağlantı ve ürün alanlarını alır.
# Dönüş: (canonical_id, güven skoru) ikilisi; gerçek eşleştirme agents katmanında yapılır.
# Geriye uyumlu çağrı adı korunur; doğrudan agents aliası gereksiz sarmalayıcıyı kaldırır.
get_or_create_canonical_product = agents.get_or_create_canonical_product


# Katman: geriye uyumlu workflow adımı. DB bağlantısı ve koşu kimliğini alır.
# Dönüş: ajan katmanının temizleme/eşleştirme sonuç listesi.
# Geriye uyumlu çağrı adı korunur; doğrudan agents aliası gereksiz sarmalayıcıyı kaldırır.
run_workflow_step = agents.run_workflow_step


# Katman: rapor yazma cephesi. Koşu/ajan metni ve kanıt referanslarını alır.
# Dönüş: rapor kimliği; kayıt ve varsayılan insan incelemesi durumu agents katmanında oluşturulur.
# Geriye uyumlu çağrı adı korunur; doğrudan agents aliası gereksiz sarmalayıcıyı kaldırır.
save_analysis_report = agents.save_analysis_report


# Katman: uzman ajan yönlendirmesi. DB bağlantısı ve koşu kimliğini alır.
# Dönüş: ürün-kategori analiz rapor kimliği; analiz agents katmanında yürütülür.
# Geriye uyumlu çağrı adı korunur; doğrudan agents aliası gereksiz sarmalayıcıyı kaldırır.
run_product_category_agent = agents.run_product_category_agent


# Katman: uzman ajan yönlendirmesi. DB bağlantısı ve koşu kimliğini alır.
# Dönüş: fiyat karşılaştırma rapor kimliği; fiyat değişikliği veya satın alma işlemi başlatmaz.
# Geriye uyumlu çağrı adı korunur; doğrudan agents aliası gereksiz sarmalayıcıyı kaldırır.
run_price_competitor_agent = agents.run_price_competitor_agent


# Katman: RAG kanıtı erişim cephesi. DB bağlantısı ve koşu kimliğini alır.
# Dönüş: koşu/kategori/tarih kapsamına uyan URL ve zaman damgalı yorum sözlükleri.
# Geriye uyumlu çağrı adı korunur; doğrudan agents aliası gereksiz sarmalayıcıyı kaldırır.
retrieve_evidence_reviews = agents.retrieve_evidence_reviews


# Katman: uzman ajan yönlendirmesi. DB bağlantısı ve koşu kimliğini alır.
# Dönüş: yorum/talep rapor kimliği; kanıt yetersizliği raporda görünür ve insan incelemesine bırakılır.
# Geriye uyumlu çağrı adı korunur; doğrudan agents aliası gereksiz sarmalayıcıyı kaldırır.
run_review_demand_rag_agent = agents.run_review_demand_rag_agent


# Katman: ana workflow cephesi. Bağlantı, run_id ve toplama/sonuç sınırı seçeneklerini alır.
# Dönüş: workflow durum ve kayıt/rapor kimliklerini içeren sözlük; dört aşama workflow katmanında yürür.
def run_research_workflow(
    conn: sqlite3.Connection,
    run_id: str,
    *,
    collect: bool = False,
    max_results: int = 6,
) -> dict:
    """Genel API'yi koruyarak tam araştırma workflow'unu ilgili modüle aktarır."""
    # Workflow modülünü gecikmeli içe aktararak bağımlılık döngüsünü önler.
    from workflow import run_research_workflow as execute_workflow

    return execute_workflow(
        conn, run_id, collect=collect, max_results=max_results
    )


def rank_research_records(conn: sqlite3.Connection, run_id: str) -> dict:
    """Araştırma koşusunun salt okunur fiyat ve puan ilk on görünümünü döndürür."""
    from workflow import rank_run_records

    return rank_run_records(conn, run_id)


# Katman: yorum yazma cephesi. Ürün kimliği, kaynak, yorum/puan ve tarih/aspect alanlarını alır.
# Dönüş: review_id; veri kalıcılığı database katmanına yönlendirilir.
def insert_product_review(
    conn: sqlite3.Connection,
    record_id: str,
    canonical_id: str | None,
    source_name: str,
    source_url: str,
    review_text: str,
    rating: int | None,
    review_date: str | None = None,
    aspects: list[dict] | None = None,
) -> str:
    """Ürün yorumunu ortak veritabanı katmanı üzerinden saklar."""
    # Ürün yorumu ekleme işlemini veritabanı katmanına yönlendirir.
    return database.insert_product_review(
        conn,
        record_id,
        canonical_id,
        source_name,
        source_url,
        review_text,
        rating,
        review_date,
        aspects,
    )


# Katman: insan onayı. Rapor kimliği, approved/edited/rejected kararı, not ve opsiyonel düzenlemeyi alır.
# Dönüş: None; rapor durumunu günceller ve ayrıca değiştirilemez analist eylemi izi yazar.
def review_analysis_report(
    conn: sqlite3.Connection,
    report_id: str,
    analyst_status: str,
    analyst_notes: str | None = None,
    edited_insight: str | None = None,
) -> None:
    """Analistin rapor kararını, notlarını ve varsa düzenlenmiş metni kaydeder."""
    # Analist kararını doğrular, rapor durumunu/notunu günceller ve karar izini kaydeder.
    if analyst_status not in {"approved", "edited", "rejected"}:
        raise ValueError("analyst_status 'approved', 'edited' veya 'rejected' olmalıdır.")

    # Düzenlenmiş içerik verilmemişse mevcut bulguyu korur; düzenleme yalnızca açıkça iletilirse uygulanır.
    cursor = conn.execute(
        """
        UPDATE analysis_reports
        SET analyst_status = ?,
            analyst_notes = ?,
            reviewed_at = ?,
            generated_insight = COALESCE(?, generated_insight)
        WHERE report_id = ?
        """,
        (analyst_status, analyst_notes, now_iso(), edited_insight, report_id),
    )
    if cursor.rowcount != 1:
        raise ValueError(f"Analiz raporu bulunamadı: {report_id}")
    conn.commit()
    database.record_analyst_action(
        conn, "analysis_report", report_id, analyst_status, analyst_notes
    )


# Katman: ürün eşleşmesi insan onayı. Kayıt kimliği, onay/red durumu ve analist notunu alır.
# Dönüş: None; insan kararını ürüne yazar ve ayrıca analist eylem geçmişine ekler.
def review_product_record(
    conn: sqlite3.Connection,
    record_id: str,
    review_status: str,
    analyst_notes: str | None = None,
) -> None:
    """Analistin ürün eşleşmesi onayını veya reddini kaydeder."""
    # Ürün eşleşmesi için analist onayı/reddi ve notunu kayda geçirir.
    if review_status not in {"analyst_approved", "analyst_rejected"}:
        raise ValueError("review_status 'analyst_approved' veya 'analyst_rejected' olmalıdır.")

    cursor = conn.execute(
        """
        UPDATE raw_product_records
        SET review_status = ?, analyst_notes = ?, reviewed_at = ?
        WHERE record_id = ?
        """,
        (review_status, analyst_notes, now_iso(), record_id),
    )
    if cursor.rowcount != 1:
        raise ValueError(f"Ürün kaydı bulunamadı: {record_id}")
    conn.commit()
    database.record_analyst_action(
        conn, "product_record", record_id, review_status, analyst_notes
    )


# Katman: paylaşım kapısı cephesi. Koşu, paylaşım durumu ve opsiyonel notu alır.
# Dönüş: None; tüm bekleyen kararları denetleyen database kuralına yönlendirir.
def set_report_share_status(
    conn: sqlite3.Connection,
    run_id: str,
    share_status: str,
    notes: str | None = None,
) -> None:
    """Veritabanı katmanının rapor paylaşım onay kapısını uygular."""
    # Rapor paylaşım kapısını veritabanı katmanındaki onay kurallarıyla yönetir.
    database.set_report_share_status(conn, run_id, share_status, notes)


# Katman: rapor sunum/veri hazırlama. Bağlantı ve run_id alır; kapsam, onaylı bulgular/kayıtlar ve bekleyenleri döndürür.
# Dışa aktarılabilir bulgular yalnızca approved/edited rapor ve uygun onaylı ürün kayıtlarıdır.
def build_approved_report(conn: sqlite3.Connection, run_id: str) -> dict:
    """Onaylı bulguları ve incelemede kalan kayıtları içeren rapor paketi oluşturur."""
    # Yalnızca onaylı rapor ve ürünleri, kalan inceleme kayıtlarıyla beraber paketler.
    run_row = conn.execute(
        "SELECT * FROM research_runs WHERE run_id = ?",
        (run_id,),
    ).fetchone()

    approved_reports = conn.execute(
        """
        SELECT report_id, agent_type, generated_insight, evidence_refs, analyst_status,
               analyst_notes, reviewed_at, evidence_status, evidence_notes
        FROM analysis_reports
        WHERE run_id = ? AND analyst_status IN ('approved', 'edited')
        """,
        (run_id,),
    ).fetchall()

    pending_records = conn.execute(
        """
        SELECT record_id, raw_title, match_confidence, review_status, data_quality_flags
        FROM raw_product_records
        WHERE run_id = ? AND review_status = 'needs_review'
        """,
        (run_id,),
    ).fetchall()
    approved_records = conn.execute(
        """
        SELECT record_id, product_id, canonical_id, raw_title, raw_brand, raw_model,
               raw_variant, raw_category, price, currency, stock_status, source_name,
               rating_avg, review_count, source_url, fetched_at, match_confidence,
               review_status, analyst_notes, reviewed_at
        FROM raw_product_records
        WHERE run_id = ? AND review_status IN ('analyst_approved', 'auto_approved')
        ORDER BY fetched_at DESC
        """,
        (run_id,),
    ).fetchall()

    return {
        "run": dict(run_row) if run_row else None,
        "approved_findings": [dict(r) for r in approved_reports],
        "approved_records": [dict(r) for r in approved_records],
        "remaining_needs_review_records": [dict(r) for r in pending_records],
    }

# Katman: kalite/metrik değerlendirme. Bağlantı ve koşu kimliğini alır; kapsamla filtrelenmiş KPI sözlüğü döndürür.
# Tamlık, eşleşme, fiyat değişimi, kanıt ve insan incelemesi oranları burada salt okunur hesaplanır.
def evaluate_run(conn: sqlite3.Connection, run_id: str) -> dict:
    """Veri kalitesi, eşleşme, kanıt ve workflow ölçütlerini salt okunur hesaplar."""
    # Seçili kategori/tarih kapsamındaki kalite, eşleşme, fiyat ve kanıt metriklerini hesaplar.
    run = conn.execute(
        """
        SELECT selected_category, date_range_start, date_range_end
        FROM research_runs WHERE run_id = ?
        """,
        (run_id,),
    ).fetchone()
    base_filters = ["run_id = ?"]
    base_params = [run_id]
    if run and run["selected_category"]:
        base_filters.append("LOWER(raw_category) = LOWER(?)")
        base_params.append(run["selected_category"])
    filters = list(base_filters)
    record_params = list(base_params)
    has_date_filter = False
    if run and run["date_range_start"]:
        filters.append("fetched_at >= ?")
        record_params.append(run["date_range_start"])
        has_date_filter = True
    if run and run["date_range_end"]:
        filters.append("fetched_at <= ?")
        record_params.append(run["date_range_end"] + "T23:59:59.999999")
        has_date_filter = True
    records_query = """
        SELECT record_id, canonical_id, raw_title, raw_brand, raw_model, raw_category,
               source_name, fetched_at, price, currency, stock_status, match_confidence, review_status, data_quality_flags,
               missing_duplicate_flag
        FROM raw_product_records
    """
    records = conn.execute(
        f"{records_query} WHERE {' AND '.join(filters)}",
        record_params,
    ).fetchall()
    date_scope_fallback = False
    if not records and has_date_filter:
        fallback_records = conn.execute(
            f"{records_query} WHERE {' AND '.join(base_filters)}",
            base_params,
        ).fetchall()
        for record in fallback_records:
            try:
                date.fromisoformat(str(record["fetched_at"] or "")[:10])
            except ValueError:
                continue
            date_scope_fallback = True
            break
        if date_scope_fallback:
            records = fallback_records
    historical_fallback_records = 0
    quality_flags_by_record: dict[str, set[str]] = {}
    valid_quality_flags_by_record: dict[str, bool] = {}
    for record in records:
        try:
            flags = json.loads(record["data_quality_flags"] or "[]")
        except (TypeError, json.JSONDecodeError):
            flags = None
        flags_are_valid = isinstance(flags, list) and all(
            isinstance(flag, str) for flag in flags
        )
        quality_flags_by_record[record["record_id"]] = (
            set(flags) if flags_are_valid else set()
        )
        valid_quality_flags_by_record[record["record_id"]] = flags_are_valid
        # Bozuk bayrak metni kalite iddialarını doğrulamaz; geçerli tarihsel bayrak ayrıca sayılır.
        if flags_are_valid and "historical_database_fallback" in flags:
            historical_fallback_records += 1

    reviews = retrieve_evidence_reviews(conn, run_id)

    reports = conn.execute(
        """
        SELECT report_id, agent_type, evidence_refs, analyst_status
        FROM analysis_reports
        WHERE run_id = ?
        """,
        (run_id,),
    ).fetchall()
    # Rapor kanıtı, mevcut koşudaki ürün/yorum kimlikleri ve saklanan kaynak URL'leriyle karşılaştırılır.
    evidence_source_rows = conn.execute(
        """
        SELECT record_id AS evidence_id, source_url
        FROM raw_product_records
        WHERE run_id = ?
        UNION ALL
        SELECT pr.review_id AS evidence_id, pr.source_url
        FROM product_reviews pr
        JOIN raw_product_records rpr ON rpr.record_id = pr.record_id
        WHERE rpr.run_id = ?
        """,
        (run_id, run_id),
    ).fetchall()
    known_evidence_sources = {
        row["evidence_id"]: row["source_url"]
        for row in evidence_source_rows
        if row["evidence_id"] and row["source_url"]
    }

    total_records = len(records)
    # Boş koşuda tüm oranları tanımlı sıfırlarla döndürür; bölme hatası oluşmaz.
    if total_records == 0:
        return {
            "run_id": run_id,
            "total_records": 0,
            "field_completeness_rate": 0.0,
            "avg_match_confidence": 0.0,
            "auto_approved_records": 0,
            "needs_review_records": 0,
            "matching_approval_rate": 0.0,
            "analyst_confirmed_match_accuracy": 0.0,
            "price_spread": 0.0,
            "price_change_capture_rate": 0.0,
            "price_change_groups": 0,
            "price_observation_groups": 0,
            "total_reviews_linked": 0,
            "evidence_backed_report_rate": 0.0,
            "insufficient_review_reports": 0,
            "workflow_review_rate": 0.0,
            "date_scope_fallback": date_scope_fallback,
            "historical_fallback_records": historical_fallback_records,
        }

    # Tamlık oranı yalnızca altı temel ürün alanının geçerli ve kalite işaretleriyle çelişmeyen değerlerini sayar.
    required_fields = (
        "raw_title",
        "raw_brand",
        "raw_model",
        "raw_category",
        "price",
        "stock_status",
    )
    filled_values = 0
    for record in records:
        record_id = record["record_id"]
        flags = quality_flags_by_record[record_id]
        # Bozuk kalite bayrağı JSON'u olan kaydın alanları doğrulanmış kabul edilmez.
        if not valid_quality_flags_by_record[record_id]:
            continue
        for field in required_fields:
            value = record[field]
            if field == "price":
                field_is_valid = (
                    _is_valid_evaluation_price(value)
                    and "missing_price" not in flags
                    and "invalid_price" not in flags
                )
            elif field == "stock_status":
                field_is_valid = (
                    isinstance(value, str)
                    and value.strip().casefold() in _EVALUATION_STOCK_STATUSES
                    and "missing_stock_status" not in flags
                )
            else:
                field_is_valid = (
                    _is_valid_evaluation_text(value)
                    and f"missing_{field.removeprefix('raw_')}" not in flags
                )
            if field_is_valid:
                filled_values += 1
    completeness_rate = filled_values / (total_records * len(required_fields))
    # Yinelenen kayıtları onay paydasından çıkarır; eksik verili diğer kayıtlar oranı düşürür.
    eligible_records = [
        r
        for r in records
        if r["missing_duplicate_flag"] not in {"duplicate", "missing_and_duplicate"}
    ]
    valid_product_price_ids = {
        record["record_id"]
        for record in eligible_records
        if valid_quality_flags_by_record[record["record_id"]]
        and "missing_title" not in quality_flags_by_record[record["record_id"]]
        and "missing_price" not in quality_flags_by_record[record["record_id"]]
        and "invalid_price" not in quality_flags_by_record[record["record_id"]]
        and _is_valid_evaluation_text(record["raw_title"])
        and _is_valid_evaluation_price(record["price"])
    }
    # Eksik, gürültülü veya aralık dışı güven değerleri ortalamada sıfır etkiyle temsil edilir.
    avg_match_confidence = (
        sum(
            (
                float(record["match_confidence"])
                if record["record_id"] in valid_product_price_ids
                and isinstance(record["match_confidence"], (int, float))
                and math.isfinite(float(record["match_confidence"]))
                and 0 <= float(record["match_confidence"]) <= 1
                else 0.0
            )
            for record in eligible_records
        )
        / len(eligible_records)
        if eligible_records
        else 0.0
    )
    # Onaylı kayıt sayısı yalnızca ürün adı ve kullanılabilir fiyatı doğrulanmış satırları içerir.
    auto_approved_count = sum(
        1
        for record in eligible_records
        if record["review_status"] == "auto_approved"
        and record["record_id"] in valid_product_price_ids
    )
    accepted_count = sum(
        1
        for r in eligible_records
        if r["review_status"] in {"auto_approved", "analyst_approved"}
        and r["record_id"] in valid_product_price_ids
    )
    decided_records = [
        r
        for r in eligible_records
        if r["review_status"] in {"analyst_approved", "analyst_rejected"}
        and r["record_id"] in valid_product_price_ids
    ]
    analyst_approved = sum(
        1 for r in decided_records if r["review_status"] == "analyst_approved"
    )
    # Analist doğruluğu yalnızca insanın açıkça onayladığı/redettiği kararlar üzerinden hesaplanır.
    analyst_accuracy = (
        analyst_approved / len(decided_records) if decided_records else 0.0
    )
    # Fiyat aralıklarını ürün ve para birimi bazında; zaman değişimini ürün/kaynak bazında toplar.
    prices_by_product_currency: dict[tuple[str, str], list[float]] = {}
    for record in records:
        if (
            record["record_id"] in valid_product_price_ids
            and record["missing_duplicate_flag"]
            not in {"duplicate", "missing_and_duplicate"}
        ):
            key = (
                record["canonical_id"] or record["record_id"],
                str(record["currency"] or "TRY").strip().upper(),
            )
            prices_by_product_currency.setdefault(key, []).append(float(record["price"]))
    price_spreads = [
        max(values) - min(values)
        for values in prices_by_product_currency.values()
        if len(values) >= 2
    ]
    price_spread = max(price_spreads) if price_spreads else 0.0
    price_groups: dict[tuple[str, str], set[str]] = {}
    for record in records:
        # Fiyat değişiminde yalnızca doğrulanmış fiyat/ürün/kaynak ve geçerli tarih gözlemleri kullanılır.
        if (
            record["record_id"] not in valid_product_price_ids
            or not _is_valid_evaluation_text(record["source_name"])
        ):
            continue
        try:
            observation_day = date.fromisoformat(str(record["fetched_at"] or "")[:10])
        except ValueError:
            continue
        product_key = record["canonical_id"] or record["record_id"]
        source_key = (product_key, record["source_name"])
        price_groups.setdefault(source_key, set()).add(observation_day.isoformat())
    # Fiyat değişimi, aynı kanonik ürün ve kaynakta en az iki ayrı gözlem günü bulunmasıdır.
    price_change_groups = sum(1 for dates in price_groups.values() if len(dates) >= 2)
    price_change_rate = (
        price_change_groups / len(price_groups) if price_groups else 0.0
    )

    # JSON kanıt referansı taşıyan raporları ve insan kararı verilmiş raporları ayrı sayar.
    reports_with_evidence = 0
    for rep in reports:
        try:
            refs = json.loads(rep["evidence_refs"] or "[]")
        except (TypeError, json.JSONDecodeError):
            refs = None
        # JSON biçimi geçerli olsa bile en az bir kimlikli ve gerçek URL'li referans aranır.
        if isinstance(refs, list) and any(
            _is_valid_evidence_reference(reference, known_evidence_sources)
            for reference in refs
        ):
            reports_with_evidence += 1
    evidence_coverage = (reports_with_evidence / len(reports)) if reports else 0.0
    reviewed_reports = sum(
        1
        for rep in reports
        if rep["analyst_status"] in {"approved", "edited", "rejected"}
    )
    workflow_completion = (reviewed_reports / len(reports)) if reports else 0.0
    insufficient_reports = conn.execute(
        """
        SELECT COUNT(*) FROM analysis_reports
        WHERE run_id = ? AND agent_type = 'review_demand'
          AND evidence_status = 'insufficient'
        """,
        (run_id,),
    ).fetchone()[0]

    return {
        "run_id": run_id,
        "total_records": total_records,
        "field_completeness_rate": round(completeness_rate, 2),
        "avg_match_confidence": round(avg_match_confidence, 2),
        "auto_approved_records": auto_approved_count,
        "needs_review_records": sum(
            1 for r in records if r["review_status"] == "needs_review"
        ),
        "matching_approval_rate": round(
            accepted_count / len(eligible_records) if eligible_records else 0.0, 2
        ),
        "analyst_confirmed_match_accuracy": round(analyst_accuracy, 2),
        "price_spread": round(price_spread, 2),
        "price_change_capture_rate": round(price_change_rate, 2),
        "price_change_groups": price_change_groups,
        "price_observation_groups": len(price_groups),
        "total_reviews_linked": len(reviews),
        "evidence_backed_report_rate": round(evidence_coverage, 2),
        "insufficient_review_reports": insufficient_reports,
        "workflow_review_rate": round(workflow_completion, 2),
        "date_scope_fallback": date_scope_fallback,
        "historical_fallback_records": historical_fallback_records,
    }

# Katman: komut satırı uygulama akışı. Ürün sorgusunu alır; canlı workflow kayıt kimliklerini döndürür.
# Bağlantı finally ile kapatılır; çıktıdaki metrikler gözlem amaçlıdır ve fiyatlama/satın alma yapmaz.
def run_live_research(query: str) -> list[str]:
    """Tek canlı arama çalıştırır, kayıt ve metrik özetini yazdırır."""
    # Komut satırından tek sorguluk koşu başlatır ve bağlantıyı her durumda kapatır.
    conn = init_db()
    try:
        run_id = create_research_run(
            conn=conn,
            query=query,
            sources=["Canlı Web Araması"],
        )
        workflow_result = run_research_workflow(conn, run_id, collect=True)
        record_ids = workflow_result["record_ids"]
        fallback_record_ids = workflow_result.get("fallback_record_ids", [])
        if not record_ids and fallback_record_ids:
            record_ids = fallback_record_ids
            print(
                "Canlı arama sonuç vermedi; aynı sorgunun önceki veritabanı "
                f"kaydından {len(record_ids)} ürün insan incelemesi için yedeklendi."
            )
        elif not record_ids:
            print("Bu sorgu için web'de uygun ürün kaydı bulunamadı, farklı bir ürün adı deneyin.")

        metrics = evaluate_run(conn, run_id)
        printable_metrics = {key: value for key, value in metrics.items() if key != "run_id"}
        print(f"Canlı araştırma tamamlandı. Ürün kaydı sayısı: {len(record_ids)}")
        print("Değerlendirme metrikleri:", printable_metrics)
        return record_ids
    finally:
        conn.close()


if __name__ == "__main__":
    # Dosya doğrudan çalıştırıldığında sorguyu CLI argümanından alır.
    parser = argparse.ArgumentParser(description="Canlı web aramasıyla ürün araştırması yap.")
    parser.add_argument("query", help="Araştırılacak ürün adı veya sorgusu")
    args = parser.parse_args()
    run_live_research(args.query)
