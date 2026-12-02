E-Ticaret Pazar Araştırma Otomasyonu

1. Problem ve Proje Amacı:
Problem: E-ticaret ürün, fiyat ve yorum verileri farklı platformlarda dağınık ve tutarsız yapıda bulunur; salt LLM tabanlı analizler ise halüsinasyon riski taşır ve denetlenebilir değildir.

Çözüm: İzinli mağaza/pazar yeri/API bağlantıları, araştırmacı tanımlı dosya kaynakları, güven skoru tabanlı tekilleştirme, uzmanlaşmış çoklu ajan yapısı ve İnsan Denetimli (Human-in-the-Loop) onay mekanizmasını birleştiren, fiyat eğilimlerini yeniden üretilebilir kanıtlarla sunan bir karar destek sistemi geliştirmek. Sistem otomatik fiyat belirlemez ve satın alma işlemi yapmaz.

2. Sistem Mimarisi ve Veri Akışı:
Sistem uçtan uca 6 katmandan oluşur:

1. Veri Katmanı (database.py & data/research.db): Ortak ürün, kaynak, fiyat/stok, yorum, eşleşme, onay ve analist notu alanları; eski SQLite verileri için geriye dönük kolon migration'ları.
2. Araç Katmanı (tools.py, web_collector.py & connectors.py): Canlı web toplama, JSON/CSV içe aktarma ve onaylanmış bulguları JSON, CSV veya Markdown olarak dışa aktarma. Yerleşik HTTPS JSON API, JSON/CSV dosya ve web arama bağlayıcıları bulunur. Yeni kaynak tipleri `register_source_connector(key, callback)` ile, kaynak ayarları `register_source(conn, name, key, config)` ile eklenir. Callback imzası `(conn, run_id, config) -> record_id listesi` biçimindedir; API adapter'ları yalnızca izinli servisleri kullanmalı ve kimlik bilgilerini veritabanı yapılandırması yerine ortam değişkenlerinden okumalıdır.
3. Agent Katmanı (agents.py): Ürün/kategori eşleştirme ve insan incelemesi, kaynak ve zaman bazlı fiyat/stok karşılaştırması, yorum puanı/özellik/tekrar eden tema analizi yapan üç uzman ajan.
4. Workflow Katmanı (workflow.py & main.py): LLM, araştırmacının seçtiği kaynaklar arasından görev yönlendirme önerisi sunar; doğrulama, tekilleştirme, zaman damgalama ve rapor üretimi sabit adımlarda kalır. Veri toplama, temizleme/normalizasyon, eşleştirme ve analiz/rapor adımlarını sırayla çalıştırır; ajan girdi/çıktıları, kaynakları ve işlem geçmişini SQLite'a kaydeder.
5. RAG ve LLM Katmanı (rag_engine.py & llm_client.py): Sorguyla ilgili geçmiş ve güncel ürün/yorum kanıtlarını getirir; Gemini/OpenAI ayarları ve güvenli yerel fallback ile kaynak URL'lerini ve tarihleri rapor taslağına bağlar.
6. İnsan Onayı ve Gösterge Paneli (ui_app.py): Kaynak, kategori ve tarih aralığı seçimi; düşük güvenli eşleşmelerin ve taslakların onaylanması, düzenlenmesi veya reddi; not/audit izi ve rapor indirme.

Ürün & Kategori Ajanı: Ad, marka, model, varyant ve kategori alanlarına göre ürün eşleştirir; eksik veya düşük güvenli kayıtları incelemeye ayırır.

Fiyat & Rekabet Ajanı: Eşleşen ürünler için kaynak ve tarih bazında fiyat/stok değişimini karşılaştırır; veri yoksa sonuç uydurmaz.

Yorum & Talep Ajanı: Kaydedilmiş özellik etiketlerini, puan dağılımını ve tekrar eden yorum terimlerini kanıtlarla özetler; LLM anahtarı yoksa güvenli fallback kullanır.

3. Teknoloji Yığını ve Güvenilirlik Yaklaşımı:
Veri ve Backend: Python, SQLite, düzenli ifadelerle fiyat/metin normalizasyonu ve hibrit ürün eşleştirme algoritması.

Yapay Zeka ve Arama: Çok sağlayıcılı LLM istemcisi (Gemini / OpenAI uyumlu .env yapısı), kanıt referans zinciri ve canlı web arama entegrasyonu.

Denetlenebilirlik: Üretilen her analiz çıktısı doğrudan ham kaynak kayıtlarına ve URL referanslarına bağlıdır; sistem uydurma veri üretmek yerine eksik veriyi açıkça raporlar.

4. Değerlendirme Metrikleri ve Çıktılar:
Her araştırma koşusu temel kalite, eşleşme, fiyat, kanıt ve onay göstergeleri üzerinden ölçülür:

Veri Alanı Tamlığı: Ürün adı, marka, model, kategori, fiyat ve bilinen stok durumu alanlarının doluluk oranı.

Ürün Eşleştirme Onayı: Yinelenmeyen kayıtlardaki otomatik/analist onay oranı ve analistçe onaylananların onay+ret kararları içindeki oranı.

Fiyat Değişimi Yakalama: Aynı ürün ve kaynakta birden çok tarihte gözlemi olan grupların kapsama oranı.

Kanıt Kapsama ve Onay Süreci: Kaynak/yorum referanslarının, yetersiz kanıt uyarılarının ve bekleyen/onaylanan/reddedilen raporların takibi.

5. Sonuç ve Gelecek Adımlar:
Mevcut Kazanım: Çok kaynaklı veri toplama, kanıta dayalı yapay zeka analizi ve insan denetimini tek bir hafif ve taşınabilir mimaride birleştiren çalışan uçtan uca prototip.

6. Diğer Yaklaşımlardan İnovatif Farkı:
Sistem yalnızca LLM çıktısına dayanmaz: fiyat karşılaştırması, kalite kontrolü, zaman damgası, tekilleştirme ve rapor onayı deterministik ve yeniden çalıştırılabilir adımlardır. LLM yalnızca sınırlandırılmış kaynak/görev yönlendirmesi ve kanıta dayalı metin sentezi için kullanılır. Her uzman ajan girdisi, çıktısı ve kaynak referansı izlenebilir; yetersiz yorum kanıtı açıkça insan incelemesine taşınır. Rapor paylaşımı analist onayıyla ayrıca işaretlenir. Sistem satın alma veya otomatik fiyat belirleme yapmayan, denetlenebilir bir araştırma prototipidir.