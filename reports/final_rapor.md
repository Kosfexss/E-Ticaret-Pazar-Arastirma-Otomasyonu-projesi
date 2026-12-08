# BST207–209 Proje Final Raporu

## E-Ticaret Pazar Araştırma Otomasyonu

**Rapor türü:** Proje final raporu taslağı  
**Tarih:** 8 Aralık 2026  
**Uygulama biçimi:** Python tabanlı, SQLite kullanan, Streamlit arayüzlü araştırma prototipi

> **Raporlama notu:** Bu rapor, depoda bulunan uygulama kaynakları, README, sunum özeti, testler ve `reports/validation_eval.json` ile `reports/validation_eval.md` dosyalarına dayanır. Görsel yer tutucuları gerçek ekran görüntüsü değildir; teslim öncesi uygulamadan alınmış ekran görüntüleriyle değiştirilmelidir. Depoda ayrı bir literatür taraması/kaynakça dosyası bulunmadığı için literatür bölümü proje tasarımını temellendiren yayınlarla tamamlanmıştır.

## Proje Amacı ve Kapsamı

E-ticaret ürünleri, fiyatları, stok bilgileri ve müşteri geri bildirimleri farklı mağazalarda farklı metin ve veri biçimleriyle yayımlanır. Ürün adlarının, model/varyant bilgisinin ve fiyat bağlamının değişken olması; doğrudan karşılaştırmayı ve tekrar üretilebilir pazar analizini güçleştirir. Salt üretken dil modeli çıktısı kullanılması ise kaynağı belirsiz iddialar ve yanlış fiyat/ürün eşleştirmeleri doğurabilir.

Bu projenin amacı, araştırmacının verdiği ürün sorgusu ve kaynak kapsamı için çok kaynaklı gözlemleri toplayan veya dosyadan içe alan; ürün ve fiyat alanlarını normalize eden; benzer kayıtları kanonik ürün kümelerinde birleştiren; uzman görevleriyle bulgu taslağı oluşturan ve kararları insan denetimine sunan bir karar destek prototipi geliştirmektir. Bulgular kaynak URL’si, zaman damgası, ham kayıt, eşleşme kararı ve rapor onay geçmişiyle ilişkilendirilir.

Sistem; ürün/kategori, fiyat/rakip ve yorum/talep analizlerini destekler. Onaylı çıktılar JSON, CSV ve Markdown biçimlerinde hazırlanabilir. Araç otomatik fiyat belirleme, satın alma veya harici platformda otomatik yayımlama yapmaz. LLM, kanıtların yerine geçmez; yapılandırılmış kanıtla sınırlandırılmış planlama ve metin sentezi için isteğe bağlı bir bileşendir. API anahtarı yoksa temel akışlar yerel yedeklerle sürdürülebilir.

## Sistem Mimarisi ve Katmanlar

Uygulama; `ui_app.py` ve `main.py` girişleri, `workflow.py` yürütme akışı, `agents.py` uzman analizleri, `connectors.py` ve `web_collector.py` kaynak bağlayıcıları, `rag_engine.py` kanıt erişimi, `llm_client.py` sağlayıcı istemcisi, `database.py` SQLite saklama katmanı ve `tools.py` dosya/dışa aktarma araçları çevresinde düzenlenmiştir. RAG ve LLM, ayrı uzman ajanlar değil, ajan ve workflow süreçlerini destekleyen ortak bileşenlerdir.

### Toplama

`connectors.py`, JSON API, JSON/CSV dosyaları ve web arama kaynakları için bağlayıcılar sağlar. `web_collector.py` web arama sonucunu ilgili ürün sayfası verisiyle birlikte işler. Araştırma koşusu, seçili mağaza/kaynak ve tarih kapsamı kullanıcı girdileriyle belirlenir; workflow kaynak ve analiz adımlarını bu kapsamda yürütür. Kaynak ayarları ve çalışma olayları izlenebilir biçimde saklanır.

### Temizleme ve Yapısal Veri

Ürün adı, marka, model, varyant, kategori, fiyat, para birimi ve stok alanları normalize edilir. TL/TRY tutarlarında yerel sayı biçimleri ayrıştırılır; taksit, kargo, indirim ve eski/yeni fiyat bağlamındaki tutarlar ürün fiyatından ayırt edilmeye çalışılır. Web sayfası için JSON-LD veya Microdata biçiminde `schema.org Product` ve ilişkili `Offer` kanıtı aranır. Geçerli `Offer.price` önceliklidir; uygun yapısal ürün kanıtı bulunduğunda fiyat eksikse görünür sayfa metni, son aşamada ise arama özeti yedek olabilir. Yapısal ürün kanıtı bulunmayan liste/kategori sonucu canlı ürün kaydı olarak kabul edilmez.

### Tekilleştirme ve Ürün Eşleştirme

`agents.py` ve `workflow.py`, marka/model/varyant gibi alanlara dayalı aday eşleştirme ve tekilleştirme yürütür. Eşleşme güveni düşük olan veya alanları eksik kalan kayıtlar insan incelemesine ayrılır. Tekilleştirme, farklı mağazalardaki aynı ürüne ait teklifleri tek ürün kimliği altında izlemeyi; her mağaza ve tarih için fiyat gözlemlerini de ayrı kanıt olarak korumayı amaçlar. Benzer isim tek başına aynı ürün olduğu anlamına gelmez; varyant farkı kararın parçasıdır.

### Çoklu Ajan

Sistem üç uzman rolünü kullanır: **Ürün ve Kategori Ajanı** kayıt temizleme, ürün sınıflandırma ve eşleşmeleri; **Fiyat ve Rakip Ajanı** aynı ürünün mağaza/tarih bazlı fiyat gözlemlerini; **Yorum ve Talep Ajanı** yorum, puan ve tekrar eden tema kanıtlarını ele alır. Workflow ajanları seçilmiş kaynaklar ve izinli rollerle sınırlar; ajan girdileri, çıktıları ve workflow olayları kaydedilir. Bu, projedeki görev ayrımını ifade eder; literatürdeki ajanlar arası tartışma/oylama protokolünün uygulandığı anlamına gelmez.

### RAG ve Anahtar Kelime Puanlama

`rag_engine.py`, sorgu ve varsa kategori/tarih koşullarına göre SQLite kayıtlarından ürün kanıtlarını ve o ürünlerle ilişkili yorumları getirir; URL ve zaman damgalarını korur. Yinelenen/eksik olarak işaretlenmiş kayıtları dışarıda tutar. Sorgudaki ayırt edici terimler üzerinden SQL `LIKE` koşullarıyla terim örtüşme puanı üretir ve daha çok anlamlı sorgu terimi karşılayan kanıtları üst sıraya taşır. Bu uygulama BM25 değildir; klasik anahtar kelime ağırlıklandırması literatürüyle aynı problem alanına yönelik daha yalın bir eşleştirme yaklaşımıdır.

### İnsan Onayı ve İzlenebilirlik

Streamlit arayüzünde düşük güvenli ürün kayıtları analist onayına sunulur; kayıt onaylanabilir veya reddedilebilir ve analist notu saklanabilir. Analiz raporu bulguları onaylanabilir, reddedilebilir ya da düzenlenmiş metinle onaylanabilir. Paylaşım için ayrıca durum onayı gerekir ve bekleyen kayıt/rapor incelemelerinin tamamlanması aranır. Paylaşım onayı tek başına yayımlama veya dışa aktarma yapmaz. `database.py`, araştırma koşularını, ham kanıtları, kanonik eşleşmeleri, rapor kararlarını, kaynak geçmişini, workflow olaylarını ve ajan izlerini SQLite içinde tutar; `tools.py` yalnız uygun onaylı bulguları dışa aktarır.

## Veri Toplama Yöntemi ve Kullanım Koşulları Değerlendirmesi

### Kaynak türleri ve veri önceliği

Proje, araştırmacının denetimindeki CSV/JSON dosyalarını ve yapılandırılmış API kaynaklarını tekrarlanabilir birincil girdi olarak kullanmaya uygundur. Dosya içe aktarma akışı uygulamada mevcuttur. Canlı web toplama ise mağaza erişim politikası, sayfa yapısı, ağ erişimi ve kullanım koşullarına bağlı deneysel bir kanaldır; örnek raporda kullanılan `.example` kaynakları gerçek ticari sitelerden alınmış veri değildir.

### `robots.txt`, hız sınırı ve alan adı kapsamı

Canlı istek öncesinde `connectors.py`, origin düzeyinde `robots.txt` politikasını kontrol eder. İzin verilmeyen yol için istek yapılmaz. Politika ağ hatası nedeniyle okunamazsa davranış kapalı varsayılandır; ilgili host isteği atlanır. Kurallar kısa süreli önbelleğe alınır; aynı alan adı için eşzamanlı istekler kilitlenir ve istek aralığı uygulanır. Arama bağlayıcıları ayrıca tanımlanmış e-ticaret alan adı beyaz listesini ve ürün olmayan yardım/içerik rotası kontrollerini kullanır. Bu kontroller kaynak yükünü azaltır ve uygulamanın teknik sınırlarını belirler.

`robots.txt`, RFC 9309 kapsamında tarayıcıların uyması beklenen bir erişim tercihleri protokolüdür; teknik erişim yetkisi veya hukuki izin yerine geçmez. Bu nedenle `robots.txt` izni, sitenin kullanım koşullarını, API lisansını, sözleşme hükümlerini, telif/veritabanı haklarını ya da kişisel verilerin korunmasına ilişkin yükümlülükleri ortadan kaldırmaz. RFC 9309 da bu protokolün bir erişim yetkilendirme mekanizması olmadığını açıkça belirtir ([RFC 9309](https://www.rfc-editor.org/rfc/rfc9309)).

### Yapısal ürün/fiyat kanıtı

Canlı web yolunda ürün sonucunun güvenilir kabul edilmesi için `schema.org Product` ve ilişkili `Offer` yapısının doğrulanması aranır. JSON-LD ve Microdata desteklenir. `Offer.price` fiyat kaynağı olarak öncelik taşır; teklif fiyatı yoksa yapılandırılmış ürün sayfasının bağlamı içinde görünen metin yedek olabilir. Arama özeti tek başına doğrulanmış müşteri yorumu veya kesin ürün kaydı değildir. Yapısal verinin hiç eklenmediği mağazalarda bu tercih hatalı kabul oranını düşürme yönünde olsa da kapsama kaybı yaratır; bu nedenle dosya/API girdileri önemlidir.

### Etik ve hukuki değerlendirme

Ticari sitelerden otomatik veri edinimi, yalnızca sayfanın herkese açık olması veya `robots.txt` dosyasının izin vermesiyle otomatik olarak serbest kabul edilemez. Kullanım öncesinde sitenin güncel kullanım şartları, API/iş ortaklığı lisansları ve veri edinim sınırları incelenmeli; mümkün olduğunda izinli API veya araştırmacının sağladığı dosyalar tercih edilmelidir. Gereksiz yüksek istek hacminden kaçınılmalı, kaynak URL’si ve zaman damgası korunmalı, yanlış veya güncelliğini yitirmiş fiyatın raporda yanıltıcı olabileceği belirtilmeli ve kaynak sahibinin kaldırma/itiraz talebi için süreç tanımlanmalıdır.

Yorumlar gerçek kişilere ait bilgi içerebileceğinden kişisel veri ilkeleri ayrıca değerlendirilmelidir. KVKK Kurumu, bir bilginin internet ortamında kamuya açık olmasının tek başına sınırsız amaçla kullanım hakkı vermediğini ve alenileştirme amacının dikkate alınması gerektiğini belirtir ([KVKK alenileştirme duyurusu](https://www.kvkk.gov.tr/Icerik/6843/-ALENILESTIRME-HAKKINDA-KAMUOYU-DUYURUSU)). Bu prototipte yorum verisi toplama/aktarma iş akışları bulunsa da üretim kullanımında kişisel tanımlayıcıları azaltma, saklama süresini sınırlama, erişimi kontrol etme ve gerekirse anonimleştirme adımları ayrıca tasarlanmalıdır. Bu bölüm genel proje değerlendirmesidir; somut kullanım için hukuki danışmanlık yerine geçmez. Elektronik ticaret çerçevesindeki güncel mevzuat Ticaret Bakanlığının [mevzuat sayfasından](https://www.ticaret.gov.tr/ic-ticaret/elektronik-ticaret/mevzuat) ayrıca izlenmelidir.

## Öneriden Sapmalar ve Sınırlılıklar

- **Resmî veri kaynakları ve TÜİK:** Projede TÜİK veya başka bir resmî istatistik sağlayıcısına yönelik özel bağlayıcı bulunmamaktadır. Dolayısıyla ürün fiyatı prototipini resmî makroekonomik göstergelerle birleştiren bir akış bu sürümde sunulmaz.
- **MCP katmanı:** Proje modüllerinde MCP sunucusu/istemcisi ya da MCP üzerinden araç keşfi ve çağrısı yapan bir katman yoktur. Araçlar Python modüllerindeki doğrudan fonksiyonlar ve callback sözleşmeleriyle yürütülür.
- **Kaynak kapsamı:** Canlı web toplama beyaz liste, robots politikası, hız sınırı ve yapılandırılmış ürün kanıtı koşulları nedeniyle kapsama duyarlıdır. Yapısal işaretleme kullanmayan sitelerin verileri dışarıda kalabilir.
- **Yorum kanıtı:** Arama özeti metni, yorum kelimeleri veya puan ifadesi içerse bile açıkça yorum alanı olarak türlenmedikçe gerçek müşteri yorumu kabul edilmez. Bu, sahte yorum üretimi riskini düşürür; fakat yalnız arama özeti sunan kaynaklardan yorum analizi yapılmasını kısıtlar.
- **Sentetik doğrulama seti:** 72 kayıtlık `data/validation_set.json`, üç sorgu ve dört `.example` mağaza adıyla hazırlanmış sentetik bir benchmark’tır. Ürün/fiyat ve tuzak etiketlerini çalıştırılabilir biçimde denetler; gerçek mağazaların HTML çeşitliliğini, fiyat değişkenliğini, kampanya karmaşıklığını, bot engellerini veya gerçek kullanıcı dili dağılımını temsil etmez.
- **Ölçüm kapsamı:** Mevcut etiket seti ve betik ürün kesinliği (precision), recall/F1, ±%1 fiyat doğruluğu, fiyat MAE ve eşleşme kümesi doğruluğunu hesaplar. Gerçek mağaza gözlemleri üzerinde bağımsız analist etiketleri, kaynak bazlı hata analizi, güven aralığı ve üretim performansı ölçümü henüz yoktur.
- **Gemini karşılaştırması:** `validation_eval.json` içindeki Gemini açık senaryo `mock` kipidir. Bu kip ağ/model çağrısı yapmadan yerel tahmini tekrar kullanır; Gemini kapalı senaryoyla aynı 100% skorların çıkması model katkısını göstermez. Gerçek model karşılaştırması için `--gemini-mode live` ve geçerli Gemini anahtarı ile yeniden çalıştırma, oluşan raporun bu taslağa aktarılması gerekir.
- **İç literatür belgesi:** Depoda ayrı bir literatür taraması dosyası olmadığı için aşağıdaki bölüm mevcut kaynak kodla ilişkilendirilmiş dış akademik teknik kaynaklardan oluşur; proje tarafından gerçekleştirilmiş bir literatür deneyinin sonucu olarak yorumlanmamalıdır.

## Literatür Taraması (Amaç – Metot – Sonuç Yapısında)

Bu alt bölümdeki yayınlar projenin LLM ile kanıt kullanımı, arama/eşleştirme, çoklu görev/ajan ve ürün eşleştirme tasarımını tartışmak için seçilmiştir. Yayınlardaki deney sonuçları kendi veri kümelerine aittir; bu projede aynı yöntemlerin uygulandığı veya aynı performansın elde edildiği anlamına gelmez.

### 1. Lewis ve arkadaşları (2020) — Retrieval-Augmented Generation

**Amaç:** Parametrik dil modellerinin bilgi yoğun görevlerde güncel ve denetlenebilir dış bilgiye erişim sınırlamasını azaltmak.  
**Metot:** Üretici model ile dış bellekten getirilen belge parçalarını birleştiren Retrieval-Augmented Generation (RAG) mimarisi tanımlanmış ve çeşitli bilgi yoğun NLP görevlerinde değerlendirilmiştir.  
**Sonuç:** Çalışma, incelenen açık alan soru yanıtlama kıyaslamalarının üçünde güçlü sonuçlar ve dil üretiminde salt parametrik modele göre daha belirgin/çeşitli/faktüel çıktılar bildirmiştir. Projedeki RAG, aynı araştırma ilkesini SQLite kanıtlarının URL ve tarihlerle birlikte bulunup özet taslağına verilmesiyle benimser; makaledeki öğrenilmiş RAG modeli uygulamada kullanılmaz. ([NeurIPS 2020 makalesi](https://papers.neurips.cc/paper/2020/hash/6b493230205f780e1bc26945df7481e5-Abstract.html))

### 2. Robertson ve Zaragoza (2009) — BM25 ve olasılıksal alaka çerçevesi

**Amaç:** Belge erişiminde sorgu terimlerinin alaka düzeyini açıklayan olasılıksal çerçeveyi ve BM25 ailesini temellendirmek.  
**Metot:** Olasılıksal alaka çerçevesi, ikili bağımsızlık modeli, geri bildirim yaklaşımları ve BM25/BM25F sıralama yöntemleri kavramsal ve yöntemsel olarak incelenmiştir.  
**Sonuç:** Çalışma, BM25’in bilgi erişimindeki yaygın ve etkili sıralama yöntemlerinden biri olarak gelişimini bir araya getirir. Projenin `rag_engine.py` kodu BM25 uygulamaz; ayırt edici sorgu terimlerinin başlık/marka/model alanlarındaki örtüşmesini sayan SQL tabanlı anahtar kelime puanlaması kullanır. BM25, iyileştirme ve karşılaştırma için literatür dayanağıdır. ([Foundations and Trends in Information Retrieval, DOI: 10.1561/1500000019](https://doi.org/10.1561/1500000019))

### 3. Yao ve arkadaşları (2023) — ReAct

**Amaç:** Dil modelinin muhakeme adımları ile dış dünyaya yönelik eylemlerini aynı problem çözme akışında birleştirmek.  
**Metot:** ReAct, modelin eylem ve muhakeme izlerini dönüşümlü üretmesine; eylemler aracılığıyla bilgi kaynağı veya ortamla etkileşmesine dayanır.  
**Sonuç:** Yazarlar, farklı dil anlama ve karar görevlerinde bu birleşimin planı izleme, güncelleme ve istisnaları ele alma potansiyelini inceler. Projedeki workflow ve veri bağlayıcıları görevleri modüler yürütür; ancak serbest biçimli ReAct düşünce/eylem döngüsü ya da genel amaçlı ajan ortamı değildir. ([ICLR 2023 / arXiv](https://arxiv.org/abs/2210.03629))

### 4. Du ve arkadaşları (2023) — Çoklu ajan tartışması

**Amaç:** Birden fazla LLM örneğinin görüş alışverişiyle tek örnekli üretime kıyasla muhakeme ve olgusal geçerliliği iyileştirip iyileştiremeyeceğini araştırmak.  
**Metot:** Birden fazla model örneği başlangıç yanıtı üretir; ardından diğer yanıtları eleştirip birkaç tur içinde yanıtlarını günceller. Çalışma farklı muhakeme, olgusallık ve soru yanıtlama görevlerinde tek model, yansıtma ve çoğunluk gibi karşılaştırmalar içerir.  
**Sonuç:** Makale, test ettiği görevlerde tartışma yaklaşımının bazı tek model taban çizgilerini aştığını ve olgusal geçerliliği iyileştirdiğini raporlar; sonuç, her görevde veya her çoklu ajan tasarımında garanti değildir. Bu proje aynı LLM örneklerinin tartışmasını uygulamaz; ajan uzmanlaşması, görev sınırlaması ve insan denetimi ile iş akışı düzeyinde çoklu rol kullanır. ([Du et al., arXiv:2305.14325](https://arxiv.org/abs/2305.14325))

### 5. Manakul, Liusie ve Gales (2023) — SelfCheckGPT

**Amaç:** Harici doğrulama kaynağına erişmeden, kara kutu LLM çıktılarındaki olası halüsinasyonları belirlemeye yönelik bir taban yaklaşımı araştırmak.  
**Metot:** Aynı istem için örneklenen farklı yanıtların tutarlılığı; n-gram, BERTScore, soru-cevap ve NLI gibi çeşitli ölçülerle değerlendirilir.  
**Sonuç:** Yazarlar GPT-3 tarafından üretilmiş açıklamalı makaleler üzerinde yaklaşımın etkili bir halüsinasyon tespit tabanı olduğunu bildirir. Proje bunun yerine her bulguyu kaynak kaydına bağlamaya, kanıt dışı iddiaları sınırlandırmaya ve analist onayı almaya odaklanır; SelfCheckGPT örnekleme/karşılaştırma mekanizması kodda yoktur. ([EMNLP 2023 makalesi](https://aclanthology.org/2023.emnlp-main.557/))

### 6. ProMap ürün eşleştirme çalışmaları (Kříž ve arkadaşları, 2024)

**Amaç:** Farklı e-ticaret kaynaklarındaki kayıtların aynı fiziksel ürüne ait olup olmadığını, yakın fakat yanlış eşleşmeleri de dikkate alarak değerlendirmek.  
**Metot:** ProMap veri kümeleri farklı dil ve mağazalardan eşleşen ürünleri ve yakın/uzak eşleşmeyen örnekleri insan etiketleriyle bir araya getirir; çalışma metin ön işleme, benzerlik yöntemleri ve ürün eşleştirme modellerini karşılaştırır.  
**Sonuç:** Çalışma, ürün eşleştirmede benzer negatif örneklerin ve kaynaklar arası genellenebilirliğin önemli olduğunu ortaya koyan kapsamlı veri kümeleri sunar. Projenin 72 örneklik sentetik setindeki varyant/kategori tuzakları bu gereksinimin küçük bir prototip karşılığıdır; gerçek etiketli ProMap ölçeğinde değildir. ([Extended ProMap datasets, Electronic Commerce Research](https://doi.org/10.1007/s10660-024-09892-9))

## Doğrulama ve Karşılaştırmalı Ölçüm Sonuçları

### Veri seti ve ölçüm tanımları

`data/validation_set.json`, üç ürün sorgusu ve dört sentetik mağaza adı üzerinde 72 kayıt içerir. Hedef ürün ve fiyat örneklerinin yanında kategori/listeler, taksit tutarı, indirim kuponu ve yanlış model/varyant örnekleri yer alır. Kayıtlar `.example` alan adlarına bağlıdır; canlı mağaza sorgusu yapılmadan çevrimdışı test edilebilir.

Değerlendirme betiği `agents._parse_price` fiyat ayrıştırıcısını ve `agents._is_product_result_url` ürün URL kontrolünü kullanır. **Precision**, hedef tahmin edilen kayıtlar içindeki doğru hedef oranıdır. **Recall**, etiketli hedeflerin yakalanma oranıdır. **F1**, precision ile recall’ın harmonik ortalamasıdır. **Fiyat doğruluğu ±%1**, beklenen fiyatı bulunan hedeflerde tahminin bu tolerans içinde olma oranıdır; eksik tahminler de paydaya dahil edilir. **Fiyat MAE**, beklenen fiyatlı kayıtların tamamı üzerinden ortalama mutlak TL hatasıdır. **Eşleşme doğruluğu**, tahmin edilen kümelerin etiketli küme/null değerleriyle eşleşme oranıdır.

### Gemini açık/kapalı sonuçları

`reports/validation_eval.md` içindeki ölçümler aşağıdadır. JSON raporu her kaydın etiket ve tahminlerini ayrıca saklar.

| Senaryo | Precision | Recall | F1 | Fiyat doğruluğu (±%1) | Fiyat MAE (TL) | Eşleşme doğruluğu |
|---|---:|---:|---:|---:|---:|---:|
| Gemini kapalı (yerel) | %100,0 | %100,0 | %100,0 | %100,0 | 0,0 | %100,0 |
| Gemini açık (mock) | %100,0 | %100,0 | %100,0 | %100,0 | 0,0 | %100,0 |

Bu tablo **Gemini’nin katkısını ölçen gerçek bir model deneyi değildir**. `mock` senaryosu model servisine bağlanmaz ve yerel tahmini tekrar kullanır; bu nedenle iki satırın aynı olması beklenir. Gemini’li ölçüm için `python scripts/run_validation_eval.py --gemini-mode live` komutu geçerli `GEMINI_API_KEY` veya `GOOGLE_API_KEY` ile çalıştırılmalı; yeni üretilen JSON/Markdown sonuçları gerçek model sonucu olarak rapora aktarılmalıdır. Live kipinde her kayıt için ayrı model çağrısı yapılır; maliyet ve hız buna göre değerlendirilmelidir.

### Düzeltmelerin doğrulamaya etkisi

- **Kategori/liste sayfası ayrımı:** Ürün olmayan sonuç başlıkları ve bilinen liste URL kalıpları yapısal ürün/fiyat kabulünden önce elenir. Bu, kategori sayfasındaki fiyatların tekil ürün fiyatı olarak yanlış yorumlanmasını azaltmayı hedefler. `test_microdata_product_offer_and_listing_rejection` regresyon testi liste başlığının reddini doğrular.
- **Tarih aralığı kapsamı:** Seçilen tarihlerle örtüşen kayıt varsa aralık uygulanır; aralıkta kayıt yoksa tarihli koşu kayıtları sessizce boş sonuç yapılmak yerine yedek kapsam olarak korunur ve uyarı oluşturulur. `test_past_date_scope_preserves_agent_and_ranking_records` bu davranışın ajan, sıralama ve RAG kanıtına taşınmasını doğrular.
- **Bağlama duyarlı fiyat ayrıştırma:** Eski/yeni fiyat, indirim, taksit ve kargo tutarları ayrıştırma testleriyle birbirinden ayrılır; açıkça ürün fiyatı belirtilmeyen taksit/kargo metninden fiyat üretilmez. `test_price_parser_prefers_product_price_over_contextual_amounts`, `test_localized_prices_and_ratings_parse` ve ilgili yapısal Offer testleri bu kuralları denetler.

Bu düzeltmeler için önce/sonra karşılaştırmalı, gerçek mağaza etiketli ölçüm raporu bulunmamaktadır. Dolayısıyla etkileri testlerin doğruladığı davranış düzeyinde açıklanmıştır; yüzdesel iyileşme iddiası değildir. Mevcut test komutu `python -m unittest discover -v` ile 19 testi başarılı çalıştırmıştır. Test sırasında uygulama kodundan bir `ResourceWarning` görülmüş, test sonucu başarısız olmamıştır.

## Uçtan Uca Uygulama ve Ekran Görüntüleri

Arayüz `python -m streamlit run ui_app.py` ile açılır. Araştırmacı sorgu, kaynak ve kapsamı seçerek koşuyu başlatır; sistem kayıtları toplar/içe alır, temizler, eşleştirir ve ajan analizleriyle rapor taslağı üretir. Aşağıdaki yer tutucular, rapor tesliminden önce ilgili ekrandan alınmış okunaklı görüntülerle değiştirilmelidir. Görsellerde API anahtarı, kişisel veri veya gerçek müşteri tanımlayıcısı bulunmamalıdır.

### 1. Araştırma koşusu ve insan inceleme kuyruğu

**[Ekran görüntüsü yer tutucusu: Araştırma koşusu formu ve analiz özeti]**  
Bu görüntüde ürün sorgusu, kaynak seçimi ve varsa tarih aralığı; koşu tamamlandıktan sonra özet metrikler ve inceleme bekleyen ürün/rapor sayısı görünmelidir. Amaç, kullanıcı girdisinden kanıta dayalı taslaklara giden ana akışı göstermektir.

### 2. Ürün kaydını onaylama veya reddetme

**[Ekran görüntüsü yer tutucusu: Ürün eşleşme incelemesi]**  
Kayıt başlığı, mağaza, URL, fiyat, eşleşme güveni ve analist notu alanı gösterilmelidir. Analistin kaydı onayladığı veya reddettiği kontrol ve kararın kaydedildiği görünmelidir. Düşük güvenli bir örneğin insan incelemesine yönlendirilmesi özellikle açıklayıcıdır.

### 3. Analiz raporunu düzenleme ve onaylama

**[Ekran görüntüsü yer tutucusu: Rapor bulgusu düzenleme/onay arayüzü]**  
Kaynağa bağlı taslak bulgu, düzenlenebilir metin alanı, analist notu ve onayla/reddet eylemi birlikte görünmelidir. Düzenlenmiş onayın saklanan rapor sürümüne yansıdığı gösterilmelidir.

### 4. Paylaşım onayı

**[Ekran görüntüsü yer tutucusu: Paylaşım durumu ve onay uyarısı]**  
Paylaşım öncesi bekleyen incelemelerin tamamlanması gereği ve `approved_for_sharing` durumunun açıkça gösterildiği bir ekran kullanılmalıdır. Bu onayın yayına alma veya indirme olmadığı arayüzde de belirtilir.

### 5. Onaylı raporu dışa aktarma

**[Ekran görüntüsü yer tutucusu: JSON/CSV/Markdown dışa aktarma seçenekleri ve indirme]**  
Onaylı ürün kayıtları ve bulguların dışa aktarma alanı, biçim seçimi ve indirme kontrolü gösterilmelidir. Mümkünse indirilen örnek dosyanın başlığı/kolonları ayrı bir görüntüde kanıtlanmalıdır.

## Sonuç ve Gelecek Çalışmalar

Proje; veri toplama ve dosyadan içe aktarma, ürün/fiyat normalizasyonu, tekilleştirme, uzman rol tabanlı analiz, kanıt erişimi, insan onayı ve kontrollü dışa aktarmayı SQLite tabanlı izlenebilir bir prototipte birleştirmiştir. Testler, URL ve fiyat filtreleri, yapılandırılmış Product/Offer okuma, tarih aralığı yedek kapsamı, yorum özeti/yorum ayrımı ve rapor onay akışı gibi kritik davranışları regresyon düzeyinde denetlemektedir.

72 kayıtlık mock değerlendirme betiği çalışır durumdadır; fakat sentetik etiketler ve aynı yerel tahmini kullanan mock Gemini kolu nedeniyle 100% metrikler saha performansı veya Gemini katkısı olarak yorumlanmamalıdır. Projenin sonraki aşamasında gerçek mağaza koşullarından izinli ve anonimleştirilmiş gözlemlerle, iki bağımsız değerlendirici tarafından etiketlenmiş daha geniş bir set oluşturulmalı; Gemini live ve yerel senaryolar aynı sabit veri setinde tekrar çalıştırılmalı; model, kaynak, ürün kategorisi ve hata tipi bazında precision/recall/fiyat hatası raporlanmalıdır.

Öncelikli gelecek çalışmaları şunlardır:

1. Resmî/izinli API ve TÜİK gibi kaynaklar için sürümlenmiş bağlayıcılar eklemek; kaynak şeması, lisans ve güncellik bilgisini saklamak.
2. İzinli gerçek mağaza örnekleriyle çok daha büyük, gerçek pozitifler ve zor negatifler içeren altın standart eşleştirme/fiyat veri seti kurmak.
3. Ürün eşleştirmede marka-model-varyant alanlarını ve eşleşme güven eşiğini bağımsız veri üzerinde kalibre etmek; anahtar kelime sıralamasını BM25 veya öğrenilmiş sıralayıcılarla kontrollü karşılaştırmak.
4. Gemini açık/kapalı deneyini gerçek sağlayıcı çağrılarıyla, aynı istem/kanıt ve tekrarlanabilir model sürümü ayarları altında yürütmek; maliyet, gecikme, hata oranı ve kaliteyi birlikte raporlamak.
5. Kişisel veri azaltma, saklama süresi, rol tabanlı erişim, denetim kaydı ve kaynak kaldırma talebi süreçlerini üretim gereksinimlerine göre netleştirmek.
6. MCP gibi standart araç entegrasyonu eklenecekse mevcut izinli kaynak, onay ve kanıt kurallarıyla uyumlu bir tasarım ve test planı hazırlamak.

## Kaynakça

1. Lewis, P. ve ark. (2020). “Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks.” *NeurIPS 2020*. [Makale](https://papers.neurips.cc/paper/2020/hash/6b493230205f780e1bc26945df7481e5-Abstract.html)
2. Robertson, S. E. ve Zaragoza, H. (2009). “The Probabilistic Relevance Framework: BM25 and Beyond.” *Foundations and Trends in Information Retrieval*, 3(4), 333–389. [DOI](https://doi.org/10.1561/1500000019)
3. Yao, S. ve ark. (2023). “ReAct: Synergizing Reasoning and Acting in Language Models.” *ICLR 2023*. [arXiv](https://arxiv.org/abs/2210.03629)
4. Du, Y. ve ark. (2023). “Improving Factuality and Reasoning in Language Models through Multiagent Debate.” [arXiv:2305.14325](https://arxiv.org/abs/2305.14325)
5. Manakul, P., Liusie, A. ve Gales, M. J. F. (2023). “SelfCheckGPT: Zero-Resource Black-Box Hallucination Detection for Generative Large Language Models.” *EMNLP 2023*. [ACL Anthology](https://aclanthology.org/2023.emnlp-main.557/)
6. Kříž, V. ve ark. (2024). “Extended ProMap datasets for product mapping.” *Electronic Commerce Research*. [DOI](https://doi.org/10.1007/s10660-024-09892-9)
7. Koster, M. ve ark. (2022). “RFC 9309: Robots Exclusion Protocol.” [RFC Editor](https://www.rfc-editor.org/rfc/rfc9309)
8. Kişisel Verileri Koruma Kurumu. “Alenileştirme Hakkında Kamuoyu Duyurusu.” [KVKK](https://www.kvkk.gov.tr/Icerik/6843/-ALENILESTIRME-HAKKINDA-KAMUOYU-DUYURUSU)
9. T.C. Ticaret Bakanlığı. “Elektronik Ticaret Mevzuatı.” [Bakanlık mevzuat sayfası](https://www.ticaret.gov.tr/ic-ticaret/elektronik-ticaret/mevzuat)
