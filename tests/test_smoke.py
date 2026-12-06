"""Ağ veya dış API kullanmadan temel veri kurallarını doğrulayan hızlı testler."""

import importlib
import os
import unittest
from unittest.mock import patch

from connectors import _parse_average_rating, _parse_price
import llm_client
from workflow import _deduplicate_product_candidates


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

    def test_localized_prices_and_ratings_parse(self):
        # Türkçe binlik/ondalık biçimleri ile yüzde puanlar ortak sayısal ölçeğe indirgenir.
        self.assertEqual(_parse_price("12.450,00 TL"), 12450.0)
        self.assertEqual(_parse_price("₺12.450"), 12450.0)
        self.assertEqual(_parse_price("12450 TL"), 12450.0)
        self.assertIsNone(_parse_price("0 TL"))
        self.assertEqual(_parse_average_rating("4,7 / 5"), 4.7)
        self.assertEqual(_parse_average_rating("80%"), 4.0)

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

    def test_missing_gemini_key_has_actionable_notice(self):
        # Yapılandırma uyarısı yalnızca değişken adını söyler; anahtar değeri asla gösterilmez.
        with patch.dict(
            os.environ,
            {
                "LLM_PROVIDER": "gemini",
                "GEMINI_API_KEY": "",
                "GOOGLE_API_KEY": "",
                "OPENAI_API_KEY": "",
            },
        ):
            notice = llm_client.get_llm_configuration_notice()

        self.assertIn("GEMINI_API_KEY", notice)
        self.assertIn(".env", notice)

    def test_rejected_gemini_key_has_user_facing_notice(self):
        # Sahte HTTP 403, geçersiz anahtar geri bildirimini ağ erişimi olmadan doğrular.
        llm_client.reset_llm_diagnostics()
        error = llm_client.HTTPError(
            "https://example.test",
            403,
            "Forbidden",
            {},
            None,
        )
        try:
            with patch.dict(
                os.environ,
                {
                    "LLM_PROVIDER": "gemini",
                    "GEMINI_API_KEY": "test-placeholder",
                    "GOOGLE_API_KEY": "",
                    "OPENAI_API_KEY": "",
                },
            ), patch("llm_client.urlopen", side_effect=error):
                with self.assertLogs("llm_client", level="WARNING"):
                    self.assertIsNone(
                        llm_client._post_json("https://example.test", {}, {})
                    )
                notice = llm_client.get_llm_runtime_notice()
        finally:
            llm_client.reset_llm_diagnostics()

        self.assertIn("GEMINI_API_KEY", notice)
        self.assertIn("anahtar", notice)


if __name__ == "__main__":
    unittest.main()
