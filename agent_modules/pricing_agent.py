"""Fiyat/rakip karşılaştırmasını ve sorgu geçmişi analizlerini yürütür."""

from . import helpers as _helpers
# Eski agents.py tek modülündeki ortak import ve yardımcı adlarını bu alt modüle taşır.
globals().update({name: value for name, value in vars(_helpers).items() if not name.startswith("__")})

def compare_query_history(
    conn: sqlite3.Connection,
    run_id: str,
) -> dict[str, Any] | None:
    """Compare the current query with its most recent completed run in the same category."""
    run = conn.execute(
        """
        SELECT researcher_query, selected_category
        FROM research_runs
        WHERE run_id = ?
        """,
        (run_id,),
    ).fetchone()
    if run is None:
        raise ValueError(f"Araştırma koşusu bulunamadı: {run_id}")

    # Yalnızca aynı normalize sorgu/kategori kapsamındaki en son tamamlanmış koşu kıyas tabanıdır.
    previous_run = conn.execute(
        """
        SELECT run_id, created_at
        FROM research_runs
        WHERE run_id != ?
          AND status = 'completed'
          AND LOWER(TRIM(researcher_query)) = LOWER(TRIM(?))
          AND COALESCE(LOWER(TRIM(selected_category)), '') =
              COALESCE(LOWER(TRIM(?)), '')
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (
            run_id,
            run["researcher_query"],
            run["selected_category"],
        ),
    ).fetchone()
    if previous_run is None:
        return None

    def load_observations(observation_run_id: str) -> list[dict[str, Any]]:
        # Ret/dupe, eski yedek veriler ve bozuk fiyatlar geçmiş metriği kirletmemelidir.
        rows = conn.execute(
            """
            SELECT record_id, canonical_id, raw_title, source_name, price,
                   currency, data_quality_flags, missing_duplicate_flag,
                   review_status
            FROM raw_product_records
            WHERE run_id = ?
              AND price > 0
              AND COALESCE(missing_duplicate_flag, 'none')
                  NOT IN ('duplicate', 'missing_and_duplicate')
              AND review_status != 'analyst_rejected'
            """,
            (observation_run_id,),
        ).fetchall()
        observations = []
        for row in rows:
            try:
                flags = json.loads(row["data_quality_flags"] or "[]")
            except (TypeError, json.JSONDecodeError):
                flags = []
            if not isinstance(flags, list) or "historical_database_fallback" in flags:
                continue
            try:
                price = float(row["price"])
            except (TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(price) or price <= 0:
                continue
            canonical_id = row["canonical_id"]
            title_key = normalize_text(row["raw_title"])
            if not canonical_id and not title_key:
                continue
            observations.append(
                {
                    "product_key": (
                        f"id:{canonical_id}"
                        if canonical_id
                        else f"title:{title_key}"
                    ),
                    "price": price,
                    "currency": str(row["currency"] or "TRY").strip().upper(),
                    "source_name": str(row["source_name"] or "").strip(),
                }
            )
        return observations

    current = load_observations(run_id)
    previous = load_observations(previous_run["run_id"])
    # Ürün anahtarı yanında para birimi de anahtara katılır; farklı para birimleri asla karşılaştırılmaz.
    current_prices: dict[tuple[str, str], list[float]] = {}
    previous_prices: dict[tuple[str, str], list[float]] = {}
    for observation in current:
        current_prices.setdefault(
            (observation["product_key"], observation["currency"]), []
        ).append(observation["price"])
    for observation in previous:
        previous_prices.setdefault(
            (observation["product_key"], observation["currency"]), []
        ).append(observation["price"])

    common_keys = sorted(current_prices.keys() & previous_prices.keys())
    price_changes = []
    for key in common_keys:
        current_average = sum(current_prices[key]) / len(current_prices[key])
        previous_average = sum(previous_prices[key]) / len(previous_prices[key])
        price_changes.append(
            {
                "currency": key[1],
                "current_average": current_average,
                "previous_average": previous_average,
                "change_percent": (
                    (current_average - previous_average) / previous_average * 100
                    if previous_average > 0
                    else None
                ),
            }
        )

    currency_counts: dict[str, int] = {}
    for change in price_changes:
        currency_counts[change["currency"]] = (
            currency_counts.get(change["currency"], 0) + 1
        )
    comparison_currency = (
        max(currency_counts, key=lambda currency: (currency_counts[currency], currency))
        if currency_counts
        else None
    )
    comparable_changes = [
        change
        for change in price_changes
        if change["currency"] == comparison_currency
        and change["change_percent"] is not None
    ]
    # Tek bir özet para birimi seçmek, TRY ve diğer para birimlerinin ortalamasını karıştırmayı önler.
    current_average_price = (
        sum(item["current_average"] for item in comparable_changes)
        / len(comparable_changes)
        if comparable_changes
        else None
    )
    previous_average_price = (
        sum(item["previous_average"] for item in comparable_changes)
        / len(comparable_changes)
        if comparable_changes
        else None
    )
    current_lowest = [
        price
        for (product_key, currency), prices in current_prices.items()
        if currency == comparison_currency
        and (product_key, currency) in common_keys
        for price in prices
    ]
    previous_lowest = [
        price
        for (product_key, currency), prices in previous_prices.items()
        if currency == comparison_currency
        and (product_key, currency) in common_keys
        for price in prices
    ]
    current_sources = sorted(
        {item["source_name"] for item in current if item["source_name"]},
        key=str.casefold,
    )
    previous_sources = sorted(
        {item["source_name"] for item in previous if item["source_name"]},
        key=str.casefold,
    )
    current_source_set = {source.casefold() for source in current_sources}
    previous_source_set = {source.casefold() for source in previous_sources}
    previous_names_by_key = {source.casefold(): source for source in previous_sources}
    current_names_by_key = {source.casefold(): source for source in current_sources}

    return {
        "previous_run_id": previous_run["run_id"],
        "previous_run_created_at": previous_run["created_at"],
        "currency": comparison_currency,
        "comparable_product_count": len(comparable_changes),
        "average_price_change_percent": (
            (current_average_price - previous_average_price)
            / previous_average_price
            * 100
            if current_average_price is not None
            and previous_average_price is not None
            and previous_average_price > 0
            else None
        ),
        "current_average_price": current_average_price,
        "previous_average_price": previous_average_price,
        "current_lowest_price": min(current_lowest) if current_lowest else None,
        "previous_lowest_price": min(previous_lowest) if previous_lowest else None,
        "lowest_price_difference": (
            min(current_lowest) - min(previous_lowest)
            if current_lowest and previous_lowest
            else None
        ),
        "added_sources": sorted(
            (
                current_names_by_key[key]
                for key in current_source_set - previous_source_set
            ),
            key=str.casefold,
        ),
        "removed_sources": sorted(
            (
                previous_names_by_key[key]
                for key in previous_source_set - current_source_set
            ),
            key=str.casefold,
        ),
        "current_sources": current_sources,
        "previous_sources": previous_sources,
    }


def _history_comparison_summary(comparison: dict[str, Any] | None) -> str:
    """Format database-derived history metrics for analyst-facing report text."""
    if comparison is None:
        return "Geçmiş karşılaştırması: aynı sorgu ve kategori için önceki tamamlanmış koşu bulunamadı."
    previous_run_id = comparison["previous_run_id"]
    parts = [f"Önceki koşu ({previous_run_id}) ile geçmiş karşılaştırması:"]
    percent_change = comparison["average_price_change_percent"]
    currency = comparison["currency"] or "ortak para birimi"
    if percent_change is not None:
        parts.append(
            f"karşılaştırılabilir {comparison['comparable_product_count']} ürünün "
            f"ortalama fiyat değişimi %{percent_change:+.2f} ({currency})"
        )
    else:
        parts.append("ortak ürün/para biriminde karşılaştırılabilir fiyat bulunamadı")
    lowest_difference = comparison["lowest_price_difference"]
    if lowest_difference is not None:
        parts.append(
            f"en düşük fiyat farkı {lowest_difference:+.2f} {currency}"
        )
    if comparison["added_sources"]:
        parts.append("yeni kaynaklar: " + ", ".join(comparison["added_sources"]))
    if comparison["removed_sources"]:
        parts.append(
            "artık görünmeyen kaynaklar: "
            + ", ".join(comparison["removed_sources"])
        )
    if not comparison["added_sources"] and not comparison["removed_sources"]:
        parts.append("öne çıkan kaynak kümesi değişmedi")
    return "; ".join(parts) + "."


# Katman: uzman ajan 2 / fiyat ve rakip gözlemi. Bağlantı ve koşu kimliğini alır.
# Dönüş: kanıtlı rapor kimliği; aynı kaynak içindeki tarih değişimini kaynaklar arası farktan ayırır.
# Bu ajan yalnızca gözlemleri karşılaştırır; otomatik fiyatlama, satın alma veya mağaza değişikliği yapmaz.
def run_price_competitor_agent(conn: sqlite3.Connection, run_id: str) -> str:
    """Gözlenen ürün fiyatlarını karşılaştırır ve rapor kimliğini döndürür."""
    # Eşleşmiş ürünlerin fiyatlarını para birimi ve kaynak bazında karşılaştırır.
    run = conn.execute(
        """
        SELECT date_range_start, date_range_end, selected_category,
               analysis_criteria, campaign_context
        FROM research_runs WHERE run_id = ?
        """,
        (run_id,),
    ).fetchone()
    # Sıralama ile ortak tarih yedeğini belirlemek için önce yalnızca bu koşunun kategori kayıtları alınır.
    run_scope_query = (
        "SELECT record_id, canonical_id, fetched_at "
        "FROM raw_product_records WHERE run_id = ? "
        "AND COALESCE(missing_duplicate_flag, 'none') "
        "NOT IN ('duplicate', 'missing_and_duplicate')"
    )
    run_scope_params: list[Any] = [run_id]
    if run and run["selected_category"]:
        run_scope_query += " AND LOWER(raw_category) = LOWER(?)"
        run_scope_params.append(run["selected_category"])
    run_scope_rows = conn.execute(run_scope_query, run_scope_params).fetchall()
    scoped_run_rows, date_scope_fallback = _apply_run_date_scope(
        run_scope_rows,
        run["date_range_start"] if run else None,
        run["date_range_end"] if run else None,
    )
    date_scope_record_ids = [row["record_id"] for row in scoped_run_rows]
    date_scope_warning = (
        _date_scope_warning(run["date_range_start"], run["date_range_end"])
        if date_scope_fallback and run
        else None
    )
    history_summary = _history_comparison_summary(
        compare_query_history(conn, run_id)
    )
    # Fiyat/rakip karşılaştırması yalnızca ortak tarih kapsamına giren koşu ürünlerinin kanonik kimliklerini izler.
    canonical_ids = list(
        dict.fromkeys(
            row["canonical_id"]
            for row in scoped_run_rows
            if row["canonical_id"] is not None
        )
    )
    # Eşleşmiş kanonik ürün geçmişini de sorguya katar; eşleşme yoksa yalnızca bu koşuyu kullanır.
    # Yinelenen gözlemler dışlanır ve tarih sınırları koşu kapsamından parametreli filtrelenir.
    if canonical_ids:
        clauses = [
            "canonical_id IN (" + ",".join("?" for _ in canonical_ids) + ")",
            "COALESCE(missing_duplicate_flag, 'none') NOT IN ('duplicate', 'missing_and_duplicate')",
        ]
        params: list[str] = list(canonical_ids)
        # Tarih aralığı yeni koşuyla kesişmiyorsa fiyat raporu sıralamayla aynı koşu kayıtlarını kullanır.
        if date_scope_fallback:
            clauses.append(
                "record_id IN (" + ",".join("?" for _ in date_scope_record_ids) + ")"
            )
            params.extend(date_scope_record_ids)
        elif run and run["date_range_start"]:
            clauses.append("fetched_at >= ?")
            params.append(run["date_range_start"])
        if not date_scope_fallback and run and run["date_range_end"]:
            clauses.append("fetched_at <= ?")
            params.append(run["date_range_end"] + "T23:59:59.999999")
        rows = conn.execute(
            """
            SELECT record_id, canonical_id, source_name, source_url, raw_title,
                   price, currency, stock_status, fetched_at
            FROM raw_product_records
            WHERE """ + " AND ".join(clauses) + """
            ORDER BY fetched_at ASC
            """,
            params,
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT record_id, canonical_id, source_name, source_url, raw_title,
                   price, currency, stock_status, fetched_at
            FROM raw_product_records
            WHERE run_id = ?
              AND COALESCE(missing_duplicate_flag, 'none')
                  NOT IN ('duplicate', 'missing_and_duplicate')
            ORDER BY fetched_at ASC
            """,
            (run_id,),
        ).fetchall()
        # Kanonik eşleşme bulunmayan dal da aynı tarih yedeğini uygular, böylece kayıtlar sessizce kaybolmaz.
        rows, date_scope_fallback = _apply_run_date_scope(
            rows,
            run["date_range_start"] if run else None,
            run["date_range_end"] if run else None,
        )
        if date_scope_fallback and run:
            date_scope_warning = _date_scope_warning(
                run["date_range_start"],
                run["date_range_end"],
            )

    price_rows = [r for r in rows if r["price"] is not None and r["price"] > 0]
    # Fiyat yokken fiyat kıyaslaması üretmez ve raporu kanıt yetersiz olarak işaretler.
    # Bu dalda kaynak URL/tarih kaydı korunur; fiyat bilgisi üretilmez veya tahmin edilmez.
    if not price_rows:
        evidence = [
            {
                "record_id": r["record_id"],
                "canonical_id": r["canonical_id"],
                "source_name": r["source_name"],
                "source_url": r["source_url"],
                "fetched_at": r["fetched_at"],
                "price": None,
                "currency": r["currency"] or "TRY",
                "stock_status": r["stock_status"],
            }
            for r in rows
        ]
        collected_details = [
            f"[{r['source_name']}]: \"{r['raw_title']}\" "
            f"({r['fetched_at']}; fiyat bilgisi yok; kaynak: {r['source_url']})"
            for r in rows
        ]
        if collected_details:
            insight = (
                "Geçerli fiyat kaydı bulunamadı; fiyat bilgisi bu sonuçlarda yer almıyor. "
                "Toplanan kayıtlar:\n- " + "\n- ".join(collected_details)
            )
        else:
            insight = (
                "Geçerli fiyat kaydı bulunamadı; fiyat bilgisi bu sonuçlarda yer almıyor. "
                "Bu sorguda toplanan ürün kaydı bulunmuyor."
            )
        if run and run["analysis_criteria"]:
            insight += f"\nAnaliz ölçütü: {run['analysis_criteria']}"
        if run and run["campaign_context"]:
            insight += (
                "\nKampanya yorumu için analist bağlamı (kaynakta doğrulanmış "
                f"kampanya iddiası değildir): {run['campaign_context']}"
            )
        # Boş fiyat sonucu bile kapsam yedeği uygulandığını rapor açıklamasında görünür kılar.
        if date_scope_warning:
            insight += "\n" + date_scope_warning
        insight += f"\n\n{history_summary}"
        return _save_or_update_pending_analysis_report(
            conn,
            run_id,
            "price_competitor",
            insight,
            evidence,
            "insufficient",
            "Seçilen dönem ve kaynaklarda karşılaştırılabilir geçerli fiyat bulunamadı.",
        )

    evidence = [
        {
            "record_id": r["record_id"],
            "canonical_id": r["canonical_id"],
            "raw_title": r["raw_title"],
            "source_name": r["source_name"],
            "source_url": r["source_url"],
            "price": r["price"],
            "currency": r["currency"] or "TRY",
            "stock_status": r["stock_status"],
            "fetched_at": r["fetched_at"],
        }
        for r in price_rows
    ]
    # Ürün grubu içinde aynı kaynağın tarih farkı ile kaynaklar arası fiyat farkını ayrı tutar.
    # Para birimleri ayrı gruplandığından farklı para birimleri doğrudan karşılaştırılmaz.
    grouped: dict[str, list[sqlite3.Row]] = {}
    for row in price_rows:
        grouped.setdefault(row["canonical_id"] or row["raw_title"], []).append(row)
    comparisons: list[str] = []
    for product_rows in grouped.values():
        product_title = product_rows[0]["raw_title"]
        source_groups: dict[tuple[str, str], list[sqlite3.Row]] = {}
        for row in product_rows:
            source_groups.setdefault(
                (row["source_name"], row["currency"] or "TRY"), []
            ).append(row)
        source_lines: list[str] = []
        for (source_name, currency), observations in source_groups.items():
            dates = {row["fetched_at"][:10] for row in observations}
            ordered = sorted(observations, key=lambda row: row["fetched_at"])
            if len(dates) >= 2:
                delta = ordered[-1]["price"] - ordered[0]["price"]
                trend = f"zaman içi fark {delta:+.2f} {currency}"
            else:
                trend = "tek tarihli gözlem; zaman içi değişim hesaplanamıyor"
            observations_text = "; ".join(
                f"{row['fetched_at']} {row['price']:.2f} {currency} "
                f"(stok: {row['stock_status'] or 'unknown'})"
                for row in ordered
            )
            source_lines.append(f"{source_name}: {trend}. {observations_text}")

        source_currencies: dict[str, set[str]] = {}
        for (source_name, currency), _observations in source_groups.items():
            source_currencies.setdefault(currency, set()).add(source_name)
        competitor_lines: list[str] = []
        for currency, source_names in source_currencies.items():
            comparable = [
                row
                for row in product_rows
                if (row["currency"] or "TRY") == currency
            ]
            if len(source_names) >= 2:
                lowest = min(comparable, key=lambda row: row["price"])
                highest = max(comparable, key=lambda row: row["price"])
                competitor_lines.append(
                    f"{currency} cinsinden kaynaklar arası gözlem: en düşük "
                    f"{lowest['price']:.2f} ({lowest['source_name']}), en yüksek "
                    f"{highest['price']:.2f} ({highest['source_name']}); "
                    "fark zaman içi değişim olarak yorumlanmamalıdır."
                )
        change_text = "\n  ".join(source_lines + competitor_lines)
        comparisons.append(
            f"{product_title}:\n  {change_text}"
        )
    insight = (
        f"{len(price_rows)} fiyat gözlemi, {len(grouped)} eşleşen ürün için karşılaştırıldı. "
        "Zaman içi fiyat değişimi aynı kaynakta farklı tarihlerdeki kayıtlarla; "
        "rakip fiyat farkı ise kaynaklar arası gözlemlerle ayrı hesaplandı. "
        "Yalnızca kayıtlı fiyat ve stok verileri kullanıldı:\n- "
        + "\n- ".join(comparisons)
    )
    if run and run["analysis_criteria"]:
        insight += f"\n\nAnaliz ölçütü: {run['analysis_criteria']}"
    if run and run["campaign_context"]:
        insight += (
            "\nKampanya yorumu için analist bağlamı (kaynakta doğrulanmış kampanya "
            f"iddiası değildir): {run['campaign_context']}"
        )
    # Fiyat karşılaştırması seçilen aralıkla örtüşmeyen koşu kayıtlarını kullandıysa uyarıyı korur.
    if date_scope_warning:
        insight += "\n\n" + date_scope_warning
    insight += f"\n\n{history_summary}"
    return _save_or_update_pending_analysis_report(
        conn, run_id, "price_competitor", insight, evidence
    )


# Katman: yorum kanıtı erişimi. SQLite bağlantısı ve run_id alır; kategori/tarih kapsamını uygular.
# Dönüş: ürün kaydına bağlı yorum sözlükleri; kaynak URL, yayın tarihi ve edinim zamanı birlikte korunur.
