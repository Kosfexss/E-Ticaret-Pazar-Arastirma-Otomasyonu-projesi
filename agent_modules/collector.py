"""Canlı pazar araştırması toplama işlevlerini ortak yardımcılarla yürütür."""

from . import helpers as _helpers
# Eski agents.py tek modülündeki ortak import ve yardımcı adlarını bu alt modüle taşır.
globals().update({name: value for name, value in vars(_helpers).items() if not name.startswith("__")})

def collect_live_market_data(
    conn: sqlite3.Connection,
    run_id: str,
    query: str,
    max_results: int = 6,
    *,
    insert_product: Callable[..., str],
    insert_review: Callable[..., str],
    selected_sources: list[str] | None = None,
    category: str | None = None,
    analysis_criteria: str | None = None,
    campaign_context: str | None = None,
) -> list[str]:
    """Search for product evidence and store results through the database layer callbacks."""
    # Katman: canlı veri toplama. Sorgu/kaynak/kategori kapsamını ve DB kayıt callback'lerini alır.
    # Dönüş: geçerli ürün kayıt kimlikleri; URL/kaynak doğrulaması dışında ürün satın alma veya fiyatlama yapmaz.
    # Arama sonuçlarını seçili alan adı kapsamıyla sınırlar ve callback'lerle kaydeder.
    search_query = query.strip()
    if not search_query or max_results < 1:
        logger.warning("Canlı arama için sorgu boş veya sonuç sayısı geçersiz.")
        return []

    try:
        from ddgs import DDGS
    except ImportError:
        logger.warning("ddgs paketi kurulu değil; canlı web araması atlandı.")
        return []

    allowed_sources = {
        normalize_text(source).removeprefix("www.")
        for source in (selected_sources or [])
        if source and normalize_text(source) != "canlı web araması"
    }
    results: list[dict[str, Any]] = []
    query_variants = [
        search_query,
        *_expanded_live_search_queries(
            search_query,
            category,
            analysis_criteria,
            campaign_context,
        ),
    ]
    # Birden çok site seçilince arama her host için ayrı yapılır, sonuçlar tek listede birleştirilir.
    search_targets = sorted(allowed_sources) if allowed_sources else [""]
    for selected_source in search_targets:
        matched_results: list[dict[str, Any]] = []
        source_result_count = 0
        source_result_urls: set[str] = set()
        attempted_queries: list[str] = []
        for query_variant in query_variants:
            # Seçilen alan adına göre sorguyu daraltır; kaynak adı alan adı değilse tam ifade olarak eklenir.
            if "." in selected_source and " " not in selected_source:
                source_query = f"{query_variant} site:{selected_source}"
            elif selected_source:
                source_query = f'{query_variant} "{selected_source}"'
            else:
                source_query = query_variant
            attempted_queries.append(source_query)
            search_results = None
            # İstemci hata verdiğinde en fazla üç deneme yapılır; kısa artan bekleme ardışık yükü sınırlar.
            for attempt in range(3):
                try:
                    search_results = DDGS(timeout=10).text(
                        source_query,
                        region="tr-tr",
                        max_results=max_results,
                    )
                    break
                except Exception as exc:
                    logger.warning(
                        "Canlı web araması denemesi başarısız: kaynak=%s sorgu=%r "
                        "deneme=%d/3 hata=%s: %s",
                        selected_source or "genel arama",
                        source_query,
                        attempt + 1,
                        type(exc).__name__,
                        exc,
                    )
                    if attempt < 2:
                        time.sleep(0.35 * (attempt + 1))
            if search_results is None:
                continue

            matched_results = _usable_live_search_results(
                search_results, selected_source
            )
            new_results = []
            for result in matched_results:
                result_url = str(result.get("href") or result.get("url") or "")
                normalized_result_url = result_url.rstrip("/").casefold()
                if normalized_result_url not in source_result_urls:
                    source_result_urls.add(normalized_result_url)
                    new_results.append(result)
            if new_results:
                source_result_count = len(source_result_urls)
                if query_variant != search_query:
                    logger.info(
                        "Canlı arama sorgu çeşidi kayıt buldu: kaynak=%s sorgu=%r",
                        selected_source or "genel arama",
                        query_variant,
                    )
                results.extend(new_results)
            else:
                logger.info(
                    "Canlı arama sonuçları kullanılabilir aday üretmedi: kaynak=%s "
                    "sorgu=%r",
                    selected_source or "genel arama",
                    source_query,
                )
        if not source_result_count:
            logger.warning(
                "Canlı arama kullanılabilir sonuç döndürmedi: kaynak=%s sorgu=%r "
                "denenen_sorgular=%s",
                selected_source or "genel arama",
                search_query,
                attempted_queries,
            )
    prepared_results: list[dict[str, Any]] = []
    rejected_result_count = 0
    seen_urls: set[str] = set()
    # Önce arama yanıtlarını doğrular ve mevcut metinden çıkarılabilen ölçümleri toplar.
    for result in results or []:
        if not isinstance(result, dict):
            rejected_result_count += 1
            continue
        title = str(result.get("title") or "").strip()
        source_url = str(result.get("href") or result.get("url") or "").strip()
        body = " ".join(
            str(result.get(field) or "").strip()
            for field in (
                "body",
                "snippet",
                "description",
                "summary",
                "content",
                "meta_description",
            )
            if str(result.get(field) or "").strip()
        )
        parsed_url = urlparse(source_url)
        if not title or parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname:
            rejected_result_count += 1
            continue
        normalized_url = source_url.rstrip("/").casefold()
        if normalized_url in seen_urls:
            continue
        seen_urls.add(normalized_url)

        source_name = parsed_url.hostname.removeprefix("www.")
        if allowed_sources and not any(
            _matches_selected_source(source_name, source)
            for source in allowed_sources
        ):
            rejected_result_count += 1
            continue
        # Kategori/liste başlığı ve mağazaya özgü ürün URL'si HTML indirilmeden kesin olarak doğrulanır.
        if not _is_product_result_url(title, source_url):
            rejected_result_count += 1
            continue
        metadata = (
            result.get("metadata")
            or result.get("metatags")
            or result.get("meta")
            or {}
        )
        text_parts = [title, body, *_flatten_search_text(metadata)]
        snippet = " ".join(part for part in text_parts if part)
        price = _parse_price(snippet)
        if price is None:
            for value in _metadata_values(
                result,
                {"price", "currentprice", "lowprice", "saleprice"},
            ):
                price = _parse_price(f"{value} TL")
                if price is not None:
                    break
        rating = _parse_rating(snippet)
        if rating is None:
            for value in _metadata_values(
                result,
                {
                    "rating",
                    "ratingvalue",
                    "averagerating",
                    "ratingavg",
                    "score",
                },
            ):
                rating = _parse_rating(f"rating: {value}")
                if rating is not None:
                    break
        prepared_results.append(
            {
                "source_name": source_name,
                "source_url": source_url,
                "title": title,
                "body": body,
                "summary_type": "summary" if body else None,
                "review_text": _explicit_search_review_text(result),
                "price": price,
                "rating": rating,
                "currency": "TRY",
            }
        )

    # Snippet'te eksik kalan ölçümler için herkese açık ürün sayfalarının kanıtı sınırlı paralellikle okunur.
    # Ürün kaydı için snippet'e bakılmaksızın her adayın ürün sayfası yapısal veriyle doğrulanır.
    page_urls = {item["source_url"] for item in prepared_results}
    page_data_by_url: dict[str, dict[str, Any]] = {}
    if page_urls:
        with ThreadPoolExecutor(max_workers=min(8, len(page_urls))) as executor:
            futures = {
                executor.submit(_fetch_product_page_data, page_url): page_url
                for page_url in page_urls
            }
            for future in as_completed(futures):
                page_url = futures[future]
                page_data = future.result()
                if page_data is not None:
                    page_data_by_url[page_url] = page_data

    verified_results: list[dict[str, Any]] = []
    for item in prepared_results:
        page_data = page_data_by_url.get(item["source_url"])
        # Yapısal Product/Offer doğrulanması zorunludur; fiyat alanıysa Offer, sayfa metni, arama özeti sırasıyla denenir.
        if not page_data or not page_data["structured_product"]:
            rejected_result_count += 1
            continue
        # Geçerli Offer.price varsa onu seçer; yoksa görünür ürün metni ve en son arama özeti yedeğe alınır.
        selected_price = page_data["structured_price"]
        if selected_price is None:
            selected_price = page_data["price"]
        if selected_price is None:
            selected_price = item["price"]
        if selected_price is None:
            rejected_result_count += 1
            continue
        # Doğrulanmış sayfa stoğu korunurken fiyat öncelik sırası callback sözleşmesi içinde uygulanır.
        item["price"] = selected_price
        item["currency"] = page_data["currency"] or "TRY"
        item["stock_status"] = page_data["stock_status"]
        if page_data["structured_rating"] is not None:
            item["rating"] = page_data["structured_rating"]
        elif item["rating"] is None:
            item["rating"] = page_data["rating"]
        verified_results.append(item)
    prepared_results = verified_results

    gemini_attributes_by_url = _extract_gemini_live_attributes(
        prepared_results,
        page_data_by_url,
    )
    for item in prepared_results:
        gemini_attributes = gemini_attributes_by_url.get(item["source_url"], {})
        if gemini_attributes.get("rating") is not None:
            item["rating"] = gemini_attributes["rating"]
        if gemini_attributes.get("source_name"):
            item["source_name"] = gemini_attributes["source_name"]

    inserted_record_ids: list[str] = []
    # Doğrulanmış Gemini alanları ve yerel ayrıştırıcı yedeği ürün kaydına yazılır.
    for item in prepared_results:
        record_id = insert_product(
            conn=conn,
            run_id=run_id,
            source_name=item["source_name"],
            source_url=item["source_url"],
            raw_title=item["title"],
            price=item["price"],
            currency=item["currency"],
            rating_avg=item["rating"],
            raw_category=category or search_query,
            stock_status=item["stock_status"],
        )
        inserted_record_ids.append(record_id)

        # Müşteri yorumu yalnızca açık yorum alanından gelir; arama özeti ayrı summary türünde kalır.
        if item["review_text"] and _is_review_snippet(
            item["review_text"],
            evidence_type="review",
        ):
            insert_review(
                conn=conn,
                record_id=record_id,
                canonical_id=None,
                source_name=item["source_name"],
                source_url=item["source_url"],
                review_text=item["review_text"],
                rating=None,
            )

    if not inserted_record_ids:
        logger.warning(
            "Canlı arama sonucunda ürün kaydı oluşturulmadı: sorgu=%r kaynaklar=%s "
            "kullanılamayan_sonuç=%d",
            search_query,
            sorted(allowed_sources) if allowed_sources else ["genel arama"],
            rejected_result_count,
        )
    return inserted_record_ids


# Katman: ortak eşleştirme normalizasyonu. Opsiyonel metni alır; küçük harfli, tek boşluklu metin döndürür.
# Aynı başlık/kaynak değerlerini farklı boşluk ve büyük-küçük harf yazımlarına rağmen karşılaştırmayı sağlar.
