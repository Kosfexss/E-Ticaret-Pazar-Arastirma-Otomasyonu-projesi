"""Ağ veya dış API kullanmadan temel veri kurallarını doğrulayan hızlı testler."""

import importlib
import json
import os
import sqlite3
import sys
import tempfile  # Yorum JSON içe aktarımını disk veritabanı kullanmadan sınamak için geçici dosya sağlar.
import unittest
from contextlib import nullcontext  # Robots red yanıtını ağsız HTTP kapısı testlerinde kullanır.
from pathlib import Path  # Geçici yorum dosyasını Windows uyumlu biçimde yazar.
from types import SimpleNamespace
from unittest.mock import patch

# Sahte sağlayıcı yanıtlarında gerçek HTTP hata tipini kullanarak ağ erişimini engeller.
from urllib.error import HTTPError

import agents
import connectors  # Canlı arama sınıflaması ve dosya bağlayıcısının aynı testte doğrulanmasını sağlar.
import database
import main  # Değerlendirme regresyonu, üretimde çağrılan metrik giriş noktasını doğrular.
import rag_engine
from agents import (
    _extract_page_product_data,
    _is_allowed_ecommerce_url,
    _is_product_result_url,
    _parse_price as _parse_agent_price,
)
from connectors import _parse_average_rating, _parse_price
import llm_client
from workflow import _deduplicate_product_candidates, rank_run_records


class SmokeTests(unittest.TestCase):
    """Toplama, sıralama ve modül başlangıcı için küçük regresyon kontrolleri."""

    def test_core_modules_import(self):
        # İçe aktarımlar modül sözleşmelerini doğrular; bu test hiçbir araştırma başlatmaz.
        modules = (
            "agents",
            "connectors",
            "database",
            "llm_client",
            "main",
            "rag_engine",
            "web_collector",
            "workflow",
        )
        for module_name in modules:
            with self.subTest(module=module_name):
                self.assertIsNotNone(importlib.import_module(module_name))

    def test_robots_policy_is_cached_and_failed_lookup_denies_access(self):
        # robots.txt izni önbelleğe alınmalı; erişim hatası ürün sayfası isteğini kapalı tutmalıdır.
        class FakeResponse:
            """Robots dosyası için ağsız HTTP yanıtı taklidi sağlar."""

            def __init__(self, body):
                """Yanıt gövdesini read çağrısına hazırlayarak saklar."""
                self.body = body

            def __enter__(self):
                """Context manager içinde aynı sahte yanıtı döndürür."""
                return self

            def __exit__(self, *_args):
                """Sahte yanıtı kapatılabilir urllib nesnesi gibi kullanıma sunar."""
                return False

            def read(self, _limit):
                """RobotFileParser için önceden belirlenmiş UTF-8 kurallarını döndürür."""
                return self.body

        class FakeOpener:
            """Her origin için robots HTTP çağrısı sayısını gözlemleyen opener taklididir."""

            def __init__(self):
                """Sahte ağ çağrısı sayacını sıfırlar."""
                self.calls = 0

            def open(self, _request, timeout):
                """İzinli/kısıtlı yolları belirten robots.txt yanıtını timeout ile üretir."""
                self.calls += 1
                return FakeResponse(
                    b"User-agent: MarketResearch\nDisallow: /private\n"
                )

        # İzole önbellekler testlerin gerçek host durumunu veya birbirini etkilemesini engeller.
        fake_opener = FakeOpener()
        with patch("connectors.build_opener", return_value=fake_opener), patch(
            "connectors._ROBOTS_POLICY_CACHE", {}
        ), patch("connectors._ROBOTS_POLICY_LOCKS", {}), patch(
            "connectors._DOMAIN_REQUEST_LOCKS", {}
        ), patch("connectors._DOMAIN_LAST_REQUEST", {}), patch(
            "connectors.time.sleep"
        ):
            allowed_policy = connectors._robots_parser_for(
                "https://shop.example/product"
            )
            cached_policy = connectors._robots_parser_for(
                "https://shop.example/another-product"
            )
            with connectors._site_request_permit(
                "https://shop.example/product"
            ) as product_allowed:
                self.assertTrue(product_allowed)
            with connectors._site_request_permit(
                "https://shop.example/private/reviews"
            ) as private_allowed:
                self.assertFalse(private_allowed)

        self.assertIs(allowed_policy, cached_policy)
        self.assertEqual(fake_opener.calls, 1)

    def test_robots_network_failure_fails_closed(self):
        # robots.txt timeout'u hiçbir sayfa çağrısına izin vermemeli ve kısa süre önbellekte kalmalıdır.
        with patch(
            "connectors.build_opener",
            side_effect=TimeoutError("robots isteği zaman aşımına uğradı"),
        ) as build_opener, patch("connectors._ROBOTS_POLICY_CACHE", {}), patch(
            "connectors._ROBOTS_POLICY_LOCKS", {}
        ), patch("connectors._DOMAIN_REQUEST_LOCKS", {}), patch(
            "connectors._DOMAIN_LAST_REQUEST", {}
        ):
            blocked_policy = connectors._robots_parser_for(
                "https://timeout.example/product"
            )
            cached_policy = connectors._robots_parser_for(
                "https://timeout.example/another-product"
            )

        self.assertIs(blocked_policy, cached_policy)
        self.assertFalse(
            blocked_policy.can_fetch("MarketResearch", "https://timeout.example/product")
        )
        self.assertEqual(build_opener.call_count, 1)

    def test_site_domain_minimum_interval_is_enforced(self):
        # Aynı host için arka arkaya izinler, isteğin başlangıç zamanları arasında en az bir saniye bırakır.
        class AllowAllRobots:
            """Hız sınırı sınamasında ağsız, tüm yolları izinli robots parser'ıdır."""

            def can_fetch(self, _user_agent, _url):
                """Test URL'sinin robots politikasına uygun olduğunu bildirir."""
                return True

            def crawl_delay(self, _user_agent):
                """Ek robots crawl-delay belirtilmediğini bildirir."""
                return None

            def request_rate(self, _user_agent):
                """Ek robots request-rate belirtilmediğini bildirir."""
                return None

        # Kontrollü saat iki domain rezervasyonu arasındaki bekleme miktarını deterministik kılar.
        with patch(
            "connectors._robots_parser_for",
            return_value=AllowAllRobots(),
        ), patch("connectors._SITE_MIN_INTERVAL_SECONDS", 1.0), patch(
            "connectors._DOMAIN_REQUEST_LOCKS", {}
        ), patch("connectors._DOMAIN_LAST_REQUEST", {}), patch(
            "connectors.time.monotonic",
            side_effect=[100.0, 100.0, 100.25, 101.0],
        ), patch("connectors.time.sleep") as sleep:
            with connectors._site_request_permit("https://rate.example/one") as first:
                self.assertTrue(first)
            with connectors._site_request_permit("https://rate.example/two") as second:
                self.assertTrue(second)

        sleep.assert_called_once_with(0.75)

    def test_product_page_and_api_skip_http_when_robots_denies(self):
        # Hem HTML ürünü hem API adapter'ı robots red verildiğinde gerçek HTTP taşımasına ulaşmamalıdır.
        with patch("agents._is_public_http_url", return_value=True), patch(
            "agents._site_request_permit",
            return_value=nullcontext(False),
        ), patch("agents._PRODUCT_PAGE_OPENER.open") as page_open:
            page_data = agents._fetch_product_page_data(
                "https://shop.example/product"
            )

        self.assertIsNone(page_data)
        page_open.assert_not_called()

        # API çağrısı robots red durumunu açık PermissionError ile yüzeye çıkarır.
        with patch(
            "connectors._site_request_permit",
            return_value=nullcontext(False),
        ), patch("connectors.build_opener") as build_opener:
            with self.assertRaises(PermissionError):
                connectors._fetch_api_json(
                    {"endpoint": "https://api.example/products"}
                )

        build_opener.return_value.open.assert_not_called()

    def test_localized_prices_and_ratings_parse(self):
        # Türkçe binlik/ondalık biçimleri ile yüzde puanlar ortak sayısal ölçeğe indirgenir.
        self.assertEqual(_parse_price("12.450,00 TL"), 12450.0)
        self.assertEqual(_parse_price("₺12.450"), 12450.0)
        self.assertEqual(_parse_price("12450 TL"), 12450.0)
        self.assertIsNone(_parse_price("0 TL"))
        self.assertEqual(_parse_average_rating("4,7 / 5"), 4.7)
        self.assertEqual(_parse_average_rating("80%"), 4.0)

    def test_price_parser_prefers_product_price_over_contextual_amounts(self):
        # Gerçek arama özeti biçimleri taksit/indirim/kargo ve yerel sayı yazımlarını kapsar.
        scenarios = [
            ("31.999 TL, 12 ay x 2.666,58 TL taksit", 31999.0),
            ("31.999 TL 12 ay x 2.666,58 TL taksit", 31999.0),  # Arada virgül olmasa da taksit tutarı ürün fiyatı yerine geçmemelidir.
            ("31.999 TL yerine 34.999 TL", 31999.0),
            ("fiyatı 31.999 TL; 2.000 TL indirim", 31999.0),
            ("2.000 TL indirim, ürün fiyatı 31.999 TL", 31999.0),
            ("Eski fiyat 34.999 TL, yeni fiyat 31.999 TL", 31999.0),
            ("34.999 TL eski fiyat, şimdi 31.999 TL", 31999.0),
            ("12 ay x 2.666,58 TL taksit", None),
            ("Taksit tutarı: 2.666,58 TL", None),
            ("Kargo ücreti: 49,90 TL", None),
            ("49,90 TL kargo bedeli", None),
            ("Kargo 99 TL, ürün 31.999 TL", 31999.0),
            ("Ürün 31.999 TL; kargo 99 TL", 31999.0),
            ("₺31.999,90", 31999.9),
            ("31.999,90 TL", 31999.9),
            ("TRY 31,999.90", 31999.9),
            ("31 999,90 TL", 31999.9),
            ("31.999 TL", 31999.0),
            ("31999 TL", 31999.0),
            ("TL 31.999", 31999.0),
            ("Fiyat: 31.999 TL", 31999.0),
            ("31.999 ₺", 31999.0),
            ("₺1.234.567,89", 1234567.89),
            ("31.999 TL + 2.000 TL indirim", 31999.0),
            ("31.999 TL; 299 TL kargo", 31999.0),
            ("Ürün bugün 31.999 TL", 31999.0),
            ("", None),
            ("   ", None),
            ("Fiyat bilgisi bulunamadı", None),
            ("Taksit 2.666,58 TL", None),
            ("0 TL", None),
            ("2.000 TL indirim", None),
            ("Kargo ücretsiz, fiyat 31.999 TL", 31999.0),
            ("31.999 TL, ücretsiz kargo", 31999.0),
            ("31.999 TL kargo ücretsiz", 31999.0),  # Ücretsiz kargo ifadesi ürünün geçerli fiyatını elememelidir.
            ("12 x 2.666,58 TL", None),
            ("2.666,58 TL x 12 ay taksit", None),
            ("Fiyat 2026 TL", None),
            ("11.999,99 TL yerine 10.999,99 TL", 11999.99),
        ]
        # Hem arama ajanı hem kaynak bağlayıcısı aynı yanlış tutarları dışarıda bırakmalıdır.
        for summary, expected_price in scenarios:
            with self.subTest(summary=summary):
                self.assertEqual(_parse_agent_price(summary), expected_price)
                self.assertEqual(_parse_price(summary), expected_price)

    def test_schema_product_offer_extracts_price_and_stock(self):
        # JSON-LD Product/Offer kaynağı doğrulanmış fiyatı ve schema.org stok durumunu sağlamalıdır.
        page_html = """
        <p>31.999 TL yerine 34.999 TL</p>
        <script type="application/ld+json">
        {"@context":"https://schema.org","@type":"Product","name":"Telefon",
         "offers":{"@type":"Offer","price":"24999.90","priceCurrency":"TRY",
                   "availability":"https://schema.org/InStock"}}
        </script>
        """

        product_data = _extract_page_product_data(page_html)

        self.assertTrue(product_data["structured_product"])
        self.assertEqual(product_data["structured_price"], 24999.9)
        self.assertEqual(product_data["price"], 24999.9)
        self.assertEqual(product_data["stock_status"], "in_stock")

    def test_missing_offer_price_uses_context_filtered_text_fallback(self):
        # Offer fiyatı eksik olsa da doğrulanmış Product/Offer sayfası güvenli metin yedeğiyle fiyatlanır.
        page_html = """
        <p>Ürün fiyatı 31.999 TL; 2.000 TL indirim</p>
        <script type="application/ld+json">
        {"@context":"https://schema.org","@type":"Product",
         "offers":{"@type":"Offer","availability":"https://schema.org/InStock"}}
        </script>
        """

        product_data = _extract_page_product_data(page_html)

        self.assertTrue(product_data["structured_product"])
        self.assertIsNone(product_data["structured_price"])
        self.assertEqual(product_data["price"], 31999.0)

    def test_microdata_product_offer_and_listing_rejection(self):
        # Microdata Product/Offer hiyerarşisi JSON-LD ile aynı kayıt sözleşmesine dönüştürülmelidir.
        page_html = """
        <div itemscope itemtype="https://schema.org/Product">
          <span itemprop="name">Laptop</span>
          <div itemprop="offers" itemscope itemtype="https://schema.org/Offer">
            <meta itemprop="price" content="31999">
            <link itemprop="availability" href="https://schema.org/OutOfStock">
          </div>
        </div>
        """
        product_data = _extract_page_product_data(page_html)

        self.assertTrue(product_data["structured_product"])
        self.assertEqual(product_data["structured_price"], 31999.0)
        self.assertEqual(product_data["stock_status"], "out_of_stock")
        self.assertFalse(
            _extract_page_product_data("<html><title>Sadece kategori</title></html>")[
                "structured_product"
            ]
        )
        self.assertTrue(
            _is_allowed_ecommerce_url("https://www.trendyol.com/telefon-p-12345")
        )
        self.assertFalse(_is_allowed_ecommerce_url("https://support.trendyol.com/yardim"))
        self.assertFalse(
            _is_allowed_ecommerce_url("https://www.wikipedia.org/wiki/telefon")
        )
        self.assertFalse(
            _is_product_result_url(
                "Telefon Modelleri ve Fiyatları",
                "https://www.trendyol.com/telefon-p-12345",
            )
        )
        self.assertFalse(
            _is_product_result_url(
                "Telefon",
                "https://www.amazon.com.tr/s?k=telefon",
            )
        )

    def test_live_collector_persists_only_structured_offer_and_stock(self):
        # Sahte arama ve sayfa verisi, callback sözleşmesine Offer fiyatı ile gerçek stok durumunu taşımalıdır.
        class FakeSearch:
            """Arama istemcisinin yalnızca sabit Trendyol ürün sonucunu döndüren yerel karşılığıdır."""

            def __init__(self, timeout):
                """Üretim istemcisiyle aynı timeout parametresini kabul eder."""
                self.timeout = timeout

            def text(self, query, region, max_results):
                """Ağ kullanmadan tek bir ürün URL'sini arama sonucu olarak döndürür."""
                return [
                    {
                        "title": "Samsung Galaxy Telefon",
                        "href": "https://www.trendyol.com/samsung/telefon-p-12345",
                        "body": "Görseller ve kişiler. Çok Satanlar. 4.7 puan",
                    }
                ]

        stored_records = []
        stored_reviews = []

        def capture_product(**kwargs):
            """Üretim kayıt callback'inin aldığı alanları testte saklar."""
            stored_records.append(kwargs)
            return "record-1"

        def capture_review(**kwargs):
            """Yalnızca açık yorum alanı verilirse yorum callback'ini kaydeder."""
            stored_reviews.append(kwargs)
            return "review-1"

        # Yapısal sayfa çıktısı sabitlenerek testte arama veya mağaza ağına istek yapılması engellenir.
        page_data = {
            "text": "Samsung Galaxy Telefon",
            "price": 14999.0,
            "rating": 4.8,
            "structured_price": 14999.0,
            "structured_rating": 4.8,
            "currency": "TRY",
            "structured_product": True,
            "stock_status": "in_stock",
        }
        with patch.dict(sys.modules, {"ddgs": SimpleNamespace(DDGS=FakeSearch)}), patch(
            "agents._fetch_product_page_data",
            return_value=page_data,
        ), patch(
            "agents._extract_gemini_live_attributes",
            return_value={},
        ):
            record_ids = agents.collect_live_market_data(
                sqlite3.connect(":memory:"),
                "run-1",
                "Samsung Galaxy Telefon",
                insert_product=capture_product,
                insert_review=capture_review,
            )

        self.assertEqual(record_ids, ["record-1"])
        self.assertEqual(stored_records[0]["price"], 14999.0)
        self.assertEqual(stored_records[0]["stock_status"], "in_stock")
        self.assertEqual(stored_reviews, [])

    def test_search_summary_stays_typed_separately_from_customer_review(self):
        # Arama metni summary türünde kalır; yalnızca açık review alanı yorum ajanına aktarılır.
        search_summary = "Görseller ve kişiler. Çok Satanlar. 4.7 puan"
        actual_review = "Ürünü iki haftadır kullanıyorum, pil ömrü iyi."
        self.assertFalse(agents._is_review_snippet(search_summary))
        self.assertTrue(agents._is_review_snippet(actual_review, "review"))
        self.assertEqual(
            agents._explicit_search_review_text({"body": search_summary}),
            "",
        )
        self.assertEqual(
            agents._explicit_search_review_text({"review_text": actual_review}),
            actual_review,
        )

        # Gemini kanıt yükündeki snippet_type, search result metninin özet olduğunu korur.
        item = {
            "source_url": "https://shop.example/product",
            "title": "Ürün",
            "body": search_summary,
            "summary_type": "summary",
        }
        with patch(
            "agents.generate_grounded_summary",
            return_value='{"results":[]}',
        ) as generate_summary:
            agents._extract_gemini_live_attributes(
                [item],
                {item["source_url"]: {"text": "Yapısal ürün sayfası"}},
            )

        evidence_payload = generate_summary.call_args.kwargs["evidence_payload"]
        self.assertEqual(evidence_payload[0]["snippet_type"], "summary")

    def test_explicit_review_json_is_kept_and_summary_rows_are_skipped(self):
        # Yüklenen JSON yorum kaynağında summary türü dışlanır, gerçek yorum satırı aynen aktarılır.
        with tempfile.TemporaryDirectory() as temp_dir:
            review_path = Path(temp_dir) / "reviews.json"
            review_path.write_text(
                json.dumps(
                    [
                        {"type": "summary", "text": "Görseller ve kişiler. Çok Satanlar"},
                        {
                            "type": "review",
                            "text": "Ürünü iki haftadır kullanıyorum, pil ömrü iyi.",
                            "rating": 5,
                        },
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            # Insert callback'i benzetilerek JSON tür filtresi gerçek SQL yazmadan sınanır.
            review_conn = sqlite3.connect(":memory:")
            try:
                with patch(
                    "connectors.insert_product_review",
                    return_value="review-1",
                ) as insert_review:
                    review_ids = connectors.import_reviews_from_json(
                        review_conn,
                        "record-1",
                        None,
                        review_path,
                    )
            finally:
                # Sahte DB bağlantısı içe aktarma sınaması bitince açık kalmaz.
                review_conn.close()

        self.assertEqual(review_ids, ["review-1"])
        self.assertEqual(insert_review.call_count, 1)
        self.assertEqual(
            insert_review.call_args.kwargs["review_text"],
            "Ürünü iki haftadır kullanıyorum, pil ömrü iyi.",
        )

    def test_past_date_scope_preserves_agent_and_ranking_records(self):
        # Geçmiş aralıkla yeni kayıt uyuşmadığında rapor ve sıralama aynı koşu kaydını korumalıdır.
        conn = database.init_db(":memory:")
        try:
            run_id = database.create_research_run(
                conn,
                "Samsung Galaxy Telefon",
                ["Trendyol"],
                date_start="2020-01-01",
                date_end="2020-12-31",
                category="Telefon",
            )
            record_id = database.insert_raw_product(
                conn,
                run_id,
                "Trendyol",
                "https://www.trendyol.com/samsung/galaxy-telefon-p-12345",
                "Samsung Galaxy Telefon",
                14999.0,
                raw_category="Telefon",
                rating_avg=4.7,
                fetched_at="2026-12-08T12:00:00+00:00",
            )

            report_id = agents.run_product_category_agent(conn, run_id)
            report = conn.execute(
                "SELECT generated_insight, evidence_refs FROM analysis_reports WHERE report_id = ?",
                (report_id,),
            ).fetchone()
            ranking = rank_run_records(conn, run_id)
            rag_evidence = rag_engine.retrieve_relevant_evidence(
                conn,
                "Samsung Galaxy Telefon",
                category="Telefon",
                date_start="2020-01-01",
                date_end="2020-12-31",
            )
            with patch(
                "rag_engine.generate_grounded_summary",
                return_value="Yerel test özeti",
            ):
                rag_draft = rag_engine.build_report_draft(
                    conn,
                    "Samsung Galaxy Telefon",
                    category="Telefon",
                    date_start="2020-01-01",
                    date_end="2020-12-31",
                )

            self.assertIn("Toplam 1 ürün kaydı incelendi", report["generated_insight"])
            self.assertIn("tarihleriyle uyuşmuyor", report["generated_insight"])
            self.assertEqual(
                [item["record_id"] for item in json.loads(report["evidence_refs"])],
                [record_id],
            )
            self.assertTrue(ranking["date_scope_fallback"])
            self.assertIn("tarihleriyle uyuşmuyor", ranking["date_scope_warning"])
            self.assertEqual(
                [item["record_id"] for item in ranking["price_rankings"]],
                [record_id],
            )
            self.assertEqual(set(rag_evidence), {"records", "reviews"})
            self.assertEqual(
                [item["record_id"] for item in rag_evidence["records"]],
                [record_id],
            )
            self.assertIn("tarihleriyle uyuşmuyor", rag_draft["draft"])
        finally:
            # Bellek veritabanı bağlantısı test sonunda kapatılarak diğer testlere durum sızdırmaz.
            conn.close()

    def test_rag_prioritizes_records_matching_more_query_terms(self):
        # Çok kelimeli sorguda tek ortak kelime taşıyan alakasız kayıt, güçlü eşleşmenin önüne geçmemelidir.
        conn = database.init_db(":memory:")
        try:
            # Aynı koşudaki iki kayıt, yalnızca sorgu terimlerinin eşleşme sayısıyla sıralanır.
            run_id = database.create_research_run(
                conn,
                "Samsung Galaxy S25 Telefon",
                ["Trendyol"],
            )
            strong_match_id = database.insert_raw_product(
                conn,
                run_id,
                "Trendyol",
                "https://www.trendyol.com/samsung/galaxy-s25-p-12345",
                "Samsung Galaxy S25 akıllı telefon",
                31999.0,
                raw_brand="Samsung",
                raw_model="Galaxy S25",
                raw_category="Telefon",
                fetched_at="2026-12-08T10:00:00+00:00",
            )
            weak_match_id = database.insert_raw_product(
                conn,
                run_id,
                "Trendyol",
                "https://www.trendyol.com/samsung/tablet-p-12346",
                "Samsung tablet",
                19999.0,
                raw_brand="Samsung",
                raw_model="Tablet",
                raw_category="Tablet",
                fetched_at="2026-12-08T11:00:00+00:00",
            )

            # RAG dönüş sözleşmesi korunur; query-match score yalnızca SQL sıralamasında kullanılır.
            evidence = rag_engine.retrieve_relevant_evidence(
                conn,
                "Samsung Galaxy S25 telefon",
            )

            self.assertEqual(
                [record["record_id"] for record in evidence["records"]],
                [strong_match_id, weak_match_id],
            )
            self.assertEqual(set(evidence), {"records", "reviews"})
        finally:
            # Bellek veritabanı bağlantısı kapatılarak test verisi diğer senaryolara sızdırılmaz.
            conn.close()

    def test_evaluation_metrics_exclude_invalid_product_price_and_evidence(self):
        # Gürültülü kayıtlar onay/tamlık/güven oranlarını yükseltmemeli, sahte referans kanıt sayılmamalıdır.
        conn = database.init_db(":memory:")
        try:
            # Tek koşu, geçerli ve kasıtlı olarak bozuk iki kayıt için ortak metrik kapsamı sağlar.
            run_id = database.create_research_run(
                conn,
                "Samsung Galaxy Telefon",
                ["Trendyol"],
            )
            valid_record_id = database.insert_raw_product(
                conn,
                run_id,
                "Trendyol",
                "https://www.trendyol.com/samsung/telefon-p-12345",
                "Samsung Galaxy Telefon",
                31999.0,
                raw_brand="Samsung",
                raw_model="Galaxy S",
                raw_category="Telefon",
                stock_status="in_stock",
                fetched_at="2026-12-08T10:00:00+00:00",
            )
            invalid_record_id = database.insert_raw_product(
                conn,
                run_id,
                "Trendyol",
                "https://www.trendyol.com/unknown/telefon-p-54321",
                "unknown",
                99_999_999.0,
                raw_brand="unknown",
                raw_model="",
                raw_category="unknown",
                stock_status="unknown",
                quality_flags=["invalid_price"],
                fetched_at="2026-12-08T11:00:00+00:00",
            )
            # Sahte onay ve aralık dışı güven puanı, fiyat kalitesi süzgecinin etkisini sınar.
            conn.execute(
                """
                UPDATE raw_product_records
                SET review_status = 'auto_approved', match_confidence = ?
                WHERE record_id = ?
                """,
                (0.9, valid_record_id),
            )
            conn.execute(
                """
                UPDATE raw_product_records
                SET review_status = 'auto_approved', match_confidence = ?
                WHERE record_id = ?
                """,
                (1.5, invalid_record_id),
            )
            # Geçerli referans ile var olmayan kayıt kimliği kullanan sahte URL aynı paydaya eklenir.
            conn.executemany(
                """
                INSERT INTO analysis_reports (
                    report_id, run_id, agent_type, generated_insight,
                    evidence_refs, analyst_status
                ) VALUES (?, ?, 'test', 'test raporu', ?, 'pending')
                """,
                [
                    ("valid-evidence", run_id, json.dumps([{
                        "record_id": valid_record_id,
                        "source_url": "https://www.trendyol.com/samsung/telefon-p-12345",
                    }])),
                    (
                        "noisy-evidence",
                        run_id,
                        json.dumps([{
                            "record_id": "run-disi-uydurma-kayit",
                            "source_url": "https://www.trendyol.com/samsung/telefon-p-12345",
                        }]),
                    ),
                ],
            )
            conn.commit()

            # Ölçümler mevcut anahtarlarını korurken yalnızca doğrulanmış ürün/fiyat/URL katkısını sayar.
            metrics = main.evaluate_run(conn, run_id)

            self.assertEqual(metrics["field_completeness_rate"], 0.5)
            self.assertEqual(metrics["matching_approval_rate"], 0.5)
            self.assertEqual(metrics["avg_match_confidence"], 0.45)
            self.assertEqual(metrics["auto_approved_records"], 1)
            self.assertEqual(metrics["price_observation_groups"], 1)
            self.assertEqual(metrics["evidence_backed_report_rate"], 0.5)
        finally:
            # Bellek veritabanı bağlantısı test sonunda kapatılarak diğer testlere durum sızdırmaz.
            conn.close()

    def test_duplicate_products_keep_best_record_and_offers(self):
        # Yazım farkı olan aynı SKU tekilleşmeli; güvenilir ana kayıt ve alternatif teklif kalmalıdır.
        candidates = [
            {
                "record_id": "lower-confidence",
                "canonical_id": None,
                "raw_title": "Samsung Galaxy S24 128GB Smartphone",
                "raw_brand": "Samsung",
                "raw_model": "SM-S921B",
                "data_confidence_score": 70.0,
                "match_confidence": 0.7,
                "fetched_at": "2026-01-01",
                "price": 31999.0,
                "currency": "TRY",
                "quality_score": 4.5,
                "source_name": "Store A",
                "source_url": "https://store-a.example/product",
            },
            {
                "record_id": "best-confidence",
                "canonical_id": None,
                "raw_title": "Samsung Galaxy S24 128 GB Akıllı Telefon",
                "raw_brand": "Samsung",
                "raw_model": "SM-S921B",
                "data_confidence_score": 95.0,
                "match_confidence": 0.95,
                "fetched_at": "2026-01-02",
                "price": 30999.0,
                "currency": "TRY",
                "quality_score": 4.6,
                "source_name": "Store B",
                "source_url": "https://store-b.example/product",
            },
        ]

        products = _deduplicate_product_candidates(candidates)

        self.assertEqual(len(products), 1)
        self.assertEqual(products[0]["record_id"], "best-confidence")
        self.assertEqual(
            {offer["record_id"] for offer in products[0]["alternatives"]},
            {"lower-confidence"},
        )
        self.assertEqual(
            {offer["source_name"] for offer in products[0]["price_options"]},
            {"Store A", "Store B"},
        )

    def test_missing_gemini_key_uses_local_grounded_fallback(self):
        # Sağlayıcı anahtarı yokken mevcut istemci API'si ağ isteği yerine yerel özeti kullanmalıdır.
        with patch.dict(
            os.environ,
            {
                "LLM_PROVIDER": "gemini",
                "GEMINI_API_KEY": "",
                "GOOGLE_API_KEY": "",
                "OPENAI_API_KEY": "",
            },
        ):
            # İç yapılandırma çözümleyicisi anahtar yokluğunu None ile bildirir ve fallback korunur.
            self.assertIsNone(llm_client._provider_config())
            summary = llm_client.generate_grounded_summary(
                "Ürün araştırması",
                [],
                "Kanıt bulunamadığı için yerel özet.",
            )

        self.assertEqual(summary, "Kanıt bulunamadığı için yerel özet.")

    def test_rejected_gemini_key_returns_safe_summary_fallback(self):
        # Sahte HTTP 403, var olan taşıma ve fallback arayüzlerini ağ erişimi olmadan doğrular.
        error = HTTPError(
            "https://example.test",
            403,
            "Forbidden",
            {},
            None,
        )
        with patch.dict(
            os.environ,
            {
                "LLM_PROVIDER": "gemini",
                "GEMINI_API_KEY": "test-placeholder",
                "GOOGLE_API_KEY": "",
                "OPENAI_API_KEY": "",
            },
        ), patch("llm_client.urlopen", side_effect=error):
            # Sağlayıcı isteği reddedildiğinde hata kullanıcıya sızmadan kanıta dayalı fallback döner.
            summary = llm_client.generate_grounded_summary(
                "Ürün araştırması",
                [],
                "Sağlayıcı yanıt vermedi; güvenli yerel özet.",
            )

        self.assertEqual(summary, "Sağlayıcı yanıt vermedi; güvenli yerel özet.")


if __name__ == "__main__":
    unittest.main()
