"""Ürün kayıtlarını temizleme, tekilleştirme, eşleştirme ve sınıflandırma işlevlerini yürütür."""

from . import helpers as _helpers
# Eski agents.py tek modülündeki ortak import ve yardımcı adlarını bu alt modüle taşır.
globals().update({name: value for name, value in vars(_helpers).items() if not name.startswith("__")})

def normalize_text(value: str | None) -> str:
    """Tutarlı metin karşılaştırmaları için boşluk ve harf biçimini standartlaştırır."""
    # Karşılaştırma öncesi metni küçük harf ve tek boşluk biçimine getirir.
    if not value:
        return ""
    return re.sub(r"\s+", " ", value.strip().lower())


# Katman: workflow temizleme adımı. Ham kayıt ve koşu içi yinelenen anahtar setini alır.
# Dönüş: temizlenmiş kopya; eksik/bozuk alanları ve aynı kaynak-gün-başlık tekrarlarını kalite bayrağına taşır.
def clean_and_flag_record(record: dict, existing_titles: set[str]) -> dict:
    """Eksik alan ve tekrar kalite işaretleri eklenmiş temiz kaydı döndürür."""
    # Ham ürün alanlarını temizler, fiyatı doğrular ve veri kalitesi/tekrar işaretlerini üretir.
    stored_flags = record.get("data_quality_flags")
    flags = json.loads(stored_flags) if isinstance(stored_flags, str) else stored_flags or []
    if not isinstance(flags, list) or any(not isinstance(flag, str) for flag in flags):
        raise ValueError("data_quality_flags bir metin listesi olmalıdır.")
    flags = list(flags)

    cleaned_title = re.sub(r"\s+", " ", (record.get("raw_title") or "").strip())
    cleaned_brand = (record.get("raw_brand") or "").strip() or None
    cleaned_model = (record.get("raw_model") or "").strip() or None
    cleaned_variant = (record.get("raw_variant") or "").strip() or None
    cleaned_category = (record.get("raw_category") or "").strip() or None
    price = record.get("price")
    # Ürün başlığındaki yılın yanlışlıkla fiyat olarak kullanılmasını önler.
    title_years = {
        int(match.group())
        for match in re.finditer(r"\b(?:19|20)\d{2}\b", cleaned_title)
    }
    if isinstance(price, (int, float)) and float(price) in title_years:
        price = None
    if isinstance(price, str):
        price = _parse_price(price)
    # Geçersiz fiyat varsa önce başlıktaki para birimli tutarı çıkarmayı dener.
    if (
        not isinstance(price, (int, float))
        or not math.isfinite(float(price))
        or price <= 0
    ):
        extracted_price = _parse_price(cleaned_title)
        if extracted_price is not None:
            price = extracted_price
        elif (
            not isinstance(price, (int, float))
            or not math.isfinite(float(price))
        ):
            price = None

    if not cleaned_title:
        flags.append("missing_title")
    if not cleaned_brand:
        flags.append("missing_brand")
    if not cleaned_model:
        flags.append("missing_model")
    if not cleaned_category:
        flags.append("missing_category")
    if price is None:
        flags.append("missing_price")
    elif price <= 0:
        flags.append("invalid_price")

    fetched_at = record.get("fetched_at")
    observation_date = fetched_at[:10] if isinstance(fetched_at, str) else ""
    # Tekrar anahtarı kaynak, normalize başlık ve gözlem günü birleşimidir.
    dedup_key = (
        f"{normalize_text(record.get('source_name'))}::"
        f"{normalize_text(cleaned_title)}::{observation_date}"
    )
    if dedup_key in existing_titles:
        flags.append("duplicate_in_run")
    else:
        existing_titles.add(dedup_key)
    flags = list(dict.fromkeys(flags))

    return {
        **record,
        "raw_title": cleaned_title,
        "raw_brand": cleaned_brand,
        "raw_model": cleaned_model,
        "raw_variant": cleaned_variant,
        "raw_category": cleaned_category,
        "price": price,
        "data_quality_flags": flags,
    }


# Katman: workflow eşleştirme adımı. DB bağlantısı ve normalize edilmiş ham ürün alanlarını alır.
# Dönüş: (canonical_id, güven skoru); eşleşme belirsizliği aşağı akışta otomatik onayı engelleyebilir.
def get_or_create_canonical_product(
    conn: sqlite3.Connection, item: dict
) -> tuple[str, float]:
    """Ürünü kanonik kayda bağlar veya güven puanıyla yeni bir kayıt oluşturur."""
    # Marka/model eşleşmesine daha yüksek güven verir; başlık eşleşmesini yedek olarak kullanır.
    brand = item.get("raw_brand")
    model = item.get("raw_model")
    title = item.get("raw_title") or "Bilinmeyen Ürün"
    category = item.get("raw_category")
    variant = item.get("raw_variant")

    if brand and model:
        row = conn.execute(
            """
            SELECT canonical_id
            FROM canonical_products
            WHERE LOWER(brand) = LOWER(?) AND LOWER(model) = LOWER(?)
              AND (category IS NULL OR LOWER(category) = LOWER(?))
              AND (variant IS NULL OR LOWER(variant) = LOWER(?))
            LIMIT 1
            """,
            (brand, model, category or "", variant or ""),
        ).fetchone()
        if row:
            # Marka-model ile bulunan kayıt başlık benzerliğinden daha yüksek sabit güven alır.
            return row["canonical_id"], 0.92

    row = conn.execute(
        """
        SELECT canonical_id
        FROM canonical_products
        WHERE LOWER(canonical_name) = LOWER(?)
        LIMIT 1
        """,
        (title,),
    ).fetchone()
    if row:
        # Tam kanonik başlık eşleşmesi marka/model eşleşmesinden düşük güvenle kabul edilir.
        return row["canonical_id"], 0.72

    canonical_id = str(uuid.uuid4())
    canonical_name = f"{brand} {model}".strip() if (brand and model) else title
    attributes = {"variant": item.get("raw_variant")} if item.get("raw_variant") else {}

    conn.execute(
        """
        INSERT INTO canonical_products (
            canonical_id, canonical_name, brand, model, category, variant, attributes, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            canonical_id,
            canonical_name,
            brand,
            model,
            category,
            variant,
            json.dumps(attributes, ensure_ascii=False),
            datetime.now(timezone.utc).isoformat(),
        ),
    )

    # Yeni kayıtta marka ve model varsa güven daha yüksek tutulur; yalnızca başlık düşük güven alır.
    confidence = 0.88 if (brand and model) else 0.55
    return canonical_id, confidence


# Katman: workflow 2. adım / kayıt temizleme. SQLite bağlantısı ile run_id alır.
# Dönüş: normalize edilmiş kayıt özeti listesi; değişen alanları ve kalite işaretlerini veritabanına yazar.
def clean_records(conn: sqlite3.Connection, run_id: str) -> list[dict]:
    """Koşudaki kayıtları temizler; standart alanları ve işaretleri saklar."""
    # Koşudaki kayıtları kronolojik temizler, kalite bayraklarını ve normalize alanları kaydeder.
    rows = conn.execute(
        """
        SELECT *
        FROM raw_product_records
        WHERE run_id = ?
        ORDER BY fetched_at ASC
        """,
        (run_id,),
    ).fetchall()

    existing_titles: set[str] = set()
    processed_results: list[dict] = []

    # Aynı kaynak/gün/başlıktaki kayıtlar set üzerinden yinelenen olarak işaretlenir.
    for row in rows:
        record = dict(row)
        cleaned = clean_and_flag_record(record, existing_titles)
        flags = cleaned["data_quality_flags"]
        missing = any(flag.startswith("missing_") for flag in flags)
        duplicate = "duplicate_in_run" in flags
        flag_value = (
            "missing_and_duplicate" if missing and duplicate
            else "missing" if missing
            else "duplicate" if duplicate
            else "none"
        )

        conn.execute(
            """
            UPDATE raw_product_records
            SET raw_title = ?,
                raw_brand = ?,
                raw_model = ?,
                raw_variant = ?,
                raw_category = ?,
                price = ?,
                data_quality_flags = ?,
                missing_duplicate_flag = ?
            WHERE record_id = ?
            """,
            (
                cleaned["raw_title"],
                cleaned["raw_brand"],
                cleaned["raw_model"],
                cleaned["raw_variant"],
                cleaned["raw_category"],
                cleaned["price"],
                json.dumps(flags, ensure_ascii=False),
                flag_value,
                cleaned["record_id"],
            ),
        )
        processed_results.append(
            {
                "record_id": cleaned["record_id"],
                "raw_title": cleaned["raw_title"],
                "missing_duplicate_flag": flag_value,
                "data_quality_flags": flags,
            }
        )

    conn.commit()
    return processed_results


# Katman: workflow 3. adım / ürün eşleştirme. Bağlantı ve run_id ile koşu kayıtlarını kanonik ürüne bağlar.
# Dönüş: eşleşme kimliği, güveni ve inceleme durumu listesi; düşük güven/kalite sorunu insan incelemesine gider.
def match_records(conn: sqlite3.Connection, run_id: str) -> list[dict]:
    """Koşu kayıtlarını kanonik ürünlere bağlar ve inceleme durumlarını belirler."""
    # Her ham kaydı kanonik ürüne bağlar ve otomatik karar/insan incelemesi durumunu belirler.
    rows = conn.execute(
        """
        SELECT *
        FROM raw_product_records
        WHERE run_id = ?
        ORDER BY fetched_at ASC
        """,
        (run_id,),
    ).fetchall()
    processed: list[dict] = []
    for row in rows:
        record = dict(row)
        canonical_id, confidence = get_or_create_canonical_product(conn, record)
        flags = json.loads(record.get("data_quality_flags") or "[]")
        status = record["review_status"]
        # Önceden verilmiş analist kararları korunur; diğer kayıtlar güven ve kaliteye göre atanır.
        # 0.80 eşiği ve boş kalite bayrağı birlikte sağlanmadıkça otomatik eşleşme onayı verilmez.
        if status not in {"analyst_approved", "analyst_rejected"}:
            status = (
                "auto_approved"
                if confidence >= 0.80 and not flags
                else "needs_review"
            )
        conn.execute(
            """
            UPDATE raw_product_records
            SET canonical_id = ?, product_id = ?, match_confidence = ?,
                review_status = ?
            WHERE record_id = ?
            """,
            (canonical_id, canonical_id, confidence, status, record["record_id"]),
        )
        processed.append(
            {
                "record_id": record["record_id"],
                "canonical_id": canonical_id,
                "product_id": canonical_id,
                "raw_title": record["raw_title"],
                "match_confidence": confidence,
                "review_status": status,
                "data_quality_flags": flags,
            }
        )
    conn.commit()
    return processed


# Katman: geriye uyumlu workflow yardımcısı. Bağlantı ve koşu kimliğini alır.
# Dönüş: temizleme ve eşleştirme sonuçları; her iki kayıt adımını mevcut sırada yürütür.
def run_workflow_step(conn: sqlite3.Connection, run_id: str) -> list[dict]:
    """Mevcut temizleme ve kanonik eşleştirme adımlarını sırasıyla çalıştırır."""
    # Tek çağrıda önce temizleme, sonra eşleştirme adımlarını tamamlar.
    clean_records(conn, run_id)
    return match_records(conn, run_id)


# Katman: ajan raporu saklama. Koşu/ajan metni, kanıt referansları ve kanıt durumunu alır.
# Dönüş: yeni report_id; raporu varsayılan `pending` durumu ile insan kararına bırakır.
def save_analysis_report(
    conn: sqlite3.Connection,
    run_id: str,
    agent_type: str,
    generated_insight: str,
    evidence_refs: list[dict],
    evidence_status: str = "unknown",
    evidence_notes: str | None = None,
) -> str:
    """Ajan bulgusunu analist incelemesi bekleyen bir rapor olarak saklar."""
    # Yeni ajan bulgusunu varsayılan olarak insan incelemesi bekleyen rapor olarak saklar.
    report_id = str(uuid.uuid4())
    conn.execute(
        """
        INSERT INTO analysis_reports (
            report_id, run_id, agent_type, generated_insight,
            evidence_refs, analyst_status, evidence_status, evidence_notes
        ) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
        """,
        (
            report_id,
            run_id,
            agent_type,
            generated_insight,
            json.dumps(evidence_refs, ensure_ascii=False),
            evidence_status,
            evidence_notes,
        ),
    )
    conn.commit()
    return report_id


# Katman: rapor sürümleme yardımcısı. Ajan çıktısı ve kanıtını alır; yalnızca bekleyen raporları yeniler.
# Dönüş: rapor kimliği; onaylanmış/reddedilmiş insan kararlarının içeriğini değiştirmez.
def _save_or_update_pending_analysis_report(
    conn: sqlite3.Connection,
    run_id: str,
    agent_type: str,
    generated_insight: str,
    evidence_refs: list[dict],
    evidence_status: str = "unknown",
    evidence_notes: str | None = None,
) -> str:
    """Bekleyen raporu günceller veya analist kararını ezmeden yenisini oluşturur."""
    # Bekleyen raporu günceller; daha önce karara bağlanmış raporların geçmişini değiştirmez.
    reports = conn.execute(
        """
        SELECT report_id
        FROM analysis_reports
        WHERE run_id = ? AND agent_type = ? AND analyst_status = 'pending'
        ORDER BY rowid DESC
        """,
        (run_id, agent_type),
    ).fetchall()
    if not reports:
        return save_analysis_report(
            conn,
            run_id,
            agent_type,
            generated_insight,
            evidence_refs,
            evidence_status,
            evidence_notes,
        )

    conn.execute(
        """
        UPDATE analysis_reports
        SET generated_insight = ?, evidence_refs = ?,
            evidence_status = ?, evidence_notes = ?
        WHERE run_id = ? AND agent_type = ? AND analyst_status = 'pending'
        """,
        (
            generated_insight,
            json.dumps(evidence_refs, ensure_ascii=False),
            evidence_status,
            evidence_notes,
            run_id,
            agent_type,
        ),
    )
    conn.commit()
    return reports[0]["report_id"]


# Katman: uzman ajan 1 / ürün-kategori özeti. Bağlantı ve koşu kapsamını alır.
# Dönüş: rapor kimliği; kategori/tarih filtreli ürünleri kaynak URL'si, zaman ve kalite bilgisiyle özetler.
def run_product_category_agent(conn: sqlite3.Connection, run_id: str) -> str:
    """Araştırma koşusu için kaynak bağlantılı ürün ve kategori özeti oluşturur."""
    # Kategori/tarih kapsamındaki yinelenmeyen ürün kayıtlarını kaynaklarıyla özetler.
    run = conn.execute(
        """
        SELECT analysis_criteria, selected_category, date_range_start, date_range_end
        FROM research_runs WHERE run_id = ?
        """,
        (run_id,),
    ).fetchone()
    filters = ["run_id = ?"]
    params: list[str] = [run_id]
    if run and run["selected_category"]:
        filters.append("LOWER(raw_category) = LOWER(?)")
        params.append(run["selected_category"])
    filters.append(
        "COALESCE(missing_duplicate_flag, 'none') "
        "NOT IN ('duplicate', 'missing_and_duplicate')"
    )
    rows = conn.execute(
        f"""
        SELECT record_id, canonical_id, source_name, raw_title, raw_brand, raw_model,
               raw_variant, raw_category, price, currency, rating_avg, review_count,
               source_url, fetched_at,
               match_confidence, review_status
        FROM raw_product_records
        WHERE {" AND ".join(filters)}
        ORDER BY fetched_at DESC
        """,
        params,
    ).fetchall()
    # Ajan özeti sıralama akışıyla aynı ortak tarih kapsamı kararını kullanır.
    scoped_rows, date_scope_fallback = _apply_run_date_scope(
        rows,
        run["date_range_start"] if run else None,
        run["date_range_end"] if run else None,
    )
    rows = scoped_rows

    # Her bulgu, rapor içindeki kaynak URL'si ve kayıt tarihine bağlanır.
    evidence = [
        {
            "record_id": r["record_id"],
            "canonical_id": r["canonical_id"],
            "source_name": r["source_name"],
            "source_url": r["source_url"],
            "fetched_at": r["fetched_at"],
            "category": r["raw_category"],
            "brand": r["raw_brand"],
            "model": r["raw_model"],
            "variant": r["raw_variant"],
            "rating_avg": r["rating_avg"],
            "review_count": r["review_count"],
            "match_confidence": r["match_confidence"],
            "review_status": r["review_status"],
        }
        for r in rows
    ]
    needs_review_count = sum(1 for r in rows if r["review_status"] == "needs_review")
    product_details = [
        f"[{r['source_name']}]: \"{r['raw_title']}\""
        + (
            f" — {r['price']:.2f} {r['currency'] or 'TRY'}"
            if r["price"] is not None and r["price"] > 0
            else ""
        )
        + (
            f" — puan {r['rating_avg']:.1f}/5"
            if r["rating_avg"] is not None
            else ""
        )
        + (
            f" — {r['review_count']} yorum"
            if r["review_count"] is not None
            else ""
        )
        for r in rows
    ]
    insight = (
        f"Toplam {len(rows)} ürün kaydı incelendi; {needs_review_count} kayıt analist incelemesine "
        f"ayrıldı."
    )
    insight += (
        " Öne çıkan kayıtlar:\n- " + "\n- ".join(product_details)
        if product_details
        else " Öne çıkan kayıtlar: ürün kaydı bulunamadı."
    )
    # Tarih aralığı yeni koşu kayıtlarıyla örtüşmüyorsa rapor kayıtları koruduğunu açıkça belirtir.
    if date_scope_fallback:
        insight += "\n" + _date_scope_warning(
            run["date_range_start"],
            run["date_range_end"],
        )
    if run and run["analysis_criteria"]:
        insight += f"\nAnaliz ölçütü: {run['analysis_criteria']}"
    return _save_or_update_pending_analysis_report(
        conn, run_id, "product_category", insight, evidence
    )


