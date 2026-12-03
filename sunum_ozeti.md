E-Ticaret Pazar Araştırma Otomasyonu

1. Problem ve Proje Amacı:
Problem: E-ticaret ürün, fiyat ve yorum verileri farklı platformlarda dağınık ve tutarsız yapıda bulunur; salt LLM tabanlı analizler ise halüsinasyon riski taşır ve denetlenebilir değildir.

Çözüm: İzinli mağaza/pazar yeri/API bağlantıları, araştırmacı tanımlı dosya kaynakları, güven skoru tabanlı tekilleştirme, uzmanlaşmış çoklu ajan yapısı ve İnsan Denetimli (Human-in-the-Loop) onay mekanizmasını birleştiren, fiyat eğilimlerini yeniden üretilebilir kanıtlarla sunan bir karar destek sistemi geliştirmek. Sistem otomatik fiyat belirlemez ve satın alma işlemi yapmaz.

2. Sistem Mimarisi ve Veri Akışı:
Sistem uçtan uca 6 katmandan oluşur:

1. Kanallar Katmanı (ui_app.py & main.py): Streamlit panosu ve komut satırı girişinden ürün sorgusu, mağaza filtresi, kategori/tarih kapsamı ve analiz bağlamı alınır; araştırma sonuçları, sıralamalar ve raporlar sunulur.
2. Agent Katmanı (agents.py): Ürün ve kategori, fiyat ve rakip, yorum ve talep rollerinde üç uzman ajan çalışır. Kaynaklı RAG taslağı uzman ajan değil, workflow'un analiz/rapor çıktısıdır.
3. Workflow Katmanı (workflow.py & main.py): Veri toplama, temizleme/normalizasyon, eşleştirme ve analiz/rapor adımlarını sırayla yürütür. Ajan yönlendirmesi yalnızca koşuda seçilmiş kaynaklar ve izinli üç uzman rolüyle sınırlıdır; aşama olayları ile ajan izleri kaydedilir.
4. İnsan Onayı Katmanı (ui_app.py, main.py & database.py): Düşük güvenli ürün eşleşmeleri ve analiz raporları onaylanabilir, düzenlenebilir veya reddedilebilir. Analist notları ve karar geçmişi saklanır; paylaşım onayı bekleyen kayıt/rapor kalmamasını gerektirir.
5. Araç Katmanı (connectors.py, web_collector.py & tools.py): Canlı web toplama, JSON/CSV içe aktarma ve onaylı çıktıları JSON, CSV veya Markdown olarak dışa aktarma. HTTPS JSON API, JSON/CSV dosya ve web arama bağlayıcıları ortak callback sözleşmesi kullanır; kaynak yapılandırma değişiklikleri tarihçelenir, kimlik bilgileri ortam değişkenlerinden okunur.
6. Veri Katmanı (database.py & data/research.db): SQLite araştırma koşularını, ürün/yorum kanıtlarını, kanonik eşleşmeleri, rapor kararlarını, kaynak geçmişini, workflow olaylarını ve ajan izlerini saklar; eski veriler için eklemeli kolon geçişleri uygulanır.

RAG erişimi (rag_engine.py) ve LLM istemcisi (llm_client.py), Agent ve Workflow katmanlarını destekleyen bileşenlerdir; ayrı bir mimari katmanı veya uzman ajan rolü değildir.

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