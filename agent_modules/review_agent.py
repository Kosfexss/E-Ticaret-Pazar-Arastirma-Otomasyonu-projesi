"""Yorum kanıtlarını, temaları ve talep özeti analizini yürütür."""

from . import helpers as _helpers
# Eski agents.py tek modülündeki ortak import ve yardımcı adlarını bu alt modüle taşır.
globals().update({name: value for name, value in vars(_helpers).items() if not name.startswith("__")})

def retrieve_evidence_reviews(conn: sqlite3.Connection, run_id: str) -> list[dict]:
    """Koşu kapsamındaki yinelenmeyen ürün kayıtlarına bağlı yorumları döndürür."""
    # Yorumları koşu, kategori ve tarih kapsamıyla ürün kayıtlarına bağlayarak getirir.
    run = conn.execute(
        """
        SELECT selected_category, date_range_start, date_range_end
        FROM research_runs WHERE run_id = ?
        """,
        (run_id,),
    ).fetchone()
    filters = ["rpr.run_id = ?"]
    params: list[str] = [run_id]
    if run and run["selected_category"]:
        filters.append("LOWER(rpr.raw_category) = LOWER(?)")
        params.append(run["selected_category"])
    filters.append(
        "COALESCE(rpr.missing_duplicate_flag, 'none') "
        "NOT IN ('duplicate', 'missing_and_duplicate')"
    )
    if run and run["date_range_start"]:
        filters.append("COALESCE(pr.review_date, pr.fetched_at) >= ?")
        params.append(run["date_range_start"])
    if run and run["date_range_end"]:
        filters.append("COALESCE(pr.review_date, pr.fetched_at) <= ?")
        params.append(run["date_range_end"] + "T23:59:59.999999")
    rows = conn.execute(
        f"""
        SELECT pr.review_id, pr.record_id, pr.canonical_id, pr.source_name,
               pr.source_url, pr.review_text, pr.rating, pr.review_date, pr.fetched_at,
               pr.extracted_aspects
        FROM product_reviews pr
        JOIN raw_product_records rpr ON pr.record_id = rpr.record_id
        WHERE {" AND ".join(filters)}
        ORDER BY pr.review_date DESC, pr.fetched_at DESC
        """,
        params,
    ).fetchall()
    return [dict(r) for r in rows]


# Katman: yerel yorum analizi. Yorum kanıtı listesini alır; birden çok belgede görülen ilk beş terimi döndürür.
# Tek bir uzun yorumu yaygın tema gibi göstermemek için belge başına terim kümesi sayılır.
def _review_theme_terms(evidences: list[dict]) -> list[str]:
    """Her yorumu terim başına bir kez sayarak yinelenen yorum terimlerini bulur."""
    # Yorum metinlerinden durak kelimeleri çıkarıp birden çok yorumda tekrarlanan terimleri seçer.
    stop_words = {
        "ama", "artık", "ben", "bir", "çok", "daha", "de", "en", "gibi",
        "hem", "her", "için", "ile", "iyi", "kadar", "ki", "mi", "mı",
        "mu", "mü", "olarak", "ve", "veya", "ya", "yok", "ürün",
    }
    document_counts: dict[str, int] = {}
    for evidence in evidences:
        terms = {
            term
            for term in re.findall(r"[^\W\d_]{3,}", evidence["review_text"].casefold())
            if term not in stop_words
        }
        for term in terms:
            document_counts[term] = document_counts.get(term, 0) + 1
    return [
        term
        for term, count in sorted(
            document_counts.items(), key=lambda item: (-item[1], item[0])
        )
        if count >= 2
    ][:5]


# Katman: yorum alan normalizasyonu. Kanıt listesindeki JSON aspect alanlarını alır.
# Dönüş: geçerli, tekil ve alfabetik sıralı en çok sekiz özellik etiketi.
def _review_aspects(evidences: list[dict]) -> list[str]:
    """Yorum kanıtından çözümlenen tekil özellik etiketlerini döndürür."""
    # JSON biçimindeki özellik etiketlerini güvenli biçimde tekilleştirir.
    aspects: set[str] = set()
    for evidence in evidences:
        try:
            extracted = json.loads(evidence.get("extracted_aspects") or "[]")
        except (TypeError, json.JSONDecodeError):
            continue
        if not isinstance(extracted, list):
            continue
        for item in extracted:
            if isinstance(item, str) and item.strip():
                aspects.add(item.strip())
            elif isinstance(item, dict):
                aspect = item.get("aspect") or item.get("feature") or item.get("topic")
                if isinstance(aspect, str) and aspect.strip():
                    aspects.add(aspect.strip())
    return sorted(aspects)[:8]


# Katman: uzman ajan 3 / yorum ve talep RAG özeti. Bağlantı ve koşu kimliğini alır.
# Dönüş: rapor kimliği; LLM varsa yalnızca sağlanan yorum kanıtına dayanır, yoksa yerel özeti kullanır.
# Kanıt yokluğu veya üçten az yorum yeterlilik notuna yansır ve rapor insan onayını bekler.
def run_review_demand_rag_agent(conn: sqlite3.Connection, run_id: str) -> str:
    """Kaynak kanıtlarını koruyarak yorum temelli bulgu oluşturur."""
    # Yorum kanıtı yoksa iddia üretmez; varsa puanları/temaları bağlamlı taslağa taşır.
    run = conn.execute(
        "SELECT analysis_criteria FROM research_runs WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    evidences = retrieve_evidence_reviews(conn, run_id)
    # Kanıt yokluğu, duygu ve talep çıkarımını engeller ve insan incelemesi gerektirir.
    if not evidences:
        insight = "Kanıt havuzunda bu araştırma koşusuna ait müşteri yorumu bulunamadı."
        return _save_or_update_pending_analysis_report(
            conn,
            run_id,
            "review_demand",
            insight,
            [],
            "insufficient",
            "Yorum kaynağı bulunamadı; duygu veya talep sonucu çıkarılamaz.",
        )

    # Puan dağılımını, tekrarlanan temaları ve örnek alıntıları kanıttan hesaplar.
    # LLM metni bu kayıtların yerine geçmez; sayımlar ve kaynaklı alıntılar yerel kanıttan eklenir.
    ratings = [e["rating"] for e in evidences if e["rating"] is not None]
    avg_rating = sum(ratings) / len(ratings) if ratings else 0.0
    positive = sum(1 for rating in ratings if rating >= 4)
    neutral = sum(1 for rating in ratings if rating == 3)
    negative = sum(1 for rating in ratings if rating <= 2)
    themes = _review_theme_terms(evidences)
    aspects = _review_aspects(evidences)
    quotes = [f"[{e['source_name']}]: \"{e['review_text']}\"" for e in evidences[:3]]
    rating_summary = (
        f"Ortalama puan: {avg_rating:.1f}/5 ({len(ratings)} puanlı yorum; "
        f"4-5 puan: {positive}, 3 puan: {neutral}, 1-2 puan: {negative})."
        if ratings
        else "Puan bilgisi olan yorum bulunmuyor."
    )
    aspect_summary = ", ".join(aspects) if aspects else "Kayıtlı özellik etiketi yok."
    theme_summary = ", ".join(themes) if themes else "Tekrarlanan tema terimi saptanmadı."
    fallback_summary = (
        f"{len(evidences)} kanıt yorumu değerlendirildi. {rating_summary} "
        f"Kayıtlı özellikler: {aspect_summary} Tekrarlanan metin temaları: {theme_summary}"
    )
    insight = generate_grounded_summary(
        prompt=(
            "Bu yorum kanıtlarını kısa bir müşteri memnuniyeti ve talep özeti olarak "
            "sentezle. Puan ortalamasını ve tekrar eden konuları yalnızca kayıtlar "
            "doğrudan destekliyorsa belirt. "
            + (
                f"Analist ölçütü: {run['analysis_criteria']}"
                if run and run["analysis_criteria"]
                else ""
            )
        ),
        evidence_payload=evidences,
        fallback_summary=fallback_summary,
    ) or fallback_summary
    insight += (
        f"\n\nKayıtlardan hesaplanan duygu dağılımı: {rating_summary}"
        f"\nKayıtlı ürün özellikleri: {aspect_summary}"
        f"\nTekrarlanan yorum terimleri: {theme_summary}"
        "\nÖne çıkan yorumlar:\n- " + "\n- ".join(quotes)
    )
    if run and run["analysis_criteria"]:
        insight += f"\nAnaliz ölçütü: {run['analysis_criteria']}"
    evidence_refs = [
        {
            "review_id": e["review_id"],
            "record_id": e["record_id"],
            "source_name": e["source_name"],
            "source_url": e["source_url"],
            "review_date": e["review_date"],
            "fetched_at": e["fetched_at"],
            "review_text": e["review_text"],
            "rating": e["rating"],
        }
        for e in evidences
    ]
    return _save_or_update_pending_analysis_report(
        conn,
        run_id,
        "review_demand",
        insight,
        evidence_refs,
        "sufficient" if len(evidences) >= 3 else "insufficient",
        (
            "Yorum özetini desteklemek için en az 3 kaynaklı yorum önerilir."
            if len(evidences) < 3
            else None
        ),
    )


# Katman: nesne tabanlı ajan cepheleri. Her sınıf DB bağlantısını saklayıp fonksiyon tabanlı ajanlara yönlendirir.
# Mevcut workflow çağrılarıyla uyumludur; ayrı bir veri işleme veya karar mantığı eklemez.
# Üç sınıf ortak soyut tabandan türemez; aynı run(run_id) çağrı biçimiyle farklı uzman işlevleri sunar.
