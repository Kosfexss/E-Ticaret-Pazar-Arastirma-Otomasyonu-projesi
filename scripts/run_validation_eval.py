"""Etiketli örnekleri yerel çıkarım ve isteğe bağlı Gemini yanıtıyla karşılaştırır."""

# Standart kütüphane modülleri dosya yollarını, raporları, komut satırını ve metinleri yönetir.
import argparse
import json
import math
import os
import re
import sys
from pathlib import Path

# Betik doğrudan scripts içinden başlatıldığında proje kökünü import yoluna ekler.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Mevcut uygulama ayrıştırıcısı ve URL sınıflandırıcısı üretim kodunu değiştirmeden kullanılır.
import agents
import llm_client


# Üç sorgunun etiketli kümeleri, her kayıtta tahmini eşleşme kümesini üretmek için tutulur.
QUERY_CLUSTERS = {
    "Logitech MX Master 3S": "logitech-mx-master-3s",
    "Samsung Galaxy A55 256GB": "samsung-galaxy-a55-256gb",
    "Philips Airfryer XXL HD9870": "philips-airfryer-xxl-hd9870",
}


# Metin karşılaştırması Türkçe büyük/küçük harflerini sadeleştirip noktalama işaretlerini ayırır.
def normalize(text):
    """Eşleştirme için büyük/küçük harften bağımsız, sözcük tabanlı metin üretir."""
    # Türkçe I/İ biçimleri lower dönüşümünden önce ortak biçime çevrilir.
    text = text.replace("İ", "i").replace("I", "ı").casefold()
    # Noktalama sözcük sınırına çevrilerek model numaraları ve terimler korunur.
    return re.sub(r"[^\w]+", " ", text, flags=re.UNICODE).strip()


# Yerel karar mevcut başlık, snippet, fiyat ayrıştırıcısı ve ürün URL denetimini kullanır.
def local_prediction(record):
    """Ağ çağrısı yapmadan ürün hedefi, fiyatı ve sorgu kümesini tahmin eder."""
    # Mağaza metinleri ayrı tutulur; sınıflandırma yalnız ürün kanıtı üzerinde yapılır.
    evidence = f"{record['title']} {record['snippet']}"
    normalized_evidence = normalize(evidence)
    normalized_query = normalize(record["query"])
    # Liste, kategori ve ödeme terimleri ürün sayfası olmayan tuzakları açıkça eler.
    trap_terms = ("kategori", "ürünleri", "liste sayfası", "taksit", "aylık", "indirim kuponu", "aksesuar")
    trap_detected = any(normalize(term) in normalized_evidence for term in trap_terms)
    # Uygulamadaki URL filtresi de ürün olmayan veya liste rotalarını tahminden çıkarır.
    product_url = agents._is_product_result_url(record["title"], record["url"])
    # Sorgudaki ayırt edici sözcüklerin en az yarısı kanıtta yoksa hedef varsayılmaz.
    query_terms = [term for term in normalized_query.split() if len(term) > 1]
    matching_terms = sum(term in normalized_evidence for term in query_terms)
    is_product = bool(product_url and not trap_detected and matching_terms >= max(2, math.ceil(len(query_terms) * 0.5)))
    # Fiyatı uygulamanın mevcut TL/TRY ayrıştırıcısı okur; tuzaklarda fiyat etiketi üretilmez.
    predicted_price = agents._parse_price(evidence) if is_product else None
    # Yalnız hedef tahmininde sorguya ait küme atanır, diğer kayıtlar eşleşmesiz kalır.
    predicted_cluster = QUERY_CLUSTERS[record["query"]] if is_product else None
    # Tahmin nesnesi rapora girecek üç karar alanını tek yerde taşır.
    return {"is_target_product": is_product, "predicted_price": predicted_price, "predicted_cluster": predicted_cluster}


# Gemini isteği bir kayıt için JSON bekler; sağlayıcı yoksa yerel tahmine güvenli dönüş yapılır.
def gemini_prediction(record, fallback):
    """Gemini mevcutsa örneği sınıflandırır, anahtar veya geçerli JSON yoksa fallback'i döndürür."""
    # İstenen alan adları ve etiketli değerler modele açıkça tarif edilir.
    prompt = (
        "Aşağıdaki tek e-ticaret arama kaydını yalnız verilen metne göre sınıflandır. "
        "JSON dışında metin yazma. Alanlar: is_target_product (boolean), "
        "predicted_price (sayı veya null), predicted_cluster (string veya null). "
        "Ürün listesi/kategori sayfası, taksit tutarı, indirim oranı veya aksesuarı "
        "hedef ürün sayma. Hedef ürün fiyatı yalnız açıkça ürünün fiyatıysa yaz. "
        f"Geçerli kümeler: {json.dumps(QUERY_CLUSTERS, ensure_ascii=False)}. "
        f"Kayıt: {json.dumps(record, ensure_ascii=False)}"
    )
    # Ortak LLM istemcisi sağlayıcı hatalarında da tanımlı yerel tahmini döndürür.
    previous_provider = os.environ.get("LLM_PROVIDER")
    os.environ["LLM_PROVIDER"] = "gemini"
    try:
        response = llm_client.generate_grounded_summary(prompt, [record], json.dumps(fallback, ensure_ascii=False))
    finally:
        if previous_provider is None:
            os.environ.pop("LLM_PROVIDER", None)
        else:
            os.environ["LLM_PROVIDER"] = previous_provider
    # Model çıktısı JSON değilse ölçüm betiği çökmek yerine fallback tahmini kullanır.
    try:
        parsed = json.loads(response)
    except (TypeError, ValueError):
        return fallback
    # Beklenen alanların ve türlerin doğrulanması hatalı model çıktısının rapora girmesini önler.
    if not isinstance(parsed, dict) or not isinstance(parsed.get("is_target_product"), bool):
        return fallback
    # Ürün olmayan tahminde fiyat/küme atamasını temizleyerek metrikleri tutarlı tutar.
    is_product = parsed["is_target_product"]
    price = parsed.get("predicted_price")
    cluster = parsed.get("predicted_cluster")
    if not is_product:
        price, cluster = None, None
    # Sayısal olmayan, sonlu olmayan veya sıfır/negatif fiyat model sonucunu geçersiz kılar.
    try:
        price = float(price) if price is not None else None
        if price is not None and (not math.isfinite(price) or price <= 0):
            return fallback
    except (TypeError, ValueError, OverflowError):
        return fallback
    # Küme yalnız tanımlı sorgu kümelerinden biriyse korunur.
    if cluster not in QUERY_CLUSTERS.values():
        cluster = None
    # Doğrulanmış yanıt aynı sözleşmeyle yerel ölçüm fonksiyonlarına aktarılır.
    return {"is_target_product": is_product, "predicted_price": price, "predicted_cluster": cluster}


# Etiketler ve tahminler bir araya getirilerek ürün ve fiyat metrikleri hesaplanır.
def calculate_metrics(rows):
    """Precision, recall, F1, toleranslı fiyat doğruluğu ve eşleşme doğruluğunu hesaplar."""
    # Karışıklık matrisi sayaçları hedef ürün etiketleri üzerinden artırılır.
    tp = sum(row["expected_product"] and row["predicted_product"] for row in rows)
    fp = sum(not row["expected_product"] and row["predicted_product"] for row in rows)
    fn = sum(row["expected_product"] and not row["predicted_product"] for row in rows)
    # Sıfıra bölme halinde metrikler JSON'da null olarak raporlanır.
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * precision * recall / (precision + recall) if precision is not None and recall else 0.0
    # Fiyat karşılaştırması yalnız hedef etiketi olan ve sayısal fiyatı beklenen örneklerde yapılır.
    price_rows = [row for row in rows if row["expected_product"] and row["expected_price"] is not None]
    priced = [row for row in price_rows if row["predicted_price"] is not None]
    # Bir yüzde toleransı içindeki fiyatlar doğru, diğerleri hatalı kabul edilir.
    price_correct = sum(abs(row["predicted_price"] - row["expected_price"]) / row["expected_price"] <= 0.01 for row in priced)
    price_accuracy = price_correct / len(price_rows) if price_rows else None
    # Kayıp tahminler de fiyat doğruluğunda hatalı sayılarak paydaya dahil edilir.
    price_mae = sum(abs(row["predicted_price"] - row["expected_price"]) for row in priced) / len(price_rows) if price_rows else None
    # Eşleşme doğruluğu, ürün ve tuzak örneklerinin etiketli cluster beklentisiyle karşılaştırılır.
    cluster_accuracy = sum(row["expected_cluster"] == row["predicted_cluster"] for row in rows) / len(rows) if rows else None
    # Raporlar okunabilir yüzdeler yerine ham oranları saklayıp sunumda biçimlendirir.
    return {"records": len(rows), "tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall, "f1": f1, "price_expected": len(price_rows), "price_predicted": len(priced), "price_accuracy_1pct": price_accuracy, "price_mae_try": price_mae, "cluster_accuracy": cluster_accuracy}


# CLI girdileri ve rapor hedefi, betiğin proje kökünden bağımsız çalışmasını sağlar.
def parse_args():
    """Çevrimdışı mock veya isteğe bağlı gerçek Gemini kipini seçen argümanları okur."""
    # Gemini modu varsayılan olarak mock seçilerek ağ ve API anahtarı gereksinimi kaldırılır.
    parser = argparse.ArgumentParser(description="Etiketli ürün/fiyat/eşleşme doğrulama değerlendirmesi")
    parser.add_argument("--gemini-mode", choices=("mock", "live"), default="mock", help="Gemini senaryosu için çevrimdışı taklit veya gerçek API çağrısı")
    parser.add_argument("--data", type=Path, default=PROJECT_ROOT / "data" / "validation_set.json", help="Etiketli JSON veri seti yolu")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "reports", help="JSON ve Markdown raporlarının yazılacağı klasör")
    # Doğrulanan argüman nesnesi ana fonksiyona döndürülür.
    return parser.parse_args()


# Sonuçlar terminal tablosuna, JSON dosyasına ve Markdown dosyasına aynı metriklerle yazılır.
def main():
    """Veriyi doğrular, iki senaryoyu çalıştırır ve karşılaştırmalı raporları üretir."""
    # Komut satırı seçenekleri ve kaynak dosya ilk işlemde belirlenir.
    args = parse_args()
    # UTF-8 okuma Türkçe başlıkların ve snippetlerin platformdan bağımsız kalmasını sağlar.
    records = json.loads(args.data.read_text(encoding="utf-8"))
    # Üç sorgu, altmış kayıt ve zorunlu alanlar eksikse hatalı set sessizce ölçülmez.
    required = {"id", "query", "store", "url", "title", "snippet", "is_target_product", "expected_price", "expected_cluster"}
    if len(records) < 60 or len({record["query"] for record in records}) != 3 or any(not required.issubset(record) for record in records):
        raise ValueError("Doğrulama seti en az 60 kayıt, 3 sorgu ve tüm zorunlu alanları içermelidir.")
    # İki çalıştırma aynı sabit yerel tahmini temel alır; canlı kipte Gemini bunun üstüne devreye girer.
    scenarios = {}
    for scenario in ("Gemini kapalı (yerel)", f"Gemini açık ({args.gemini_mode})"):
        rows = []
        for record in records:
            fallback = local_prediction(record)
            # Gemini açık mock senaryosu çevrimdışı yerel taklidi, live senaryosu gerçek ortak istemciyi kullanır.
            prediction = gemini_prediction(record, fallback) if scenario.startswith("Gemini açık") and args.gemini_mode == "live" else fallback
            # Beklenen ve tahmin edilen alanları bir satırda birleştirerek rapor üretimi kolaylaştırılır.
            rows.append({"id": record["id"], "query": record["query"], "store": record["store"], "expected_product": record["is_target_product"], "predicted_product": prediction["is_target_product"], "expected_price": record["expected_price"], "predicted_price": prediction["predicted_price"], "expected_cluster": record["expected_cluster"], "predicted_cluster": prediction["predicted_cluster"]})
        # Her senaryonun ham kayıtları ve özet ölçümleri birlikte saklanır.
        scenarios[scenario] = {"metrics": calculate_metrics(rows), "rows": rows}
    # Çalıştırma yapılandırması, rapor sonuçlarının hangi Gemini kipinden çıktığını belgelendirir.
    report = {"dataset": str(args.data), "gemini_mode": args.gemini_mode, "note": "mock kipi ağ kullanmaz; live kipi GEMINI_API_KEY veya GOOGLE_API_KEY gerektirir.", "scenarios": scenarios}
    # Rapor klasörü eksikse çıktı yazımından önce oluşturulur.
    args.output_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.output_dir / "validation_eval.json"
    markdown_path = args.output_dir / "validation_eval.md"
    # UTF-8 JSON tüm örnek tahminlerini denetlenebilir biçimde saklar.
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    # Markdown tablosu temel metrikleri iki senaryoda yan yana gösterir.
    headers = ("Senaryo", "Precision", "Recall", "F1", "Fiyat ±1%", "Fiyat MAE (TL)", "Eşleşme")
    table = ["| " + " | ".join(headers) + " |", "|---|---:|---:|---:|---:|---:|---:|"]
    for name, result in scenarios.items():
        metric = result["metrics"]
        # Eksik oranlar raporda çizgiyle, mevcut oranlar yüzdeyle gösterilir.
        cells = (name, _percent(metric["precision"]), _percent(metric["recall"]), _percent(metric["f1"]), _percent(metric["price_accuracy_1pct"]), _number(metric["price_mae_try"]), _percent(metric["cluster_accuracy"]))
        table.append("| " + " | ".join(cells) + " |")
    # Markdown başlığı setin boyutunu ve fiyat toleransını açıklar.
    markdown = "# Etiketli Doğrulama Sonuçları\n\n" + f"Kayıt sayısı: {len(records)}; Gemini kipi: {args.gemini_mode}; fiyat doğruluğu toleransı: ±%1.\n\n" + "\n".join(table) + "\n"
    markdown_path.write_text(markdown, encoding="utf-8")
    # Terminal tablosu Markdown ile aynı özet değerleri doğrudan gösterir.
    print(markdown)
    print(f"JSON raporu: {json_path}")
    print(f"Markdown raporu: {markdown_path}")


# Oranları tablo hücresinde Türkçe okunur yüzde biçimine çevirir.
def _percent(value):
    """Oranı yüzdeye çevirir, tanımsız ölçümü çizgi olarak gösterir."""
    # None sıfır başarı değildir; veri bulunmayan durumu ayrı gösterir.
    return "—" if value is None else f"{value * 100:.1f}%"


# Fiyat hatası tek ondalık basamakla sunularak karşılaştırma okunaklı tutulur.
def _number(value):
    """Sayısal ölçümü bir ondalıkla, eksik değeri çizgiyle biçimlendirir."""
    # Tanımsız MAE fiyatı olan örnek bulunmadığını ifade eder.
    return "—" if value is None else f"{value:.1f}"


# Dosya import edildiğinde değerlendirme başlamaz; doğrudan çalıştırma main fonksiyonunu çağırır.
if __name__ == "__main__":
    # Komut satırı başlatımını ortak giriş noktasına yönlendirir.
    main()
