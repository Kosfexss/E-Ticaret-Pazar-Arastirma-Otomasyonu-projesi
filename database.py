"""Araştırma koşularını, ürün kanıtlarını, analist kararlarını ve iş akışı izlerini saklar.

Şema kurulumu ve geriye uyumlu, yalnızca ekleme yapan geçişler bu modüldedir;
uygulamanın diğer katmanları böylece ortak bir veritabanı sözleşmesi kullanır.
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import uuid


# Varsayılan SQLite dosyası, koşu ve inceleme verilerinin kalıcı deposudur.
DB_PATH = Path("data/research.db")

# Tablolar; araştırma koşularını, ürün/yorum kanıtlarını, kararları ve izleri ilişkilendirir.
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS research_runs (
    run_id TEXT PRIMARY KEY,
    researcher_query TEXT NOT NULL,
    date_range_start TEXT,
    date_range_end TEXT,
    selected_sources TEXT NOT NULL,
    selected_category TEXT,
    analysis_criteria TEXT,
    campaign_context TEXT,
    report_share_status TEXT NOT NULL DEFAULT 'private',
    status TEXT NOT NULL DEFAULT 'running',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS canonical_products (
    canonical_id TEXT PRIMARY KEY,
    canonical_name TEXT NOT NULL,
    brand TEXT,
    model TEXT,
    category TEXT,
    variant TEXT,
    attributes TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS raw_product_records (
    record_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    canonical_id TEXT,
    product_id TEXT,
    source_name TEXT NOT NULL,
    source_url TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    raw_title TEXT NOT NULL,
    raw_brand TEXT,
    raw_model TEXT,
    raw_variant TEXT,
    raw_category TEXT,
    price REAL,
    currency TEXT DEFAULT 'TRY',
    stock_status TEXT DEFAULT 'unknown',
    rating_avg REAL,
    review_count INTEGER,
    match_confidence REAL,
    review_status TEXT NOT NULL DEFAULT 'needs_review',
    data_quality_flags TEXT,
    missing_duplicate_flag TEXT NOT NULL DEFAULT 'none',
    analyst_notes TEXT,
    reviewed_at TEXT,
    FOREIGN KEY (run_id) REFERENCES research_runs(run_id),
    FOREIGN KEY (canonical_id) REFERENCES canonical_products(canonical_id)
);

CREATE TABLE IF NOT EXISTS product_reviews (
    review_id TEXT PRIMARY KEY,
    record_id TEXT NOT NULL,
    canonical_id TEXT,
    source_name TEXT NOT NULL,
    source_url TEXT NOT NULL,
    review_text TEXT NOT NULL,
    rating INTEGER,
    review_date TEXT,
    fetched_at TEXT NOT NULL,
    extracted_aspects TEXT,
    FOREIGN KEY (record_id) REFERENCES raw_product_records(record_id),
    FOREIGN KEY (canonical_id) REFERENCES canonical_products(canonical_id)
);

CREATE TABLE IF NOT EXISTS analysis_reports (
    report_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    agent_type TEXT NOT NULL,
    generated_insight TEXT NOT NULL,
    evidence_refs TEXT NOT NULL,
    analyst_status TEXT NOT NULL DEFAULT 'pending',
    analyst_notes TEXT,
    reviewed_at TEXT,
    evidence_status TEXT NOT NULL DEFAULT 'unknown',
    evidence_notes TEXT,
    FOREIGN KEY (run_id) REFERENCES research_runs(run_id)
);

CREATE TABLE IF NOT EXISTS analyst_actions (
    action_id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    action TEXT NOT NULL,
    analyst_notes TEXT,
    changed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workflow_events (
    event_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    step TEXT NOT NULL,
    details TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES research_runs(run_id)
);

CREATE TABLE IF NOT EXISTS registered_sources (
    source_id TEXT PRIMARY KEY,
    source_name TEXT NOT NULL UNIQUE,
    connector_key TEXT NOT NULL,
    config TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_history (
    source_change_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    source_name TEXT NOT NULL,
    connector_key TEXT NOT NULL,
    config TEXT NOT NULL,
    action TEXT NOT NULL,
    changed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_traces (
    trace_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    agent_name TEXT NOT NULL,
    input_payload TEXT NOT NULL,
    output_payload TEXT,
    source_refs TEXT NOT NULL,
    status TEXT NOT NULL,
    error_message TEXT,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    FOREIGN KEY (run_id) REFERENCES research_runs(run_id)
);
"""

# Eski veritabanlarında eksik sütunları ekleyerek mevcut kayıtları korur.
_MIGRATIONS = {
    "research_runs": {
        "selected_category": "TEXT",
        "analysis_criteria": "TEXT",
        "campaign_context": "TEXT",
        "report_share_status": "TEXT NOT NULL DEFAULT 'private'",
    },
    "canonical_products": {
        "variant": "TEXT",
    },
    "raw_product_records": {
        "product_id": "TEXT",
        "missing_duplicate_flag": "TEXT NOT NULL DEFAULT 'none'",
        "analyst_notes": "TEXT",
        "reviewed_at": "TEXT",
    },
    "analysis_reports": {
        "evidence_status": "TEXT NOT NULL DEFAULT 'unknown'",
        "evidence_notes": "TEXT",
    },
}


# Katman: ortak veri-zamanı yardımcısı. Girdi almaz; saklama için UTC ISO-8601 metni üretir.
# Dönüş: geçerli UTC zaman damgası; ürün, yorum, koşu ve denetim kayıtlarında kullanılır.
def now_iso() -> str:
    """Geçerli UTC zamanını ISO-8601 metni olarak döndürür."""
    # Zaman damgaları farklı makinelerde karşılaştırılabilmesi için UTC tutulur.
    return datetime.now(timezone.utc).isoformat()


# Katman: SQLite şema uyumluluğu. Bağlantıyı ve _MIGRATIONS tanımlarını alır, eski tabloları tamamlar.
# Dönüş: None; yalnızca eksik sütunları ekler, var olan kayıtları ve sütunları korur.
def _ensure_columns(conn: sqlite3.Connection) -> None:
    """Mevcut veritabanında bulunmayan geçiş sütunlarını ekler."""
    # Şema başlangıçta idempotent biçimde genişletilir; mevcut tablo verisi silinmez.
    for table, columns in _MIGRATIONS.items():
        existing = {
            row["name"] for row in conn.execute(f"PRAGMA table_info({table})")
        }
        for column, definition in columns.items():
            if column not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


# Katman: kalıcı veri deposu başlangıcı. Dosya yolunu alır; dizin, tablo, migrasyon ve indeksleri hazırlar.
# Dönüş: foreign key ve satır sözlüğü erişimi etkin bir SQLite bağlantısı; SQL hataları çağırana iletilir.
def init_db(db_path: str | Path = DB_PATH) -> sqlite3.Connection:
    """Var olan verileri koruyarak SQLite veritabanını açar ve hazırlar."""
    # Veritabanını açar, tabloları/migrasyonları/indeksleri hazırlar ve bağlantıyı döndürür.
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        # Foreign key kontrollerini ve tanımlı şemayı bu bağlantıda etkinleştirir.
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(SCHEMA_SQL)
        _ensure_columns(conn)
        # Eski kayıtlardaki ürün kimliği boşluklarını kanonik kimlikten tamamlar.
        conn.execute(
            """
            UPDATE raw_product_records
            SET product_id = canonical_id
            WHERE product_id IS NULL AND canonical_id IS NOT NULL
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_records_canonical_time
            ON raw_product_records(canonical_id, fetched_at)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_records_review_status
            ON raw_product_records(review_status)
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_reviews_canonical ON product_reviews(canonical_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_workflow_events_run ON workflow_events(run_id, created_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_agent_traces_run ON agent_traces(run_id, started_at)"
        )
        conn.commit()
    except sqlite3.Error:
        # Başlatma başarısız olursa açık bağlantı bırakmadan hatayı çağırana iletir.
        conn.close()
        raise
    return conn


# Katman: koşu kaydı. Sorgu, seçili kaynaklar, tarih/kategori ve analiz bağlamını alır.
# Dönüş: benzersiz run_id; aynı kapsamı workflow, raporlar ve geçmiş kayıtları ilişkilendirir.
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
    """Seçili kaynaklar ve analiz kapsamıyla yeni bir araştırma koşusu oluşturur."""
    # Seçilen kapsamı JSON olarak saklayıp yeni koşu için benzersiz kimlik üretir.
    if not query.strip():
        raise ValueError("Araştırma sorgusu boş olamaz.")
    run_id = str(uuid.uuid4())
    # Parametreli INSERT metni veriden ayırır; kaynak listesi Unicode'u koruyan JSON olarak saklanır.
    conn.execute(
        """
        INSERT INTO research_runs (
            run_id, researcher_query, date_range_start, date_range_end,
            selected_sources, selected_category, analysis_criteria,
            campaign_context, status, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'running', ?)
        """,
        (
            run_id,
            query.strip(),
            date_start,
            date_end,
            json.dumps(sources, ensure_ascii=False),
            category,
            analysis_criteria,
            campaign_context,
            now_iso(),
        ),
    )
    # Koşu kaydı toplama/ajan adımlarına geçmeden önce kalıcılaştırılır.
    conn.commit()
    return run_id


# Katman: ham ürün saklama. Koşu/kaynak/URL, başlık, fiyat ve opsiyonel ürün metaverisini alır.
# Dönüş: record_id; eksik/yinelenen işaretleri eklenmiş kayıt transaction ile kalıcılaştırılır.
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
    rating_avg: float | None = None,
    review_count: int | None = None,
    fetched_at: str | None = None,
) -> str:
    """Kaynağına bağlı bir ürün gözlemini saklar ve kayıt kimliğini döndürür."""
    # Ham kaydı eklemeden önce başlık ve aynı gün/kaynak tekrarlarını kalite işareti yapar.
    record_id = str(uuid.uuid4())
    flags = list(quality_flags or [])
    if not raw_title.strip():
        flags.append("missing_title")
    recorded_at = fetched_at or now_iso()
    duplicate = conn.execute(
        """
        SELECT 1
        FROM raw_product_records
        WHERE run_id = ?
          AND LOWER(TRIM(source_name)) = LOWER(TRIM(?))
          AND LOWER(TRIM(raw_title)) = LOWER(TRIM(?))
          AND substr(fetched_at, 1, 10) = substr(?, 1, 10)
        LIMIT 1
        """,
        (run_id, source_name, raw_title, recorded_at),
    ).fetchone()
    if duplicate:
        flags.append("duplicate_in_run")
    # Eksik ve yinelenen olma durumlarını tek sınıflandırma alanında birleştirir.
    has_missing = any(flag.startswith("missing_") for flag in flags)
    duplicate_flag = (
        "missing_and_duplicate"
        if has_missing and duplicate
        else "missing"
        if has_missing
        else "duplicate"
        if duplicate
        else "none"
    )
    # Ham kaynak değerleri, sonradan temizlenebilmesi için özgün başlık ve tarih ile saklanır.
    conn.execute(
        """
        INSERT INTO raw_product_records (
            record_id, run_id, source_name, source_url, fetched_at,
            raw_title, raw_brand, raw_model, raw_variant, raw_category,
            price, currency, stock_status, review_status, data_quality_flags,
            missing_duplicate_flag, rating_avg, review_count
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'needs_review', ?, ?, ?, ?)
        """,
        (
            record_id,
            run_id,
            source_name,
            source_url,
            recorded_at,
            raw_title,
            raw_brand,
            raw_model,
            raw_variant,
            raw_category,
            price,
            currency,
            stock_status,
            json.dumps(flags, ensure_ascii=False),
            duplicate_flag,
            rating_avg,
            review_count,
        ),
    )
    # Ürün kaydı ile kalite işaretleri aynı commit kapsamında tamamlanır.
    conn.commit()
    return record_id


# Katman: yorum kanıtı saklama. Ürün kaydı, kaynak URL'si, metin, puan ve tarih/aspect verisini alır.
# Dönüş: review_id; yorumu ilgili record_id ve varsa canonical_id üzerinden izlenebilir kılar.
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
    """Ürün gözlemine bağlı bir yorumu saklar ve yorum kimliğini döndürür."""
    # Yorumu ilgili ham ürün kaydına ve sağlanan kanıt metaverisine bağlar.
    review_id = str(uuid.uuid4())
    # Kaynak adı/URL ve fetched_at yorumu sonradan kayda kadar izlemeyi sağlar.
    conn.execute(
        """
        INSERT INTO product_reviews (
            review_id, record_id, canonical_id, source_name, source_url,
            review_text, rating, review_date, fetched_at, extracted_aspects
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            review_id,
            record_id,
            canonical_id,
            source_name,
            source_url,
            review_text,
            rating,
            review_date,
            now_iso(),
            json.dumps(aspects or [], ensure_ascii=False),
        ),
    )
    conn.commit()
    return review_id


# Katman: denetim izi. Varlık türü/kimliği, kararı ve opsiyonel analist notunu alır.
# Dönüş: None; son durum tablosundan ayrı, zaman damgalı bir insan işlemi kaydı ekler.
def record_analyst_action(
    conn: sqlite3.Connection,
    entity_type: str,
    entity_id: str,
    action: str,
    analyst_notes: str | None = None,
) -> None:
    """Analist kararını denetim geçmişine ekler."""
    # Analist kararını son durumdan ayrı bir denetim izi olarak saklar.
    # INSERT-only geçmiş, daha sonra yeni karar verilse de önceki insan eylemini korur.
    conn.execute(
        """
        INSERT INTO analyst_actions (
            action_id, entity_type, entity_id, action, analyst_notes, changed_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            str(uuid.uuid4()),
            entity_type,
            entity_id,
            action,
            analyst_notes,
            now_iso(),
        ),
    )
    conn.commit()


# Katman: workflow geçmişi. run_id, aşama adı ve ayrıntı sözlüğünü alır.
# Dönüş: None; toplama/temizleme/eşleştirme/analiz ilerlemesini JSON olay olarak saklar.
def record_workflow_event(
    conn: sqlite3.Connection, run_id: str, step: str, details: dict
) -> None:
    """İş akışı adımını açıklayan zaman damgalı bir olay ekler."""
    # Dört aşamalı araştırma akışının olayını ayrıntılarıyla geçmişe ekler.
    # Aşama ayrıntısı JSON olarak tutulur; olay sırası created_at ile takip edilir.
    conn.execute(
        """
        INSERT INTO workflow_events (event_id, run_id, step, details, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            str(uuid.uuid4()),
            run_id,
            step,
            json.dumps(details, ensure_ascii=False),
            now_iso(),
        ),
    )
    conn.commit()


# Katman: kaynak yapılandırması. Kaynak adı, connector anahtarı ve yapılandırma sözlüğünü alır.
# Dönüş: source_id; kayıt veya güncelleme ile birlikte kaynak değişikliği geçmişini yazar.
def register_source(
    conn: sqlite3.Connection,
    source_name: str,
    connector_key: str,
    config: dict,
) -> str:
    """Kaynak bağlayıcı yapılandırmasını saklar ve kaynak kimliğini döndürür."""
    # Kaynağı ekler/günceller; yapılan değişikliği kaynak geçmişine de kaydeder.
    if not source_name.strip() or not connector_key.strip():
        raise ValueError("Kaynak adı ve bağlayıcı anahtarı boş olamaz.")
    existing = conn.execute(
        "SELECT source_id FROM registered_sources WHERE source_name = ?",
        (source_name.strip(),),
    ).fetchone()
    source_id = str(uuid.uuid4())
    # Kaynak adı tekil tutulur; mevcut tanım varsa adapter/config güncellenirken kaynak etkinleştirilir.
    conn.execute(
        """
        INSERT INTO registered_sources
            (source_id, source_name, connector_key, config, enabled, created_at)
        VALUES (?, ?, ?, ?, 1, ?)
        ON CONFLICT(source_name) DO UPDATE SET
            connector_key = excluded.connector_key,
            config = excluded.config,
            enabled = 1
        """,
        (
            source_id,
            source_name.strip(),
            connector_key.strip(),
            json.dumps(config, ensure_ascii=False),
            now_iso(),
        ),
    )
    row = conn.execute(
        """
        SELECT source_id, source_name, connector_key, config
        FROM registered_sources WHERE source_name = ?
        """,
        (source_name.strip(),),
    ).fetchone()
    # Güncel kaynak satırından alınan kimlik/config değişiklik geçmişine ayrıca kopyalanır.
    conn.execute(
        """
        INSERT INTO source_history (
            source_change_id, source_id, source_name, connector_key,
            config, action, changed_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(uuid.uuid4()),
            row["source_id"],
            row["source_name"],
            row["connector_key"],
            row["config"],
            "updated" if existing else "registered",
            now_iso(),
        ),
    )
    conn.commit()
    return row["source_id"]


# Katman: kaynak yönetimi. Kaynak adını ve etkinlik bayrağını alır; bilinmeyen kaynakta hata verir.
# Dönüş: None; etkinlik değişikliğini ve değişiklik anındaki yapılandırmayı geçmişe ekler.
def set_source_enabled(
    conn: sqlite3.Connection, source_name: str, enabled: bool
) -> None:
    """Kayıtlı kaynağı geçmişini silmeden etkinleştirir veya devre dışı bırakır."""
    # Kaynağın etkinlik durumunu değiştirirken denetim geçmişini korur.
    # UPDATE sonucu kontrol edilerek bulunmayan kaynak için sessiz başarı önlenir.
    cursor = conn.execute(
        "UPDATE registered_sources SET enabled = ? WHERE source_name = ?",
        (int(enabled), source_name),
    )
    if cursor.rowcount != 1:
        raise ValueError(f"Kayıtlı kaynak bulunamadı: {source_name}")
    source = conn.execute(
        """
        SELECT source_id, source_name, connector_key, config
        FROM registered_sources WHERE source_name = ?
        """,
        (source_name,),
    ).fetchone()
    conn.execute(
        """
        INSERT INTO source_history (
            source_change_id, source_id, source_name, connector_key,
            config, action, changed_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(uuid.uuid4()),
            source["source_id"],
            source["source_name"],
            source["connector_key"],
            source["config"],
            "enabled" if enabled else "disabled",
            now_iso(),
        ),
    )
    conn.commit()


# Katman: ajan izlenebilirliği. Girdi/çıktı payload'ları, kaynak referansları ve çalışma durumunu alır.
# Dönüş: trace_id; hata metni ile başlangıç/bitiş zamanını aynı koşu altında kalıcılaştırır.
def record_agent_trace(
    conn: sqlite3.Connection,
    run_id: str,
    agent_name: str,
    input_payload: dict,
    output_payload: dict | None,
    source_refs: list[dict],
    status: str,
    *,
    trace_id: str | None = None,
    error_message: str | None = None,
    started_at: str | None = None,
) -> str:
    """Durum ve kanıt referanslarıyla birlikte ajan çalıştırma izini saklar."""
    # Ajan girdisini, çıktısını, kaynak referanslarını ve sonucunu JSON iz kaydı yapar.
    trace_id = trace_id or str(uuid.uuid4())
    # Çıktı başarısız çalışmada None kalabilir; durum ve hata alanları o sonucu açıkça açıklar.
    conn.execute(
        """
        INSERT INTO agent_traces (
            trace_id, run_id, agent_name, input_payload, output_payload,
            source_refs, status, error_message, started_at, completed_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            trace_id,
            run_id,
            agent_name,
            json.dumps(input_payload, ensure_ascii=False),
            json.dumps(output_payload, ensure_ascii=False)
            if output_payload is not None
            else None,
            json.dumps(source_refs, ensure_ascii=False),
            status,
            error_message,
            started_at or now_iso(),
            now_iso(),
        ),
    )
    conn.commit()
    return trace_id


# Katman: yayın güvenlik kapısı. Koşu, paylaşım durumu ve analist notunu alır.
# Dönüş: None; paylaşım onayında bekleyen rapor/ürün olmadığını ve onaylı rapor bulunduğunu doğrular.
def set_report_share_status(
    conn: sqlite3.Connection, run_id: str, share_status: str, notes: str | None = None
) -> None:
    """Mevcut onay kurallarını uyguladıktan sonra koşunun paylaşım durumunu günceller."""
    # Paylaşım onayı verilmeden önce bekleyen rapor ve ürün incelemelerini engeller.
    if share_status not in {"private", "approved_for_sharing"}:
        raise ValueError("Paylaşım durumu private veya approved_for_sharing olmalıdır.")
    if share_status == "approved_for_sharing":
        pending_count = conn.execute(
            """
            SELECT COUNT(*) FROM analysis_reports
            WHERE run_id = ? AND analyst_status = 'pending'
            """,
            (run_id,),
        ).fetchone()[0]
        approved_count = conn.execute(
            """
            SELECT COUNT(*) FROM analysis_reports
            WHERE run_id = ? AND analyst_status IN ('approved', 'edited')
            """,
            (run_id,),
        ).fetchone()[0]
        pending_records = conn.execute(
            """
            SELECT COUNT(*) FROM raw_product_records
            WHERE run_id = ? AND review_status = 'needs_review'
            """,
            (run_id,),
        ).fetchone()[0]
        # Onaylanmış olarak paylaşmak için her rapor ve ürün kaydı insan kararından geçmelidir.
        if pending_count:
            raise ValueError("Paylaşıma hazırlamadan önce bekleyen raporları inceleyin.")
        if pending_records:
            raise ValueError(
                "Paylaşıma hazırlamadan önce düşük güvenli ürün kayıtlarını inceleyin."
            )
        if not approved_count:
            raise ValueError("Paylaşım için en az bir onaylanmış analiz raporu gereklidir.")
    cursor = conn.execute(
        "UPDATE research_runs SET report_share_status = ? WHERE run_id = ?",
        (share_status, run_id),
    )
    if cursor.rowcount != 1:
        raise ValueError(f"Araştırma koşusu bulunamadı: {run_id}")
    # Durum değişikliği ile analist eylemi aynı koşu akışında kaydedilir.
    conn.commit()
    record_analyst_action(
        conn, "research_run", run_id, share_status, notes
    )
