"""Katman 1 — Kanallar: Streamlit araştırma panosu.

Katman 4 — İnsan Onayı arayüzünü de sunar. Ürün eşleşmesi ve rapor kararlarını
mevcut uygulama API'lerine iletir; iş kurallarını burada yeniden uygulamaz.
"""

from datetime import datetime
import csv
import html
import io
import json
import re

import streamlit as st

from main import (
    build_approved_report,
    create_research_run,
    evaluate_run,
    get_conn,
    rank_research_records,
    review_analysis_report,
    review_product_record,
    retrieve_evidence_reviews,
    run_price_competitor_agent,
    run_product_category_agent,
    run_review_demand_rag_agent,
    run_workflow_step,
    run_research_workflow,
    set_report_share_status,
)
from tools import export_approved_report


# Sabit İngilizce kodlar tutulur; görünür karşılık her çizimde t() ile etkin dilden çözülür.
REPORT_TYPE_LABELS = {
    "product_category": "product_category",
    "price_competitor": "price_competitor",
    "review_demand": "review_demand",
    "research_rag": "research_rag",
}
# Onay durumları da metin yerine dil tablolarında bulunan kodlarla temsil edilir.
ANALYST_STATUS_LABELS = {
    "pending": "pending",
    "approved": "approved",
    "edited": "edited",
    "rejected": "rejected",
}

# Bu sözlük, sabit Türkçe arayüz ifadelerini İngilizce karşılıklarına eşler;
# kullanıcı verileri ve kaynaklardan gelen içerik değiştirilmeden aynen gösterilir.
_EN_TRANSLATIONS = {
    # Sayfa ve arama formu ifadeleri yerelleştirilir; arama sorgusu ile mağaza adları kullanıcı verisi olarak kalır.
    "Dil / Language": "Language",
    "Dil": "Language",
    "Türkçe": "Turkish",
    "English": "English",
    "E-Ticaret Pazar Araştırma Otomasyonu": "E-Commerce Market Research Automation",
    "Ürün, fiyat ve müşteri içgörülerini tek merkezden yönetin": "Manage product, pricing, and customer insights in one place",
    "Yeni araştırma": "New research",
    "Araştırma Sorgusu": "Research query",
    "Ürün adını yazın": "Enter a product name",
    "Web mağazaları (isteğe bağlı; virgül veya satırla ayırın)": "Web stores (optional; separate with commas or new lines)",
    "Boş bırakılırsa genel web araması yapılır. Site adları isteğe bağlı filtrelerdir; birden fazla site için sayı sınırı yoktur.": "Leave blank to search the web broadly. Site names are optional filters; there is no limit on the number of sites.",
    "Kategori kapsamı (isteğe bağlı)": "Category scope (optional)",
    "Başlangıç tarihi": "Start date",
    "Bitiş tarihi": "End date",
    "Analiz ölçütleri (isteğe bağlı)": "Analysis criteria (optional)",
    "Örn. yalnızca aynı varyantı karşılaştır; fiyatları para birimine göre ayır.": "E.g. compare only the same variant; separate prices by currency.",
    "Fiyat/kampanya yorumlama bağlamı (analist notu)": "Price/campaign interpretation context (analyst note)",
    "Bu alan kaynakta doğrulanmış kampanya bilgisi değildir.": "This field is an analyst note, not campaign information verified by a source.",
    "Kategori, analiz ölçütleri ve analist notu arama varyasyonlarında kullanılır; tarih aralığı kayıtların gözlem tarihlerini filtreler.": "Category, analysis criteria, and analyst notes are used in search variations; the date range filters record observation dates.",
    "Web'den Ara ve Analiz Et": "Search the web and analyze",
    "Lütfen araştırmak istediğiniz ürün adını girin.": "Enter the product you want to research.",
    "Başlangıç tarihi bitiş tarihinden sonra olamaz.": "The start date cannot be later than the end date.",
    "Canlı Web Araması": "Live web search",
    "Web'de ürün ve fiyat bilgileri aranıyor...": "Searching the web for product and pricing information...",
    "Bu koşuda canlı kaynaklardan ürün kaydı alınamadı ve aynı sorgu/kaynak kapsamındakullanılabilir önceki veritabanı yedeği bulunamadı. Arama hataları ve genişletilmiş sorgu denemeleri loglandı; örnek fiyat veya puan üretilmedi.": "No product records were collected from live sources, and no previous database records were available for the same query and source scope. Search errors and expanded query attempts were logged; no sample prices or ratings were generated.",
    "Canlı araştırma tamamlandı.": "Live research completed.",
    "Canlı arama kayıt döndürmedi; aynı ürün sorgusunun önceki koşudaki kaynaklı verileri yedek olarak kullanıldı ve insan incelemesine bırakıldı.": "The live search returned no records. Sourced data from a previous run of the same product query was used as a fallback and left for human review.",
    "Araştırma iş akışı tamamlanamadı: ": "The research workflow could not be completed: ",
    "Ayrıntı yok.": "No further details.",
    "Henüz bir araştırma bulunmuyor. Başlamak için bir ürün sorgusu girin.": "No research runs yet. Enter a product query to get started.",
    "İncelenecek Araştırma Koşusu": "Research run to inspect",
    "Kaynak belirtilmemiş": "No source specified",
    "Tamamlandı": "Completed",
    "Çalışıyor": "Running",
    "Başarısız": "Failed",
    "Koşu durumu": "Run status",
    "Kaynaklar": "Sources",
    "Başlangıç yok": "No start date",
    "Bitiş yok": "No end date",
    "Dönem": "Period",
    "Kategori": "Category",
    "Tümü": "All",
    # Sıralama, filtre ve geçmiş karşılaştırması etiketleri tablo başlıklarıyla paylaşılır.
    "Rapor görünürlüğü": "Report visibility",
    "Paylaşım onaylı": "Approved for sharing",
    "Özel": "Private",
    "Özel · onay bekliyor": "Private · approval pending",
    "Paylaşım için onaylandı": "Approved for sharing",
    "Veri alanı tamlığı": "Data field completeness",
    "Başlık, marka, model, kategori, fiyat ve stok alanlarının doluluk oranı.": "Share of records with a title, brand, model, category, price, and stock fields.",
    "Ürün eşleşme onayı": "Product match approval",
    "Otomatik veya analist onaylı, yinelenmeyen kayıtların uygun kayıtlar içindeki oranı.": "Share of eligible, non-duplicate records approved automatically or by an analyst.",
    "Analist doğruluğu": "Analyst accuracy",
    "Analistçe onaylanan kayıt / (onaylanan + reddedilen). Henüz karar yoksa 0 gösterilir.": "Analyst-approved records / (approved + rejected). Displays 0 when no decisions have been made.",
    "Fiyat değişimi yakalama": "Price change capture",
    "Aynı ürün ve kaynakta birden çok tarihte fiyatı olan grupların gözlenen gruplara oranı.": "Share of observed product-source groups with prices recorded on multiple dates.",
    "Toplam kayıt": "Total records",
    "Fiyat değişimi görülen ürün grupları: ": "Product groups with observed price changes: ",
    "Kanıtlı rapor oranı: ": "Evidence-backed report rate: ",
    "İnceleme tamamlanma oranı: ": "Review completion rate: ",
    "Yetersiz kanıtlı yorum raporu: ": "Review reports with insufficient evidence: ",
    "Genel Bakış & Sıralamalar": "Overview & rankings",
    "İnsan Onayı": "Human review",
    "Kaynak Kanıtları": "Source evidence",
    "Geçmiş Koşular": "Past runs",
    "Raporlar": "Reports",
    "Sonuç filtreleri": "Result filters",
    "Filtreler mevcut sıralama görünümünü değiştirir; arama ve kaynak toplama kapsamını değiştirmez. Üst fiyat sınırında 0, sınır yok demektir.": "Filters change only the displayed rankings, not the search or collection scope. An upper price limit of 0 means no limit.",
    "En düşük fiyat": "Minimum price",
    "En yüksek fiyat": "Maximum price",
    "Minimum puan": "Minimum rating",
    "Kaynak / satıcı": "Source / seller",
    "En yüksek fiyat, en düşük fiyattan az olamaz.": "The maximum price cannot be lower than the minimum price.",
    "Otomatik eşleşme onayı": "Automatic match approval",
    "Analist onayı": "Analyst approval",
    "İnceleme bekliyor": "Pending review",
    "Reddedildi": "Rejected",
    "Ortak İlk 10 sıralaması": "Combined top 10 rankings",
    "Seçili aralıkta gözlem bulunmadığından aynı koşunun kayıtları yedek gösteriliyor. Tarih sütunu gerçek fetched_at zamanıdır; inceleme bekleyen satırlar geçici gözlemdir.": "No observations were found in the selected range, so records from this run are shown as a fallback. The date column shows the actual fetched_at time; pending-review rows are provisional observations.",
    "Tarih, kaydın fetched_at gözlem zamanıdır; seçili koşunun tarih aralığı uygulanır. İnceleme bekleyen satırlar geçici gözlem olarak gösterilir.": "The date is the record's fetched_at observation time and the selected run's date range is applied. Pending-review rows are shown as provisional observations.",
    "Ortalama fiyat değişimi": "Average price change",
    "En düşük fiyat farkı": "Lowest price difference",
    "Kaynak değişimi": "Source changes",
    "Yeni: ": "Added: ",
    "Artık görünmeyen: ": "No longer visible: ",
    "Belirgin değişiklik yok": "No notable changes",
    "Bu sorgu için önceki tamamlanmış koşu bulunamadı.": "No previous completed run was found for this query.",
    "Yok": "N/A",
    "En yüksek değer skoru": "Highest value score",
    "Fiyat · en ucuzdan en pahalıya": "Price · lowest to highest",
    "Kalite / puan · en yüksekten en düşüğe": "Quality / rating · highest to lowest",
    "Sıra": "Rank",
    "Ürün adı": "Product",
    "Ürün adı yok": "Unnamed product",
    "Fiyat": "Price",
    "Para birimi": "Currency",
    "Değer skoru": "Value score",
    "Kaynak Site": "Source site",
    "Tarih": "Date",
    "Kaynak bağlantısı": "Source link",
    "Aç": "Open",
    "Puan / kalite": "Rating / quality",
    "Fiyat sıralaması için veri yok": "No data for price ranking",
    "Mevcut koşu kayıtlarında sıralanabilir geçerli fiyat yok.": "This run has no valid prices that can be ranked.",
    "Seçili tarih aralığında sıralanabilir geçerli fiyat gözlemi bulunamadı.": "No valid, rankable price observations were found in the selected date range.",
    "Puan sıralaması için veri yok": "No data for rating ranking",
    "Kayıtlarda doğrulanabilir ürün puanı/kalite değeri bulunmuyor; puan uydurulmaz.": "No verifiable product rating or quality value is available; ratings are never invented.",
    "Değer skoruna göre öne çıkan ürünler": "Products ranked by value score",
    "Fiyat avantajı": "Price advantage",
    "Puan": "Rating",
    "Veri güveni": "Data confidence",
    "Alternatif kaynaklar": "Alternative sources",
    "Değer skoru hesaplanamadı": "Value score could not be calculated",
    "Filtrelere uyan fiyat veya puan verisi bulunmuyor.": "No price or rating data matches the selected filters.",
    "Fiyatı ve puanı eksik kayıtlar": "Records missing price and rating",
    "Veri türü": "Record type",
    "Önceki koşu yedeği": "Previous-run fallback",
    "Mevcut koşu kaydı": "Current-run record",
    "İnceleme durumu": "Review status",
    "Durum / neden": "Status / reason",
    "Hem fiyatı hem puanı eksik kayıt bulunmuyor.": "No records are missing both price and rating.",
    "Ürün eşleşme incelemesi": "Product match review",
    "Bu araştırmada inceleme bekleyen ürün kaydı bulunmuyor.": "No product records are pending review in this research run.",
    " kayıt inceleme bekliyor. En düşük eşleşme güvenli kayıtlar listenin başında gösterilir.": " records are pending review. Records with the lowest match confidence are shown first.",
    "Eşleşme güveni": "Match confidence",
    "Eşleşme güveni hesaplanamamış": "Match confidence could not be calculated",
    "Eşleşme güveni düşük (%{percent})": "Low match confidence ({percent}%)",
    "ürün adı eksik": "product title missing",
    "marka bilgisi eksik": "brand missing",
    "model bilgisi eksik": "model missing",
    "kategori bilgisi eksik": "category missing",
    "fiyat bilgisi eksik": "price missing",
    "fiyat biçimi geçersiz": "invalid price format",
    "benzer kayıt bulunuyor": "a similar record exists",
    "Kayıt otomatik onay eşiğini geçmedi; başlık ve kaynak doğrulanmalı": "The record did not meet the automatic approval threshold; verify the title and source",
    "İnceleme nedeni: ": "Reason for review: ",
    "Fiyat bilgisi yok": "No price information",
    "Ürün adı eksik": "Product title missing",
    "Kaynak site bilgisi eksik": "Source site information missing",
    "Kaynak bağlantısı eksik": "Source link missing",
    "Gözlem tarihi eksik": "Observation date missing",
    "Gözlem tarihi geçersiz": "Invalid observation date",
    "Seçili tarih aralığının öncesinde": "Before the selected date range",
    "Seçili tarih aralığının sonrasında": "After the selected date range",
    "Yinelenen kayıt": "Duplicate record",
    "Analist tarafından reddedildi": "Rejected by analyst",
    "Fiyat tablosuna alınmadı: geçerli fiyat verisi yok": "Excluded from price ranking: no valid price",
    "Kalite tablosuna alınmadı: geçerli puan/kalite verisi yok": "Excluded from rating ranking: no valid rating or quality value",
    "Kaynak:": "Source:",
    "Eklenme:": "Added:",
    "Marka:": "Brand:",
    "Model:": "Model:",
    "Varyant:": "Variant:",
    "Kategori:": "Category:",
    "bilinmiyor": "unknown",
    "belirtilmemiş": "not specified",
    "yok": "none",
    "Yorum sayısı:": "Review count:",
    "Ürün bağlantısını aç": "Open product link",
    "Onayla: ürün ve kaynak bilgileri doğruysa eşleşmeyi kabul eder. Reddet: bu kaydın yanlış ürünle eşleştiğini belirtir.": "Approve accepts the match if the product and source are correct. Reject marks the record as a match to the wrong product.",
    "Analist Notu": "Analyst note",
    "Kaydı Onayla": "Approve record",
    "Kaydı Reddet": "Reject record",
    "Rapor taslakları ve karşılaştırma özetleri": "Report drafts and comparison summaries",
    "İncelenecek rapor yok": "No reports to review",
    "Bu araştırma koşusu için henüz uzman ajan raporu oluşturulmamış.": "No specialist-agent reports have been created for this research run yet.",
    "Araştırma analizi": "Research analysis",
    "İnceleme durumu güncelleniyor": "Review status is being updated",
    "Rapor taslağı": "Report draft",
    "Kanıt yetersiz": "Insufficient evidence",
    "Kanıt yetersiz: ": "Insufficient evidence: ",
    "Analist doğrulaması gereklidir.": "Analyst verification is required.",
    "Bu analiz {count} kanıt kaydına dayanıyor.": "This analysis is based on {count} evidence records.",
    "Listelenen ürün kayıtlarında fiyat bilgisi bulunmuyor.": "The listed product records do not include price information.",
    "Bu analiz için kaynak kaydı bulunmuyor.": "No source records are available for this analysis.",
    "Onay gerekçesi: kanıt sayısı/yeterliliği sınırlı; bulguları onaylamadan önce kaynakları ayrıca doğrulayın.": "Approval rationale: evidence is limited; verify the sources before approving the findings.",
    "Onay gerekçesi: rapora {count} kaynak kaydı bağlı; bulguların bu kaynaklarla tutarlılığını kontrol edin.": "Approval rationale: {count} source records are attached; check that the findings match these sources.",
    "Onay gerekçesi: rapora kaynak kaydı bağlı değil; metni doğrulamadan onaylamayın.": "Approval rationale: no source records are attached; verify the text before approving.",
    "Kanıt kaynağı · {date}": "Evidence source · {date}",
    "tarih yok": "date unavailable",
    "Yorum kanıtı: ": "Review evidence: ",
    "Onayla özgün taslağı kabul eder; düzenlenmiş onay metin alanını kaydeder; reddet bulguyu onaylı raporlardan çıkarır.": "Approve accepts the original draft; approve edited saves the edited text; reject excludes the finding from approved reports.",
    "Onayla": "Approve",
    "Düzenlenmiş Olarak Onayla": "Approve edited version",
    "Reddet": "Reject",
    "Öne çıkan yorumlar:": "Featured reviews:",
    "Öne çıkan kanıt alıntıları": "Featured evidence excerpts",
    "Öne çıkan yorumlar": "Featured reviews",
    "Birleşik inceleme": "Combined review",
    "Yorum raporu taslağı": "Review report draft",
    "Yorum özeti için kanıt yetersiz; yayımlanmadan önce analist değerlendirmesi gerekir. ": "Evidence for the review summary is insufficient; analyst review is required before publication. ",
    "Onay gerekçesi: yorum kanıtı sınırlı; alıntıları ve özetin kanıtla uyumunu özellikle doğrulayın.": "Approval rationale: review evidence is limited; verify the quotations and that the summary matches the evidence.",
    "Onay gerekçesi: iliştirilmiş yorum kaynağı yok; özeti doğrulamadan onaylamayın.": "Approval rationale: no review sources are attached; verify the summary before approving.",
    "Onay gerekçesi: {count} yorum kaydı iliştirilmiş; alıntıların özeti desteklediğini kontrol edin.": "Approval rationale: {count} review records are attached; check that the quotations support the summary.",
    "Yorum kaynağı · {date}": "Review source · {date}",
    "Onayla özgün özeti kabul eder; düzenlenmiş onay metni kaydeder; reddet bu rapor sürümlerini onaylı çıktılardan çıkarır.": "Approve accepts the original summary; approve edited saves the edited text; reject excludes these report versions from approved outputs.",
    "Araştırma görünümünü indir": "Download research view",
    "Özet, kapsam/ölçütler, uygulanan filtreler, sonuç tabloları ve rapor özetleri seçtiğiniz biçimde indirilir.": "The summary, scope and criteria, applied filters, result tables, and report summaries are downloaded in the selected format.",
    "JSON": "JSON",
    "CSV": "CSV",
    "Markdown": "Markdown",
    " indir": " download",
    "Rapor paylaşım onayı": "Report sharing approval",
    "Paylaşım onayı için bekleyen rapor ve ürün incelemeleri tamamlanmalıdır. Onay, dışa aktarma işlemini otomatik yayımlamaz.": "Pending report and product reviews must be completed before sharing approval. Approval does not automatically publish an export.",
    "Paylaşım / yayın notu": "Sharing / publication note",
    "Raporu Paylaşım İçin Onayla": "Approve report for sharing",
    "Rapor paylaşım için onaylandı. Dışa aktarma ayrıca yapılabilir.": "The report is approved for sharing. It can be exported separately.",
    "Paylaşım Onayını Kaldır": "Revoke sharing approval",
    "Kaynaklı rapor ve kanıtlar": "Sourced reports and evidence",
    "İzlenecek ajan çıktısı yok": "No agent output to monitor",
    "Raporlar ve RAG kaynakları iş akışı tamamlandığında burada listelenir.": "Reports and RAG sources will be listed here when the workflow is complete.",
    "Bu raporun kanıt listesi okunamadı.": "The evidence list for this report could not be read.",
    "Rapora bağlanmış kaynak kaydı yok.": "No source records are linked to this report.",
    "Kaynağı aç": "Open source",
    "Önceki araştırma koşuları": "Previous research runs",
    "Araştırma": "Research",
    "Durum": "Status",
    "Kayıt": "Records",
    "Rapor": "Reports",
    "Paylaşım": "Sharing",
    "Seçili": "Selected",
    "Onaylanmış rapor çıktısı": "Approved report output",
    "Onaylanmış Bulgu Sayısı": "Approved finding count",
    "Henüz onaylı çıktı yok": "No approved output yet",
    "İnsan onayı tamamlanan ürünler ve rapor bulguları burada yer alacak.": "Products and report findings approved by a human will appear here.",
    "Fiyat yok": "No price",
    "puan ": "rating ",
    "yorum sayısı yok": "no review count",
    "Analist Notu: ": "Analyst note: ",
    "Dışa aktarma biçimi": "Export format",
    "Onaylı Raporu Dışa Aktar": "Export approved report",
    "İndirme işlemi raporu otomatik yayımlamaz.": "Downloading does not automatically publish the report.",
    "Tarih bilgisi yok": "Date unavailable",
    "ortak para birimi": "common currency",
    "Ortak ürünlerde karşılaştırılabilir fiyat yok.": "No comparable prices are available for shared products.",
    "Ortalama fiyat değişimi %{change:+.2f} ({currency})": "Average price change {change:+.2f}% ({currency})",
    "; en düşük fiyat farkı {difference:+.2f} {currency}": "; lowest price difference {difference:+.2f} {currency}",
    "Yeni kaynaklar: {sources}": "New sources: {sources}",
    "Artık görünmeyen kaynaklar: {sources}": "Sources no longer visible: {sources}",
    "Kaynak kümesinde belirgin değişiklik yok": "No notable changes in the source set",
    "Önceki koşuyla karşılaştırma: {summary}. {sources}.": "Comparison with the previous run: {summary}. {sources}.",
    "ana ürün": "canonical product",
    "yorum kaydı": "review record",
    "veri kontrol notları": "data quality notes",
    "araştırma koşusu": "research run",
    "Ürün ve kategori analizi": "Product and category analysis",
    "Fiyat karşılaştırması": "Price comparison",
    "Müşteri yorumları ve talep": "Customer reviews and demand",
    "Kaynaklı araştırma raporu taslağı": "Sourced research report draft",
    "Onaylandı": "Approved",
    "Düzenlenerek onaylandı": "Approved with edits",
    "Yetersiz kanıtlı yorum raporu": "Review report with insufficient evidence",
    "İnceleme durumu bilinmiyor": "Unknown review status",
    # İnsan onayı, kanıt açıklamaları ve rapor durumları aynı sözlükten çevrilir.
    "Database fallback": "Database fallback",
    "database_fallback": "Database fallback",
    "completed": "Completed",
    "running": "Running",
    "failed": "Failed",
    "pending": "Pending",
    "approved": "Approved",
    "edited": "Approved with edits",
    "rejected": "Rejected",
    "dengeli": "Balanced",
    "fiyat_odakli": "Price-focused",
    "puan_odakli": "Rating-focused",
    "Kaynaklar · {sources}": "Sources · {sources}",
    "**Dönem**  \n{start} — {end}": "**Period**  \n{start} — {end}",
    "**Kategori**  \n{category}": "**Category**  \n{category}",
    "{count} kayıt aynı sorgunun önceki koşusundan veritabanı yedeği olarak alındı. Kaynak URL/tarihleri korundu ve ürün eşleşmeleri yeniden insan incelemesine bırakıldı.": "{count} records were restored from a previous run of the same query. Source URLs and dates were preserved, and product matches were returned to human review.",
    "Seçili tarih aralığında kayıt bulunmadı. Mevcut koşu verileri gerçek fetched_at zamanları korunarak yedek gösteriliyor; bu veriler seçili tarih aralığının geçmiş gözlemi olarak yorumlanmamalıdır.": "No records were found in the selected date range. Current-run data is shown as a fallback with its actual fetched_at times; it must not be interpreted as historical data from the selected period.",
    "İş akışı tamamlandı ancak bu koşuda ürün kaydı bulunmuyor. Canlı arama hata/sonuç bilgileri loglandı; örnek fiyat veya puan eklenmedi.": "The workflow completed, but this run contains no product records. Live-search errors and results were logged; no sample prices or ratings were added.",
    "Fiyat değişimi görülen ürün grupları: {changed} / {observed} · Kanıtlı rapor oranı: {evidence:.0%} · İnceleme tamamlanma oranı: {review:.0%} · Yetersiz kanıtlı yorum raporu: {insufficient}": "Product groups with observed price changes: {changed} / {observed} · Evidence-backed report rate: {evidence:.0%} · Review completion rate: {review:.0%} · Review reports with insufficient evidence: {insufficient}",
    "Ürün adı yok": "Unnamed product",
    "Kaynak bilgisi yok": "Source information unavailable",
    "Fiyat sıralaması": "Price ranking",
    "Puan sıralaması": "Rating ranking",
    "Değer skoru sıralaması": "Value score ranking",
    "Filtrelere uyan sonuç bulunamadı.": "No results match the selected filters.",
    "Rapor özetleri": "Report summaries",
    "sıralama_türü": "Ranking type",
    "sıra": "Rank",
    "ürün": "Product",
    "fiyat": "Price",
    "para_birimi": "Currency",
    "puan": "Rating",
    "değer_skoru": "Value score",
    "kaynak": "Source",
    "kaynak_url": "Source URL",
    "gözlem_tarihi": "Observed at",
    "alternatif_kaynaklar": "Alternative sources",
    "diğer_fiyatlar": "Other prices",
    "özet": "Summary",
    "araştırma": "Research",
    "durum": "Status",
    "kategori": "Category",
    "kaynaklar": "Sources",
    "tarih_aralığı": "Date range",
    "başlangıç": "Start",
    "bitiş": "End",
    "analiz_ölçütleri": "Analysis criteria",
    "kampanya_bağlamı": "Campaign context",
    "kayıt_sayısı": "Record count",
    "öncelik_modu": "Priority mode",
    "filtreler": "Filters",
    "geçmiş_karşılaştırması": "Historical comparison",
    "sonuçlar": "Results",
    "fiyat": "Price",
    "puan": "Rating",
    "değer": "Value",
    "rapor_özetleri": "Report summaries",
    "tür": "Type",
    "filtreler": "Filters",
    "sıralama_türü": "Ranking type",
    "sıra": "Rank",
    "ürün": "Product",
    "fiyat": "Price",
    "para_birimi": "Currency",
    "puan": "Rating",
    "değer_skoru": "Value score",
    "kaynak": "Source",
    "kaynak_url": "Source URL",
    "gözlem_tarihi": "Observed at",
    "alternatif_kaynaklar": "Alternative sources",
    "diğer_fiyatlar": "Other prices",
    "Tarih aralığı": "Date range",
    "Belirtilmedi": "Not specified",
    "Uygulanan filtreler": "Applied filters",
    "Geçmiş karşılaştırması": "Historical comparison",
    "Fiyat sıralaması": "Price ranking",
    "Puan sıralaması": "Rating ranking",
    "Değer skoru sıralaması": "Value score ranking",
    "Sıra | Ürün | Fiyat | Puan | Değer skoru | Kaynak | Tarih": "Rank | Product | Price | Rating | Value score | Source | Date",
    "Rapor özetleri": "Report summaries",
    "Fiyat": "Price",
    "Puan": "Rating",
    "Değer": "Value",
    "TRY": "TRY",
    "Tümü": "All",
    "Fiyat · en ucuzdan en pahalıya": "Price · lowest to highest",
    "Kalite / puan · en yüksekten en düşüğe": "Quality / rating · highest to lowest",
    "Kaynak bilgisi yok": "Source information unavailable",
    "Bu sorgu ve kategori için önceki tamamlanmış koşu bulunamadı.": "No previous completed run was found for this query and category.",
    "Seçili aralıkta gözlem bulunmadığından aynı koşunun kayıtları yedek gösteriliyor. Tarih sütunu gerçek fetched_at zamanıdır; inceleme bekleyen satırlar geçici gözlemdir.": "No observations were found in the selected range, so records from this run are shown as a fallback. The date column shows the actual fetched_at time; pending-review rows are provisional observations.",
    "Tarih, kaydın fetched_at gözlem zamanıdır; seçili koşunun tarih aralığı uygulanır. İnceleme bekleyen satırlar geçici gözlem olarak gösterilir.": "The date is the record's fetched_at observation time and the selected run's date range is applied. Pending-review rows are shown as provisional observations.",
    "Kayıtlarda doğrulanabilir ürün puanı/kalite değeri bulunmuyor; puan uydurulmaz.": "No verifiable product rating or quality value is available; ratings are never invented.",
    "Otomatik eşleşme onayı": "Automatic match approval",
    "Ürün eşleşme incelemesi": "Product match review",
    "Bu araştırmada inceleme bekleyen ürün kaydı bulunmuyor.": "No product records are pending review in this research run.",
    "{count} kayıt inceleme bekliyor. En düşük eşleşme güvenli kayıtlar listenin başında gösterilir.": "{count} records are pending review. Records with the lowest match confidence are shown first.",
    "**Kaynak:** {source} · **Fiyat:** {price} · **Eklenme:** {added}": "**Source:** {source} · **Price:** {price} · **Added:** {added}",
    "Marka: {brand} · Model: {model} · Varyant: {variant} · Kategori: {category}": "Brand: {brand} · Model: {model} · Variant: {variant} · Category: {category}",
    "Puan: {rating} · Yorum sayısı: {count}": "Rating: {rating} · Review count: {count}",
    "**Eşleşme güveni:** {confidence}": "**Match confidence:** {confidence}",
    "Özet, kapsam/ölçütler, uygulanan filtreler, sonuç tabloları ve rapor özetleri seçtiğiniz biçimde indirilir.": "Download the summary, scope and criteria, applied filters, result tables, and report summaries in the selected format.",
    "{label} indir": "Download {label}",
    "Araştırma Özeti": "Research summary",
    "Kayıt sayısı": "Record count",
    "Değer skoru önceliği": "Value score priority",
    "Tarih aralığı": "Date range",
    "Kampanya bağlamı": "Campaign context",
    "Uygulanan filtreler": "Applied filters",
    "Belirtilmedi": "Not specified",
    "minimum_price": "Minimum price",
    "maximum_price": "Maximum price",
    "minimum_rating": "Minimum rating",
    "sources": "Sources",
    "| Sıra | Ürün | Fiyat | Puan | Değer skoru | Kaynak | Tarih |": "| Rank | Product | Price | Rating | Value score | Source | Date |",
    "Yorum raporu taslağı": "Review report draft",
    "Onaylı Raporu Dışa Aktar": "Export approved report",
    "Tarih yok": "Date unavailable",
    "Kaynak": "Source",
    "Analistçe onaylanan kayıt / (onaylanan + reddedilen). Henüz karar yoksa 0 gösterilir.": "Analyst-approved records / (approved + rejected). Displays 0 when no decisions have been made.",
    "Aynı ürün ve kaynakta birden çok tarihte fiyatı olan grupların gözlenen gruplara oranı.": "Share of observed product-source groups with prices recorded on multiple dates.",
    "Başlık, marka, model, kategori, fiyat ve stok alanlarının doluluk oranı.": "Share of records with title, brand, model, category, price, and stock fields.",
    "Otomatik veya analist onaylı, yinelenmeyen kayıtların uygun kayıtlar içindeki oranı.": "Share of eligible, non-duplicate records approved automatically or by an analyst.",
    "Fiyat değişimi görülen ürün grupları: {changed} / {observed} · Kanıtlı rapor oranı: {evidence:.0%} · İnceleme tamamlanma oranı: {review:.0%} · Yetersiz kanıtlı yorum raporu: {insufficient}": "Product groups with observed price changes: {changed} / {observed} · Evidence-backed report rate: {evidence:.0%} · Review completion rate: {review:.0%} · Review reports with insufficient evidence: {insufficient}",
    "Araştırma iş akışı tamamlanamadı: ": "The research workflow could not be completed: ",
    "Ayrıntı yok.": "No further details.",
    "Ürün adı eksik": "Product title missing",
    "Marka bilgisi eksik": "Brand information missing",
    "Model bilgisi eksik": "Model information missing",
    "Kategori bilgisi eksik": "Category information missing",
    "Fiyat bilgisi eksik": "Price information missing",
    "Fiyat biçimi geçersiz": "Invalid price format",
    "benzer kayıt bulunuyor": "a similar record exists",
    "Eşleşme güveni hesaplanamamış": "Match confidence could not be calculated",
    "Eşleşme güveni düşük (%{percent})": "Low match confidence ({percent}%)",
    "Kayıt otomatik onay eşiğini geçmedi; başlık ve kaynak doğrulanmalı": "The record did not meet the automatic approval threshold; verify the title and source",
    "İnceleme nedeni: ": "Reason for review: ",
    "Önceki koşuyla karşılaştırma: {summary}. {sources}.": "Comparison with the previous run: {summary}. {sources}.",
    "Ortalama fiyat değişimi %{change:+.2f} ({currency})": "Average price change {change:+.2f}% ({currency})",
    "; en düşük fiyat farkı {difference:+.2f} {currency}": "; lowest price difference {difference:+.2f} {currency}",
    "Yeni kaynaklar: {sources}": "New sources: {sources}",
    "Artık görünmeyen kaynaklar: {sources}": "Sources no longer visible: {sources}",
    "Yorum özeti için kanıt yetersiz; yayımlanmadan önce analist değerlendirmesi gerekir. ": "Evidence for the review summary is insufficient; analyst review is required before publication. ",
    "Onay gerekçesi: kanıt sayısı/yeterliliği sınırlı; bulguları onaylamadan önce kaynakları ayrıca doğrulayın.": "Approval rationale: evidence is limited; verify the sources before approving the findings.",
    "Onay gerekçesi: rapora kaynak kaydı bağlı değil; metni doğrulamadan onaylamayın.": "Approval rationale: no source records are attached; verify the text before approving.",
    "Onay gerekçesi: yorum kanıtı sınırlı; alıntıları ve özetin kanıtla uyumunu özellikle doğrulayın.": "Approval rationale: review evidence is limited; verify the quotations and that the summary matches the evidence.",
    "Onay gerekçesi: iliştirilmiş yorum kaynağı yok; özeti doğrulamadan onaylamayın.": "Approval rationale: no review sources are attached; verify the summary before approving.",
    "Onayla özgün taslağı kabul eder; düzenlenmiş onay metin alanını kaydeder; reddet bulguyu onaylı raporlardan çıkarır.": "Approve accepts the original draft; approve edited saves the edited text; reject excludes the finding from approved reports.",
    "Onayla özgün özeti kabul eder; düzenlenmiş onay metni kaydeder; reddet bu rapor sürümlerini onaylı çıktılardan çıkarır.": "Approve accepts the original summary; approve edited saves the edited text; reject excludes these report versions from approved outputs.",
    "Paylaşım onayı için bekleyen rapor ve ürün incelemeleri tamamlanmalıdır. Onay, dışa aktarma işlemini otomatik yayımlamaz.": "Pending report and product reviews must be completed before sharing approval. Approval does not automatically publish an export.",
    "Rapor paylaşım için onaylandı. Dışa aktarma ayrıca yapılabilir.": "The report is approved for sharing. It can be exported separately.",
    "İndirme işlemi raporu otomatik yayımlamaz.": "Downloading does not automatically publish the report.",
    "İnsan onayı tamamlanan ürünler ve rapor bulguları burada yer alacak.": "Products and report findings approved by a human will appear here.",
    "Kanıt yetersiz: ": "Insufficient evidence: ",
    "Kanıt kaynağı · {date}": "Evidence source · {date}",
    "Yorum kanıtı: ": "Review evidence: ",
    "Onay gerekçesi: rapora {count} kaynak kaydı bağlı; bulguların bu kaynaklarla tutarlılığını kontrol edin.": "Approval rationale: {count} source records are attached; check that findings are consistent with these sources.",
    "Onay gerekçesi: {count} yorum kaydı iliştirilmiş; alıntıların özeti desteklediğini kontrol edin.": "Approval rationale: {count} review records are attached; check that the quotations support the summary.",
    "Yorum kaynağı · {date}": "Review source · {date}",
    "Kanıt kaynağı · {date}": "Evidence source · {date}",
    "Rapor paylaşım onayı tamamlanamadı. Bekleyen ürün ve rapor incelemelerini kontrol edin.": "Could not approve report sharing. Check for pending product and report reviews.",
    "araştırma_özeti": "research_summary",
    "Kaynak: {source} · Fiyat: {price} {currency} · Puan: {rating} · Yorum sayısı: {reviews} · Tarih: {date}": "Source: {source} · Price: {price} {currency} · Rating: {rating} · Reviews: {reviews} · Date: {date}",
    # İndirilebilir onaylı raporların sabit başlıkları çevrilir; bulgu ve alıntı içeriği korunur.
    "Analiz Ölçütleri": "Analysis criteria",
    "Analiz ölçütleri": "Analysis criteria",
    "**Onaylanmış Bulgu Sayısı:** {count}": "**Approved finding count:** {count}",
    "Araştırma başarısız oldu. Sorguyu ve seçilen kaynakları kontrol edip yeniden deneyin.": "Research failed. Check the query and selected sources, then try again.",
    "Bu koşuda canlı kaynaklardan ürün kaydı alınamadı ve aynı sorgu/kaynak kapsamında kullanılabilir önceki veritabanı yedeği bulunamadı. Arama hataları ve genişletilmiş sorgu denemeleri loglandı; örnek fiyat veya puan üretilmedi.": "No product records were collected from live sources, and no previous database records were available for the same query and source scope. Search errors and expanded query attempts were logged; no sample prices or ratings were generated.",
    "# Araştırma Raporu:": "# Research report:",
    "- Araştırma kimliği:": "- Research run ID:",
    "- Oluşturulma:": "- Created:",
    "- Kaynaklar:": "- Sources:",
    "- Kategori kapsamı:": "- Category scope:",
    "- Tarih aralığı:": "- Date range:",
    "- Paylaşım durumu:": "- Sharing status:",
    "- Analiz ölçütleri:": "- Analysis criteria:",
    "- Kampanya bağlamı:": "- Campaign context:",
    "## Onaylanmış ürün kayıtları": "## Approved product records",
    "Onaylanmış ürün kaydı yok.": "No approved product records.",
    "Onaylanmış analiz bulgusu yok.": "No approved analysis findings.",
    "yorum sayısı ": "review count ",
    "  - Kaynak:": "  - Source:",
    "  - Analist notu:": "  - Analyst note:",
    "## Onaylanmış analiz bulguları": "## Approved analysis findings",
    "Analist notu:": "Analyst note:",
    "Kanıtlar:": "Evidence:",
    "tarih yok": "date unavailable",
    "kaynak yok": "source unavailable",
    " — Yorum:": " — Review:",
    "- Kaynak kanıtı yok.": "- No source evidence.",
    "## İzlenebilirlik": "## Traceability",
    "Ajan izi bulunmuyor.": "No agent traces.",
    "## İş akışı geçmişi": "## Workflow history",
    "## İnsan onayı ve analist notları": "## Human review and analyst notes",
    "Analist işlem geçmişi bulunmuyor.": "No analyst action history.",
    "## Kaynak bağlantısı geçmişi": "## Source connection history",
    "Kayıtlı kaynak yapılandırması değişikliği bulunmuyor.": "No registered source configuration changes.",
    "Paylaşıma hazırlamadan önce bekleyen raporları inceleyin.": "Review pending reports before preparing the report for sharing.",
    "Paylaşıma hazırlamadan önce düşük güvenli ürün kayıtlarını inceleyin.": "Review low-confidence product records before preparing the report for sharing.",
    "Paylaşım için en az bir onaylanmış analiz raporu gereklidir.": "At least one approved analysis report is required for sharing.",
    "Paylaşım durumu private veya approved_for_sharing olmalıdır.": "Sharing status must be private or approved_for_sharing.",
    "inceleme bekliyor": "pending review",
    "ürün kaydı": "product record",
    "eşleşme güveni": "match confidence",
    "inceleme durumu": "review status",
    "veri kontrol notları": "data quality notes",
    "kanıt kaynakları": "evidence sources",
    "araştırma koşusu": "research run",
}

# İç durum kodları ve eski dışa aktarma alan adları makine tarafından üretilir;
# Türkçe arayüzde bunları okunur karşılıklara dönüştürmek için ayrıca eşlenirler.
_TR_TRANSLATIONS = {
    "completed": "Tamamlandı",
    "running": "Çalışıyor",
    "failed": "Başarısız",
    "pending": "İnceleme bekliyor",
    "approved": "Onaylandı",
    "edited": "Düzenlenerek onaylandı",
    "rejected": "Reddedildi",
    "auto_approved": "Otomatik eşleşme onayı",
    "analyst_approved": "Analist onayı",
    "analyst_rejected": "Reddedildi",
    "needs_review": "İnceleme bekliyor",
    "approved_for_sharing": "Paylaşım için onaylandı",
    "private": "Özel",
    "database_fallback": "Yerel veritabanı yedeği",
    "balanced": "Dengeli",
    "price_focused": "Fiyat odaklı",
    "rating_focused": "Puan odaklı",
    "minimum_price": "En düşük fiyat",
    "maximum_price": "En yüksek fiyat",
    "minimum_rating": "Minimum puan",
    "sources": "Kaynaklar",
    "approved_records": "Onaylanmış ürün kayıtları",
    "approved_findings": "Onaylanmış analiz bulguları",
    "agent_traces": "Ajan izleri",
    "source_history": "Kaynak geçmişi",
    "analyst_history": "Analist geçmişi",
    "workflow_history": "İş akışı geçmişi",
    "report_share_status": "Rapor paylaşım durumu",
    "researcher_query": "Araştırma sorgusu",
    "selected_category": "Seçili kategori",
    "selected_sources": "Seçili kaynaklar",
    "date_range_start": "Başlangıç tarihi",
    "date_range_end": "Bitiş tarihi",
    "analysis_criteria": "Analiz ölçütleri",
    "campaign_context": "Kampanya bağlamı",
    "record_id": "Kayıt kimliği",
    "report_id": "Rapor kimliği",
    "raw_title": "Ürün adı",
    "agent_type": "Ajan türü",
    "generated_insight": "Oluşturulan bulgu",
    "analyst_status": "Analist durumu",
    "analyst_notes": "Analist notu",
    "evidence_refs": "Kanıt kaynakları",
    "source_url": "Kaynak bağlantısı",
    "fetched_at": "Gözlem tarihi",
    "rating_avg": "Ortalama puan",
    "review_count": "Yorum sayısı",
    "stock_status": "Stok durumu",
    "currency": "Para birimi",
    "price": "Fiyat",
    "type": "Tür",
    "id": "Kimlik",
    "title": "Başlık",
    "insight": "Bulgu",
    "status": "Durum",
    "review_status": "İnceleme durumu",
    "report_share_status": "Rapor paylaşım durumu",
    "action": "Eylem",
    "product": "Ürün",
    "analysis": "Analiz",
    "analyst_action": "Analist işlemi",
    "agent_trace": "Ajan izi",
    "source_history": "Kaynak geçmişi",
    "research": "Araştırma",
    "unknown": "Bilinmiyor",
    "araştırma_özeti": "arastirma_ozeti",
    "research_analysis": "Araştırma analizi",
    "status_updating": "İnceleme durumu güncelleniyor",
    "price_competitor": "Fiyat karşılaştırması",
    "product_category": "Ürün ve kategori analizi",
    "research_rag": "Kaynaklı araştırma raporu taslağı",
    "review_demand": "Müşteri yorumları ve talep",
    "run": "Araştırma koşusu",
    "run_id": "Koşu kimliği",
    "updated_at": "Güncellenme tarihi",
    "created_at": "Oluşturulma tarihi",
    "product_id": "Ürün kimliği",
    "canonical_id": "Ana ürün kimliği",
    "raw_brand": "Marka",
    "raw_model": "Model",
    "raw_variant": "Varyant",
    "raw_category": "Kategori",
    "match_confidence": "Eşleşme güveni",
    "reviewed_at": "İnceleme tarihi",
    "evidence_status": "Kanıt durumu",
    "evidence_notes": "Kanıt notları",
    "data_quality_flags": "Veri kalite işaretleri",
    "remaining_needs_review_records": "İnceleme bekleyen kayıtlar",
    "source_name": "Kaynak",
    "agent_name": "Ajan",
    "input_payload": "Girdi verisi",
    "output_payload": "Çıktı verisi",
    "source_refs": "Kaynak referansları",
    "error_message": "Hata mesajı",
    "started_at": "Başlangıç zamanı",
    "completed_at": "Tamamlanma zamanı",
    "step": "Adım",
    "details": "Ayrıntılar",
    "connector_key": "Bağlayıcı",
    "config": "Yapılandırma",
    "changed_at": "Değişiklik tarihi",
    "entity_type": "Varlık türü",
    "entity_id": "Varlık kimliği",
}

# Onaylı rapor dışa aktarımındaki JSON/CSV şeması İngilizce alan adları kullanır;
# bunların insan tarafından okunur başlıkları iki dilde de aynı sözlük sınırından çözülür.
_EN_MACHINE_TRANSLATIONS = {
    "approved_records": "Approved product records",
    "approved_findings": "Approved analysis findings",
    "agent_traces": "Agent traces",
    "source_history": "Source history",
    "analyst_history": "Analyst history",
    "workflow_history": "Workflow history",
    "run": "Research run",
    "report_share_status": "Report sharing status",
    "researcher_query": "Research query",
    "selected_category": "Selected category",
    "selected_sources": "Selected sources",
    "date_range_start": "Start date",
    "date_range_end": "End date",
    "analysis_criteria": "Analysis criteria",
    "campaign_context": "Campaign context",
    "record_id": "Record ID",
    "report_id": "Report ID",
    "raw_title": "Product title",
    "agent_type": "Agent type",
    "generated_insight": "Generated finding",
    "analyst_status": "Analyst status",
    "analyst_notes": "Analyst note",
    "evidence_refs": "Evidence references",
    "source_url": "Source URL",
    "fetched_at": "Observed at",
    "rating_avg": "Average rating",
    "review_count": "Review count",
    "stock_status": "Stock status",
    "currency": "Currency",
    "price": "Price",
    "type": "Type",
    "id": "ID",
    "title": "Title",
    "insight": "Finding",
    "status": "Status",
    "product_category": "Product and category analysis",
    "price_competitor": "Price comparison",
    "review_demand": "Customer reviews and demand",
    "research_rag": "Sourced research report draft",
    "product": "Product",
    "analysis": "Analysis",
    "analyst_action": "Analyst action",
    "agent_trace": "Agent trace",
    "source_history": "Source history",
    "completed": "Completed",
    "running": "Running",
    "failed": "Failed",
    "pending": "Pending review",
    "approved": "Approved",
    "edited": "Approved with edits",
    "rejected": "Rejected",
    "auto_approved": "Automatic match approval",
    "analyst_approved": "Analyst approval",
    "analyst_rejected": "Rejected",
    "needs_review": "Pending review",
    "approved_for_sharing": "Approved for sharing",
    "private": "Private",
    "database_fallback": "Database fallback",
    "balanced": "Balanced",
    "price_focused": "Price-focused",
    "rating_focused": "Rating-focused",
    "action": "Action",
    "review_status": "Review status",
    "created_at": "Created at",
    "updated_at": "Updated at",
    "run_id": "Research run ID",
    "product_id": "Product ID",
    "canonical_id": "Canonical product ID",
    "raw_brand": "Brand",
    "raw_model": "Model",
    "raw_variant": "Variant",
    "raw_category": "Category",
    "match_confidence": "Match confidence",
    "reviewed_at": "Reviewed at",
    "evidence_status": "Evidence status",
    "evidence_notes": "Evidence notes",
    "data_quality_flags": "Data quality flags",
    "remaining_needs_review_records": "Records pending review",
    "source_name": "Source",
    "agent_name": "Agent",
    "input_payload": "Input payload",
    "output_payload": "Output payload",
    "source_refs": "Source references",
    "error_message": "Error message",
    "started_at": "Started at",
    "completed_at": "Completed at",
    "step": "Step",
    "details": "Details",
    "connector_key": "Connector",
    "config": "Configuration",
    "changed_at": "Changed at",
    "entity_type": "Entity type",
    "entity_id": "Entity ID",
    "research_analysis": "Research analysis",
    "status_updating": "Review status is being updated",
}

# Tek çeviri tablosu bütün arayüz ve dışa aktarma anahtarlarını kapsar;
# Türkçede kullanıcıya görünen Türkçe kaynak ifadeler açıkça kendilerine eşlenir,
# makine alan adları ise Türkçe/İngilizce tablolarındaki karşılıklarını kullanır.
TRANSLATIONS = {
    "tr": {
        **{key: key for key in _EN_TRANSLATIONS},
        **_TR_TRANSLATIONS,
    },
    "en": {
        **_EN_TRANSLATIONS,
        **_EN_MACHINE_TRANSLATIONS,
    },
}


# Çeviri anahtarları seçili dil tablosundan tek noktada çözülür; eksik anahtar
# özgün Türkçe metni sessizce göstermesin diye kullanıcıya görünür hata işareti döner.
def t(key, **kwargs):
    """Oturumdaki kanonik dile göre çeviri döndürür; bilinmeyen anahtarı belirginleştirir."""
    # Dil her çağrıda doğrudan oturum durumundan okunur; böylece bir rerun'da
    # eski bir modül değişkeni veya önceki widget seçimi çeviriyi kilitleyemez.
    key = str(key)
    language = st.session_state.get("lang", "tr")
    translations = TRANSLATIONS.get(language, {})
    translated = translations.get(key, f"[MISSING: {key}]")
    if not kwargs:
        return translated
    try:
        return translated.format(**kwargs)
    except (KeyError, IndexError, TypeError, ValueError):
        return translated


# Katman: Streamlit sunum yardımcısı. Kullanıcıya gösterilecek etiket ve iç durum kodunu alır.
# Dönüş: None; güvenli kaçışla renklendirilmiş HTML rozeti üretir, backend durumunu değiştirmez.
def _render_status_badge(label, status):
    """Durum etiketini seçili dilde güvenli biçimde rozet olarak gösterir."""
    # Çağıran kod etiketi önceden t() ile çözer; burada tekrar çevirmeden yalnızca
    # HTML kaçışı uygulanır, böylece İngilizce sonucu eksik anahtar sayılmaz.
    status_classes = {
        "approved": "badge-success",
        "edited": "badge-success",
        "analyst_approved": "badge-success",
        "auto_approved": "badge-success",
        "approved_for_sharing": "badge-success",
        "completed": "badge-success",
        "pending": "badge-pending",
        "needs_review": "badge-pending",
        "running": "badge-pending",
        "insufficient": "badge-evidence",
        "rejected": "badge-rejected",
        "analyst_rejected": "badge-rejected",
        "failed": "badge-rejected",
    }
    badge_class = status_classes.get(status, "badge-neutral")
    st.markdown(
        f'<span class="status-badge {badge_class}">{html.escape(str(label))}</span>',
        unsafe_allow_html=True,
    )


# Katman: Streamlit boş durum sunumu. Başlık ve açıklama metnini alır.
# Dönüş: None; veri yokken grafik/rapor hatası yerine erişilebilir bilgilendirme kartı gösterir.
def _render_empty_state(title, message):
    """Boş sonuç alanında seçili dilde başlık ve açıklama gösterir."""
    # Çağıran bileşen sabit başlık/açıklamaları önceden t() ile çevirir;
    # bu yardımcı tekrar çeviri yapmadan yalnızca güvenli HTML kaçışı uygular.
    st.markdown(
        '<div class="empty-state">'
        '<div class="empty-state-icon">—</div>'
        f'<div class="empty-state-title">{html.escape(str(title))}</div>'
        f'<div class="empty-state-message">{html.escape(str(message))}</div>'
        "</div>",
        unsafe_allow_html=True,
    )


# Katman: sunum biçimlendirme. Opsiyonel ISO zaman damgasını alır.
# Dönüş: yerel tarih-saat metni; eksik veya geçersiz girdide açık bir yer tutucu döndürür.
def _format_timestamp(value):
    """ISO zaman damgasını yerel gösterime çevirip hatalı değeri belirtir."""
    # ISO zaman damgasını yerel gösterime çevirir; eksik/geçersiz değeri açıkça belirtir.
    try:
        return datetime.fromisoformat(value).astimezone().strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError):
        return t("Tarih bilgisi yok")


# Katman: sunum biçimlendirme. Rapor metnini alır; UUID ve teknik alan adlarını kullanıcı metnine çevirir.
# Dönüş: görüntüleme için sadeleştirilmiş metin; veritabanındaki özgün insight değiştirilmez.
def _format_insight(value):
    """Teknik kimlik ve alan adlarını görüntüleme metninde kullanıcı diline çevirir."""
    # İç raporlardaki teknik kimlik ve alan adlarını kullanıcıya yönelik metinle değiştirir.
    text = re.sub(
        r"\[([0-9a-fA-F]{8})\s*\|\s*([^\]]+)\]",
        r"[\2]",
        value,
    )
    text = re.sub(
        r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b",
        "",
        text,
    )
    for field_name, label in {
        "needs_review": "inceleme bekliyor",
        "record_id": "ürün kaydı",
        "canonical_id": "ana ürün",
        "review_id": "yorum kaydı",
        "match_confidence": "eşleşme güveni",
        "review_status": "inceleme durumu",
        "data_quality_flags": "veri kontrol notları",
        "evidence_refs": "kanıt kaynakları",
        "analyst_status": "inceleme durumu",
        "run_id": "araştırma koşusu",
    }.items():
        # Rapor metnindeki tanınan alan etiketleri arayüz diline çevrilir;
        # diğer rapor içeriği ve kaynaklardan gelen olgulara müdahale edilmez.
        text = re.sub(
            rf"\b{field_name}\b",
            t(label),
            text,
            flags=re.IGNORECASE,
        )
    return text


def _historical_summary(comparison):
    """Opsiyonel geçmiş ölçütlerini seçili dilde kısa bir özet olarak biçimlendirir."""
    if not isinstance(comparison, dict):
        return t("Bu sorgu için önceki tamamlanmış koşu bulunamadı.")
    # Para birimi bilinmiyorsa sabit Türkçe ifade bırakılmaz; varsayılan da seçili dile çevrilir.
    currency = comparison.get("currency") or t("ortak para birimi")
    try:
        change = float(comparison.get("average_price_change_percent"))
    except (TypeError, ValueError, OverflowError):
        change = None
    if change is None:
        price_summary = t("Ortak ürünlerde karşılaştırılabilir fiyat yok.")
    else:
        price_summary = t(
            "Ortalama fiyat değişimi %{change:+.2f} ({currency})",
            change=change,
            currency=currency,
        )
    try:
        lowest_difference = float(comparison.get("lowest_price_difference"))
    except (TypeError, ValueError, OverflowError):
        lowest_difference = None
    if lowest_difference is not None:
        price_summary += t(
            "; en düşük fiyat farkı {difference:+.2f} {currency}",
            difference=lowest_difference,
            currency=currency,
        )
    source_changes = []
    added = comparison.get("added_sources") or []
    removed = comparison.get("removed_sources") or []
    if not isinstance(added, list):
        added = []
    if not isinstance(removed, list):
        removed = []
    if added:
        source_changes.append(
            t("Yeni kaynaklar: {sources}", sources=", ".join(added))
        )
    if removed:
        source_changes.append(
            t(
                "Artık görünmeyen kaynaklar: {sources}",
                sources=", ".join(removed),
            )
        )
    if not source_changes:
        source_changes.append(t("Kaynak kümesinde belirgin değişiklik yok"))
    return t(
        "Önceki koşuyla karşılaştırma: {summary}. {sources}.",
        summary=price_summary,
        sources="; ".join(source_changes),
    )


def _approval_reason(record):
    """Ürün kaydının neden insan incelemesi gerektirdiğini seçili dilde açıklar."""
    confidence = record.get("match_confidence")
    reasons = []
    try:
        confidence = float(confidence) if confidence is not None else None
    except (TypeError, ValueError, OverflowError):
        confidence = None
    if confidence is None:
        reasons.append(t("Eşleşme güveni hesaplanamamış"))
    elif confidence < 0.8:
        reasons.append(
            t("Eşleşme güveni düşük (%{percent})", percent=f"{confidence * 100:.0f}")
        )

    flags = record.get("data_quality_flags") or []
    if isinstance(flags, str):
        try:
            flags = json.loads(flags)
        except (json.JSONDecodeError, TypeError):
            flags = []
    flag_labels = {
        "missing_title": t("ürün adı eksik"),
        "missing_brand": t("marka bilgisi eksik"),
        "missing_model": t("model bilgisi eksik"),
        "missing_category": t("kategori bilgisi eksik"),
        "missing_price": t("fiyat bilgisi eksik"),
        "invalid_price": t("fiyat biçimi geçersiz"),
        "duplicate_in_run": t("benzer kayıt bulunuyor"),
    }
    if isinstance(flags, list):
        reasons.extend(
            flag_labels[flag]
            for flag in flags
            if isinstance(flag, str) and flag in flag_labels
        )
    if record.get("missing_duplicate_flag") in {
        "duplicate",
        "missing_and_duplicate",
    } and t("benzer kayıt bulunuyor") not in reasons:
        reasons.append(t("benzer kayıt bulunuyor"))
    if not reasons:
        reasons.append(
            t("Kayıt otomatik onay eşiğini geçmedi; başlık ve kaynak doğrulanmalı")
        )
    return t("İnceleme nedeni: ") + "; ".join(dict.fromkeys(reasons)) + "."


def _filter_rankings(
    items,
    *,
    minimum_price,
    maximum_price,
    minimum_rating,
    selected_sources,
    rating_table=False,
):
    """Apply display-only price, rating, and seller filters to ranking rows."""
    # Filtreler saklanan sıralamayı veya veritabanını değiştirmez; yalnızca ekrandaki adayları daraltır.
    filtered = []
    for item in items:
        price = item.get("lowest_price")
        if price is None:
            price = item.get("price")
        try:
            price = float(price) if price is not None else None
        except (TypeError, ValueError, OverflowError):
            price = None
        if price is None and (minimum_price > 0 or maximum_price > 0):
            continue
        if price is not None and price < minimum_price:
            continue
        if maximum_price > 0 and (price is None or price > maximum_price):
            continue
        rating = (
            item.get("quality_score")
            if rating_table
            else item.get("rating_score", item.get("quality_score"))
        )
        try:
            rating = float(rating) if rating is not None else None
        except (TypeError, ValueError, OverflowError):
            rating = None
        if minimum_rating > 0 and (rating is None or rating < minimum_rating):
            continue
        if selected_sources and item.get("source_name") not in selected_sources:
            continue
        filtered.append(item)
    return filtered


def _export_row(item, ranking_type):
    """Reduce a ranking item to user-facing report fields."""
    rating = item.get("rating_score")
    if rating is None:
        rating = item.get("quality_score")
    # Dışa aktarıma iç uygulama alanları değil, paylaşılabilir ürün/teklif bilgileri alınır.
    alternatives = item.get("alternative_sources") or []
    if not isinstance(alternatives, list):
        alternatives = []
    price_options = item.get("price_options") or []
    if not isinstance(price_options, list):
        price_options = []
    return {
        # Sıralama adı, JSON/CSV yerelleştirmesinde alan türüne göre bir kez çevrilir;
        # önceden çevrilmiş metni payload'a koymak strict t() ile çift çözümleme üretirdi.
        "sıralama_türü": ranking_type,
        "sıra": item.get("rank"),
        "ürün": item.get("raw_title") or t("Ürün adı yok"),
        "fiyat": item.get("lowest_price", item.get("price")),
        "para_birimi": item.get("lowest_price_currency") or item.get("currency") or "TRY",
        "puan": rating,
        "değer_skoru": item.get("deger_skoru"),
        "kaynak": item.get("source_name") or t("Kaynak bilgisi yok"),
        "kaynak_url": item.get("source_url") or "",
        "gözlem_tarihi": item.get("fetched_at") or "",
        "alternatif_kaynaklar": ", ".join(str(source) for source in alternatives),
        "diğer_fiyatlar": "; ".join(
            f"{option.get('source_name') or t('Kaynak')}: "
            f"{option.get('price')} {option.get('currency') or 'TRY'}"
            for option in price_options
            if isinstance(option, dict)
            and option.get("record_id") != item.get("record_id")
        ),
    }


# JSON/CSV dışa aktarımında yalnızca şema anahtarları ve bilinen durum/ölçüt
# değerleri çevrilir; ürün adı, sorgu, satıcı ve kanıt metni kullanıcı verisi olarak korunur.
def _localize_export_payload(value, field_name=None):
    """Kullanıcı ve kaynak verisini koruyup dışa aktarma etiketlerini yerelleştirir."""
    if isinstance(value, dict):
        return {
            t(str(key)): _localize_export_payload(item, str(key))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_localize_export_payload(item, field_name) for item in value]
    if isinstance(value, str) and value and field_name in {
        "durum",
        "tür",
        "sıralama_türü",
        "öncelik_modu",
        "status",
        "agent_type",
        "type",
        "review_status",
        "analyst_status",
        "report_share_status",
        "action",
    }:
        return t(value)
    return value


# Onaylı rapor üreticisinin mevcut sözleşmesi korunur; dönen JSON/CSV şema
# başlıkları çevrilir, Markdown'da ise yalnızca sabit rapor etiketleri değiştirilir.
def _localize_approved_export(filename, content, export_format):
    """Onaylı rapor başlıklarını çevirirken kanıt metnini değiştirmeden korur."""
    language = st.session_state.get("lang", "tr")
    if filename.startswith("research-") and language == "tr":
        filename = "arastirma-" + filename[len("research-") :]
    if export_format == "json":
        localized = _localize_export_payload(json.loads(content))
        return filename, json.dumps(localized, ensure_ascii=False, indent=2)
    if export_format == "csv":
        reader = csv.DictReader(io.StringIO(content))
        fields = [t(name) for name in (reader.fieldnames or [])]
        rows = [
            _localize_export_payload(dict(row))
            for row in reader
        ]
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
        return filename, output.getvalue()
    if export_format == "markdown":
        # Rapor metni ve kaynak alıntıları araştırma verisidir; yalnızca sabit
        # başlık/alan etiketleri çevrilerek kanıt içeriği olduğu gibi korunur.
        markdown_prefixes = (
            "# Araştırma Raporu:",
            "- Araştırma kimliği:",
            "- Oluşturulma:",
            "- Kaynaklar:",
            "- Kategori kapsamı:",
            "- Tarih aralığı:",
            "- Paylaşım durumu:",
            "- Analiz ölçütleri:",
            "- Kampanya bağlamı:",
            "  - Kaynak:",
            "  - Analist notu:",
            "Analist notu:",
        )
        markdown_exact_lines = (
            "## Onaylanmış ürün kayıtları",
            "Onaylanmış ürün kaydı yok.",
            "## Onaylanmış analiz bulguları",
            "Onaylanmış analiz bulgusu yok.",
            "Kanıtlar:",
            "- Kaynak kanıtı yok.",
            "## İzlenebilirlik",
            "Ajan izi bulunmuyor.",
            "## İş akışı geçmişi",
            "## İnsan onayı ve analist notları",
            "Analist işlem geçmişi bulunmuyor.",
            "## Kaynak bağlantısı geçmişi",
            "Kayıtlı kaynak yapılandırması değişikliği bulunmuyor.",
        )
        localized_lines = []
        for line in content.splitlines():
            # Yalnızca satırın sabit etiket öneki çevrilir; ürün adı, alıntı,
            # kaynak URL'si ve not içindeki aynı sözcükler araştırma verisi olarak kalır.
            prefix = next(
                (label for label in markdown_prefixes if line.startswith(label)),
                None,
            )
            if prefix is not None:
                line = t(prefix) + line[len(prefix) :]
            elif line in markdown_exact_lines:
                line = t(line)
            localized_lines.append(line)
        return filename, "\n".join(localized_lines)
    return filename, content


def _build_export_content(
    export_format,
    *,
    run,
    rankings,
    price_rows,
    quality_rows,
    value_rows,
    filters,
    reports,
):
    """Build portable JSON, CSV, or Markdown for the current research view."""
    # Önce tek ortak payload hazırlanır; üç biçim de aynı özet, filtre ve sıralama kapsamını taşır.
    historical = rankings.get("historical_comparison")
    sources = run.get("selected_sources") or []
    if isinstance(sources, str):
        try:
            sources = json.loads(sources)
        except (json.JSONDecodeError, TypeError):
            sources = []
    if not isinstance(sources, list):
        sources = []
    payload = {
        "özet": {
            "araştırma": run.get("researcher_query") or "",
            "durum": run.get("status") or "bilinmiyor",
            # Kategori boşsa yalnızca arayüz varsayılanı çevrilir; kullanıcı tarafından girilen kategori verisi aynen korunur.
            "kategori": run.get("selected_category") or t("Tümü"),
            "kaynaklar": [str(source) for source in sources],
            "tarih_aralığı": {
                "başlangıç": run.get("date_range_start"),
                "bitiş": run.get("date_range_end"),
            },
            "analiz_ölçütleri": run.get("analysis_criteria") or "",
            "kampanya_bağlamı": run.get("campaign_context") or "",
            "kayıt_sayısı": rankings.get("total_records", 0),
            "öncelik_modu": rankings.get("priority_mode") or "dengeli",
        },
        "filtreler": filters,
        "geçmiş_karşılaştırması": (
            historical if isinstance(historical, dict) else None
        ),
        "sonuçlar": {
            "fiyat": [_export_row(item, "Fiyat") for item in price_rows],
            "puan": [_export_row(item, "Puan") for item in quality_rows],
            "değer": [_export_row(item, "Değer") for item in value_rows],
        },
        "rapor_özetleri": [
            {
                "tür": REPORT_TYPE_LABELS.get(
                    report.get("agent_type"), "research_analysis"
                ),
                "durum": ANALYST_STATUS_LABELS.get(
                    report.get("analyst_status"), "status_updating"
                ),
                "özet": _format_insight(report.get("generated_insight") or ""),
            }
            for report in reports
        ],
    }
    if export_format == "json":
        # JSON alan adları ve durum/öncelik etiketleri seçilen dile göre çevrilir;
        # arama sorgusu ve kaynak verileri kaynak metin olarak değiştirilmeden kalır.
        return (
            json.dumps(
                _localize_export_payload(payload),
                ensure_ascii=False,
                indent=2,
            ),
            "application/json",
        )

    rows = [
        *payload["sonuçlar"]["fiyat"],
        *payload["sonuçlar"]["puan"],
        *payload["sonuçlar"]["değer"],
    ]
    if export_format == "csv":
        # Sonuç yoksa bile CSV başlıkları sabit kalır; rapor özeti/filtreler boş dışa aktarımda kaybolmaz.
        output = io.StringIO(newline="")
        summary_fields = {
            "araştırma": payload["özet"]["araştırma"],
            "durum": payload["özet"]["durum"],
            "kategori": payload["özet"]["kategori"],
            "kaynaklar": ", ".join(payload["özet"]["kaynaklar"]),
            "tarih_aralığı": (
                f"{payload['özet']['tarih_aralığı']['başlangıç'] or ''} – "
                f"{payload['özet']['tarih_aralığı']['bitiş'] or ''}"
            ),
            "analiz_ölçütleri": payload["özet"]["analiz_ölçütleri"],
            "kampanya_bağlamı": payload["özet"]["kampanya_bağlamı"],
            "kayıt_sayısı": payload["özet"]["kayıt_sayısı"],
            "öncelik_modu": payload["özet"]["öncelik_modu"],
            "filtreler": json.dumps(
                _localize_export_payload(filters),
                ensure_ascii=False,
            ),
            "geçmiş_karşılaştırması": _historical_summary(historical),
        }
        csv_rows = [{**summary_fields, **row} for row in rows] or [summary_fields]
        # CSV sütun başlıkları JSON ile aynı sözlüğü kullanır; kullanıcı metni aynen taşınır.
        csv_rows = [_localize_export_payload(row) for row in csv_rows]
        fieldnames = list(csv_rows[0]) if rows else [
            *[t(key) for key in summary_fields],
            *[
                t(key)
                for key in (
                    "sıralama_türü",
                    "sıra",
                    "ürün",
                    "fiyat",
                    "para_birimi",
                    "puan",
                    "değer_skoru",
                    "kaynak",
                    "kaynak_url",
                    "gözlem_tarihi",
                    "alternatif_kaynaklar",
                    "diğer_fiyatlar",
                )
            ],
        ]
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(csv_rows)
        return output.getvalue(), "text/csv"

    lines = [
        f"# {t('Araştırma Özeti')}: {payload['özet']['araştırma']}",
        "",
        f"- {t('Durum')}: {t(str(payload['özet']['durum']))}",
        f"- {t('Kategori')}: {payload['özet']['kategori']}",
        f"- {t('Kayıt sayısı')}: {payload['özet']['kayıt_sayısı']}",
        f"- {t('Değer skoru önceliği')}: {t(str(payload['özet']['öncelik_modu']))}",
        f"- {t('Tarih aralığı')}: {payload['özet']['tarih_aralığı']['başlangıç'] or t('Belirtilmedi')} – "
        f"{payload['özet']['tarih_aralığı']['bitiş'] or t('Belirtilmedi')}",
        f"- {t('Kaynaklar')}: {', '.join(payload['özet']['kaynaklar']) or t('Belirtilmedi')}",
        f"- {t('Analiz ölçütleri')}: {payload['özet']['analiz_ölçütleri'] or t('Belirtilmedi')}",
        f"- {t('Kampanya bağlamı')}: {payload['özet']['kampanya_bağlamı'] or t('Belirtilmedi')}",
        f"- {t('Uygulanan filtreler')}: {json.dumps(_localize_export_payload(filters), ensure_ascii=False)}",
        f"- {t('Geçmiş karşılaştırması')}: {_historical_summary(historical)}",
    ]
    for section, title in (
        ("fiyat", t("Fiyat sıralaması")),
        ("puan", t("Puan sıralaması")),
        ("değer", t("Değer skoru sıralaması")),
    ):
        # Markdown her sıralama grubunu ayrı tutar; filtre sonrası boş gruplar da açıkça belirtilir.
        lines.extend(["", f"## {title}", ""])
        table_rows = payload["sonuçlar"][section]
        if not table_rows:
            lines.append(t("Filtrelere uyan sonuç bulunamadı."))
            continue
        lines.extend(
            [
                t("| Sıra | Ürün | Fiyat | Puan | Değer skoru | Kaynak | Tarih |"),
                "|---:|---|---:|---:|---:|---|---|",
            ]
        )
        for item in table_rows:
            escaped_title = str(item["ürün"]).replace("|", "&#124;")
            lines.append(
                f"| {item['sıra'] or ''} | {escaped_title} | "
                f"{item['fiyat'] if item['fiyat'] is not None else ''} "
                f"{item['para_birimi']} | {item['puan'] if item['puan'] is not None else ''} | "
                f"{item['değer_skoru'] if item['değer_skoru'] is not None else ''} | "
                f"{item['kaynak']} | {item['gözlem_tarihi']} |"
            )
    if payload["rapor_özetleri"]:
        lines.extend(["", f"## {t('Rapor özetleri')}"])
        for report in payload["rapor_özetleri"]:
            lines.extend(
                [
                    "",
                    # Markdown rapor özetleri payload içinde kaynak Türkçe anahtarları taşır;
                    # burada tek kez t() uygulayarak başlığı seçili dile göre üretiriz.
                    f"### {t(report['tür'])} · {t(report['durum'])}",
                    report["özet"],
                ]
            )
    return "\n".join(lines), "text/markdown"


# Dil seçimi, başlık ve diğer bileşenler çizilmeden önce oturumda doğrulanır;
# eski sürümde saklanmış görünen "Türkçe"/"English" değerleri de geriye dönük uyumla çevrilir.
if st.session_state.get("lang") not in {"tr", "en"}:
    st.session_state["lang"] = "tr"

language_choice = st.session_state.get(
    "ui_language_choice",
    st.session_state["lang"],
)
if language_choice == "Türkçe":
    language_choice = "tr"
elif language_choice == "English":
    language_choice = "en"
if language_choice not in {"tr", "en"}:
    language_choice = st.session_state["lang"]
st.session_state["lang"] = language_choice
st.session_state["ui_language_choice"] = language_choice


def _sync_language_choice():
    """Seçici değiştiği anda kanonik oturum dilini günceller."""
    # Streamlit callback'i yeniden çizimden önce çalıştığından başlık ve tüm
    # aşağı akış bileşenleri aynı rerun içinde yeni dil değerini okur.
    st.session_state["lang"] = st.session_state["ui_language_choice"]


# Sayfa yapılandırması ilk Streamlit çizim komutu olarak kalır; başlık çevirisi
# artık doğrulanmış oturum dilinden üretilir ve dil değişiminde güncellenir.
st.set_page_config(
    page_title=t("E-Ticaret Pazar Araştırma Otomasyonu"),
    layout="wide",
)

# Dil seçicisi sayfadaki ilk görünür bileşendir; yalnızca "lang" / "en" kodları
# saklanır, görünen adlar çeviri fonksiyonundan gelir ve callback anında yeniler.
st.sidebar.selectbox(
    t("Dil"),
    ("tr", "en"),
    format_func=lambda value: t("Türkçe") if value == "tr" else t("English"),
    key="ui_language_choice",
    on_change=_sync_language_choice,
)

st.markdown(
    """
    <style>
    .stApp {
        /* Tema renkleri metin, alan, rozet ve tablo çevresindeki özel stillere aktarılır;
           Streamlit'in kendi tema değişkenleri hiçbir yerde sabit renkle ezilmez. */
        --panel-ink: var(--text-color, inherit);
        --panel-muted: var(--text-color, inherit);
        --panel-border: var(--border-color, rgba(128, 128, 128, .35));
        --panel-bg: var(--background-color, transparent);
        --panel-surface: var(--secondary-background-color, var(--background-color, transparent));
        --panel-accent: var(--primary-color, currentColor);
        background: var(--panel-bg) !important;
        color: var(--panel-ink) !important;
    }
    [data-testid="stAppViewContainer"], [data-testid="stMain"] {
        background: var(--panel-bg) !important;
        color: var(--panel-ink) !important;
    }
    header[data-testid="stHeader"] {
        background: transparent !important;
        backdrop-filter: none !important;
        box-shadow: none !important;
    }
    .block-container { padding-top: 2rem; padding-bottom: 3rem; max-width: 1480px; }
    html, body, [class*="css"] {
        font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
        color: var(--panel-ink);
    }
    [data-testid="stMetric"] {
        background: var(--panel-surface); border: 1px solid var(--panel-border);
        border-radius: 13px; padding: 1rem 1.05rem;
        box-shadow: none;
        min-height: 112px;
    }
    [data-testid="stMetricLabel"] p { color: var(--panel-muted); font-size: .8rem; font-weight: 600; }
    [data-testid="stMetricValue"] { color: var(--panel-ink); font-size: 1.55rem; font-weight: 700; }
    [data-testid="stMetricDelta"] { font-size: .78rem; }
    div[data-testid="stVerticalBlockBorderWrapper"] {
        background: var(--panel-surface); border: 1px solid var(--panel-border);
        border-radius: 13px; box-shadow: none;
    }
    div[data-testid="stTabs"] [data-baseweb="tab-list"] {
        gap: 5px; border-bottom: 1px solid var(--panel-border);
    }
    div[data-testid="stTabs"] button {
        color: var(--panel-ink); font-size: .9rem; font-weight: 650;
        padding: 12px 16px;
    }
    div[data-testid="stTabs"] button[aria-selected="true"] {
        color: var(--panel-ink); border-bottom-color: var(--panel-accent);
    }
    .stButton > button, .stDownloadButton > button {
        border: 1px solid var(--panel-border); border-radius: 9px; font-weight: 650;
        min-height: 40px; box-shadow: none;
        background: var(--panel-surface) !important; color: var(--panel-ink) !important;
        transition: border-color .15s ease, background .15s ease, transform .15s ease;
    }
    .stButton > button:hover, .stDownloadButton > button:hover {
        border-color: var(--panel-accent); background: var(--panel-bg) !important; transform: translateY(-1px);
    }
    [data-testid="stButton"] > button[data-testid^="stBaseButton-"],
    [data-testid="stDownloadButton"] > button[data-testid^="stBaseButton-"] {
        background-color: var(--panel-surface) !important;
        color: var(--panel-ink) !important;
    }
    .stTextInput input, .stTextArea textarea, [data-baseweb="select"] > div {
        border-radius: 9px; border-color: var(--panel-border); background: var(--panel-surface);
    }
    input::placeholder, textarea::placeholder {
        color: var(--panel-muted) !important;
    }
    [data-testid="stWidgetLabel"] p,
    [data-testid="stWidgetLabel"] label,
    [data-testid="stMarkdownContainer"] p,
    [data-testid="stCaptionContainer"] p,
    [data-testid="stText"] {
        color: var(--panel-ink) !important;
    }
    input, textarea, [data-testid="stDateInput"] input {
        background: var(--panel-surface) !important;
        color: var(--panel-ink) !important;
        border-color: var(--panel-border) !important;
    }
    [data-testid="stMultiSelect"] [data-baseweb="select"],
    [data-testid="stSelectbox"] [data-baseweb="select"],
    [data-testid="stMultiSelect"] [role="combobox"],
    [data-testid="stSelectbox"] [role="combobox"] {
        background: var(--panel-surface) !important;
        color: var(--panel-ink) !important;
        border-color: var(--panel-border) !important;
    }
    [data-testid="stMultiSelect"] [data-baseweb="select"] *,
    [data-testid="stSelectbox"] [data-baseweb="select"] * {
        color: var(--panel-ink) !important;
    }
    [data-testid="stDateInputField"],
    [data-testid="stSelectbox"] [role="group"],
    [data-testid="stMultiSelect"] [role="group"],
    [data-testid="stMultiSelectTagsContainer"] {
        background: var(--panel-surface) !important;
        color: var(--panel-ink) !important;
        border-color: var(--panel-border) !important;
        border-radius: 9px !important;
    }
    [data-testid="stDateInputField"] [role="spinbutton"],
    [data-testid="stDateInputField"] [data-testid="stDateInputFieldsScroller"] {
        color: var(--panel-ink) !important;
    }
    [data-testid="stMultiSelect"] [data-baseweb="tag"] {
        color: var(--panel-ink) !important;
        background: rgba(128, 128, 128, .16) !important;
        border: 1px solid var(--panel-border);
    }
    .status-badge {
        display: inline-flex; align-items: center; gap: 5px;
        border-radius: 999px; padding: 4px 10px; font-size: .74rem;
        font-weight: 700; line-height: 1.25; white-space: nowrap;
    }
    /* Rozet metni etkin tema rengini izler; durum ayrımı kontrastı bozmayan kenarlıkla korunur. */
    .badge-success, .badge-pending, .badge-evidence, .badge-rejected, .badge-neutral {
        color: var(--panel-ink); background: rgba(128, 128, 128, .12);
        border: 1px solid var(--panel-border);
    }
    .empty-state {
        padding: 28px 20px; text-align: center; background: var(--panel-surface);
        border: 1px dashed var(--panel-border); border-radius: 13px; margin: 8px 0 14px;
    }
    .empty-state-icon { color: var(--panel-muted); font-size: 1.35rem; font-weight: 700; }
    .empty-state-title { color: var(--panel-ink); font-weight: 700; margin: 6px 0 3px; }
    .empty-state-message { color: var(--panel-muted); font-size: .86rem; }
    [data-testid="stAlert"] { border-radius: 10px; }
    [data-testid="stDataFrame"], [data-testid="stTable"] { color: var(--panel-ink); }
    h1, h2, h3 { letter-spacing: -.025em; color: var(--panel-ink); }
    </style>
    """,
    unsafe_allow_html=True,
)

# Başlığı Streamlit'in yerel bileşenleriyle çizmek, HTML'deki sabit renk riskini
# kaldırır ve metnin seçili tema rengini/erişilebilirlik davranışını devralmasını sağlar.
st.title(t("E-Ticaret Pazar Araştırma Otomasyonu"))
st.caption(t("Ürün, fiyat ve müşteri içgörülerini tek merkezden yönetin"))

# Katman: UI-DB bağlantısı. Her Streamlit çalıştırmasında aynı başlatıcı üzerinden kalıcı DB açılır.
# Arayüz iş kurallarını kopyalamaz; yazma/onay/rapor kararlarını ana modül ve veri katmanına yönlendirir.
conn = get_conn()

# Yeni koşu sorgusu ve serbest biçimli web mağazası filtresi; yerel alt başlık
# tercih edilerek gereksiz HTML kullanımı azaltılır ve tema metin rengi korunur.
st.subheader(t("Yeni araştırma"))
live_query = st.text_input(t("Araştırma Sorgusu"), placeholder=t("Ürün adını yazın"))
# Kaldırılan kayıtlı kaynak seçicisinin varsayılanı boştur; kategori ve tarih yeni koşu kapsamını belirler.
selected_registered_sources: list[str] = []
selected_source_text = st.text_area(
    t("Web mağazaları (isteğe bağlı; virgül veya satırla ayırın)"),
    placeholder="trendyol, hepsiburada\nn11, amazon",
    height=80,
    help=t(
        "Boş bırakılırsa genel web araması yapılır. Site adları isteğe bağlı filtrelerdir; birden fazla site için sayı sınırı yoktur."
    ),
)
filter_columns = st.columns([1.4, 1, 1])
with filter_columns[0]:
    selected_category = st.text_input(t("Kategori kapsamı (isteğe bağlı)"))
with filter_columns[1]:
    date_start_value = st.date_input(t("Başlangıç tarihi"), value=None)
with filter_columns[2]:
    date_end_value = st.date_input(t("Bitiş tarihi"), value=None)
analysis_columns = st.columns(2)
with analysis_columns[0]:
    analysis_criteria = st.text_area(
        t("Analiz ölçütleri (isteğe bağlı)"),
        placeholder=t("Örn. yalnızca aynı varyantı karşılaştır; fiyatları para birimine göre ayır."),
    )
with analysis_columns[1]:
    campaign_context = st.text_area(
        t("Fiyat/kampanya yorumlama bağlamı (analist notu)"),
        placeholder=t("Bu alan kaynakta doğrulanmış kampanya bilgisi değildir."),
    )
st.caption(
    t(
        "Kategori, analiz ölçütleri ve analist notu arama varyasyonlarında kullanılır; tarih aralığı kayıtların gözlem tarihlerini filtreler."
    )
)
if st.button(t("Web'den Ara ve Analiz Et")):
    # Tarih aralığını ve sorguyu doğrulamadan önce araştırma koşusu oluşturmaz.
    query = live_query.strip()
    if not query:
        st.warning(t("Lütfen araştırmak istediğiniz ürün adını girin."))
    elif (
        date_start_value is not None
        and date_end_value is not None
        and date_start_value > date_end_value
    ):
        st.warning(t("Başlangıç tarihi bitiş tarihinden sonra olamaz."))
    else:
        # Kaldırılan kayıtlı kaynak seçicisinin varsayılanı boş kalır; web filtreleri korunur.
        selected_sources = list(selected_registered_sources) + [
            source.strip()
            for source in re.split(r"[,\r\n]+", selected_source_text)
            if source.strip()
        ]
        if not selected_sources:
            selected_sources = ["Canlı Web Araması"]
        live_run_id = create_research_run(
            conn=conn,
            query=query,
            sources=selected_sources,
            date_start=date_start_value.isoformat() if date_start_value else None,
            date_end=date_end_value.isoformat() if date_end_value else None,
            category=selected_category.strip() or None,
            analysis_criteria=analysis_criteria.strip() or None,
            campaign_context=campaign_context.strip() or None,
        )
        # Dört aşamalı toplama/temizleme/eşleştirme/analiz sürecini mevcut workflow yürütür.
        # UI burada yalnızca sonuç durumunu gösterir; düşük güvenli eşleşmeler otomatik onaylanmaz.
        with st.spinner(t("Web'de ürün ve fiyat bilgileri aranıyor...")):
            try:
                workflow_result = run_research_workflow(
                    conn, live_run_id, collect=True
                )
                collected_ids = workflow_result["record_ids"]
                fallback_ids = workflow_result.get("fallback_record_ids", [])
                if fallback_ids:
                    st.session_state["last_live_search_status"] = "database_fallback"
                elif collected_ids:
                    st.session_state["last_live_search_status"] = "completed"
                else:
                    st.session_state["last_live_search_status"] = "empty"
            except (OSError, ValueError, RuntimeError) as exc:
                st.session_state["last_live_search_status"] = "failed"
                st.session_state["last_live_search_error"] = str(exc)
        st.session_state["new_live_run_id"] = live_run_id
        st.rerun()

# İşlem sonucunu tek seferlik gösterir; sonraki rerun'da eski durum yeniden görünmez.
search_status = st.session_state.pop("last_live_search_status", None)
if search_status == "empty":
    st.info(
        t(
            "Bu koşuda canlı kaynaklardan ürün kaydı alınamadı ve aynı sorgu/kaynak kapsamında kullanılabilir önceki veritabanı yedeği bulunamadı. Arama hataları ve genişletilmiş sorgu denemeleri loglandı; örnek fiyat veya puan üretilmedi."
        )
    )
elif search_status == "completed":
    st.success(t("Canlı araştırma tamamlandı."))
elif search_status == "database_fallback":
    st.warning(
        t(
            "Canlı arama kayıt döndürmedi; aynı ürün sorgusunun önceki koşudaki kaynaklı verileri yedek olarak kullanıldı ve insan incelemesine bırakıldı."
        )
    )
elif search_status == "failed":
    # Türkçe oturumda mevcut ayrıntılı hata korunur; İngilizce oturumda
    # çevrilemeyen backend istisnası yerine aynı eylem adımını açıklayan metin gösterilir.
    search_error = st.session_state.pop("last_live_search_error", "Ayrıntı yok.")
    if st.session_state.get("lang") == "en":
        st.error(t("Araştırma başarısız oldu. Sorguyu ve seçilen kaynakları kontrol edip yeniden deneyin."))
    else:
        st.error(t("Araştırma iş akışı tamamlanamadı: ") + t(search_error))

# 2. Önceki veya yeni araştırma koşusunu seçme; geçmiş sayıları aynı sorguda getirir.
# Seçili run_id bütün KPI, sekme, onay ve dışa aktarma sorgularının kapsam anahtarıdır.
runs = conn.execute(
    """
    SELECT run_id, researcher_query, status, created_at, selected_sources,
           selected_category, date_range_start, date_range_end, analysis_criteria,
           campaign_context, report_share_status,
           (SELECT COUNT(*) FROM raw_product_records r
            WHERE r.run_id = research_runs.run_id) AS record_count,
           (SELECT COUNT(*) FROM analysis_reports a
            WHERE a.run_id = research_runs.run_id) AS report_count
    FROM research_runs ORDER BY created_at DESC
    """
).fetchall()

if not runs:
    # Koşu yoksa alt paneller çalıştırılmaz ve açık DB bağlantısı önceden kapatılır.
    st.info(t("Henüz bir araştırma bulunmuyor. Başlamak için bir ürün sorgusu girin."))
    conn.close()
    st.stop()

run_rows = [dict(r) for r in runs]
query_counts = {}
# Aynı sorgu birden çok kez çalıştırılmışsa seçim kutusunda sıra numarasıyla ayırt edilir.
for run in run_rows:
    query = run["researcher_query"]
    query_counts[query] = query_counts.get(query, 0) + 1

run_options = {}
query_occurrences = {}
for run in run_rows:
    query = run["researcher_query"]
    query_occurrences[query] = query_occurrences.get(query, 0) + 1
    label = query
    if query_counts[query] > 1:
        label = f"{query} #{query_occurrences[query]}"
    run_options[label] = run["run_id"]
new_live_run_id = st.session_state.pop("new_live_run_id", None)
if new_live_run_id:
    new_live_label = next(
        (label for label, run_id in run_options.items() if run_id == new_live_run_id),
        None,
    )
    if new_live_label:
        st.session_state["selected_research_run_label"] = new_live_label
selected_label = st.selectbox(
    t("İncelenecek Araştırma Koşusu"),
    list(run_options.keys()),
    key="selected_research_run_label",
)
active_run_id = run_options[selected_label]
active_run = next(run for run in run_rows if run["run_id"] == active_run_id)

# Yalnızca bekleyen eski raporları yenile; analist kararı verilmiş bulgular korunur.
pending_agent_reports = conn.execute(
    """
    SELECT agent_type, generated_insight
    FROM analysis_reports
    WHERE run_id = ? AND analyst_status = 'pending'
      AND agent_type IN ('product_category', 'price_competitor', 'review_demand', 'research_rag')
    ORDER BY rowid DESC
    """,
    (active_run_id,),
).fetchall()
pending_summaries = {}
for report in pending_agent_reports:
    pending_summaries.setdefault(report["agent_type"], report["generated_insight"])

# Eski özet biçimlerini, yalnızca hâlâ bekleyen raporlar için güncel ajan çıktısıyla tamamlar.
# Onaylanmış/düzenlenmiş/reddedilmiş raporlara dokunulmaz; analist karar geçmişi korunur.
if (
    "product_category" in pending_summaries
    and "Öne çıkan kayıtlar:" not in pending_summaries["product_category"]
):
    run_product_category_agent(conn, active_run_id)
if (
    "price_competitor" in pending_summaries
    and "Fiyat kayıtları:" not in pending_summaries["price_competitor"]
    and "Fiyat bilgisi bu sonuçlarda yer almıyor." not in pending_summaries["price_competitor"]
):
    run_price_competitor_agent(conn, active_run_id)
if (
    "review_demand" in pending_summaries
    and "Öne çıkan yorumlar:" not in pending_summaries["review_demand"]
    and "yorum bulunamadı" not in pending_summaries["review_demand"].lower()
):
    run_review_demand_rag_agent(conn, active_run_id)

# Seçili koşu kapsamını üstte okunabilir biçimde göstermek için kaynak JSON listesini açar.
selected_sources_summary = active_run["selected_sources"] or t("Kaynak belirtilmemiş")
try:
    parsed_selected_sources = json.loads(selected_sources_summary)
    if isinstance(parsed_selected_sources, list):
        selected_sources_summary = ", ".join(str(source) for source in parsed_selected_sources)
except (TypeError, json.JSONDecodeError):
    pass

with st.container(border=True):
    summary_columns = st.columns([2.2, 1, 1.4, 1, 1])
    summary_columns[0].markdown(f"**{active_run['researcher_query']}**")
    summary_columns[0].caption(
        t("Kaynaklar · {sources}", sources=selected_sources_summary)
    )
    run_status_labels = {
        "completed": t("Tamamlandı"),
        "running": t("Çalışıyor"),
        "failed": t("Başarısız"),
    }
    summary_columns[1].caption(t("Koşu durumu"))
    with summary_columns[1]:
        _render_status_badge(
            run_status_labels.get(
                active_run["status"],
                t(active_run["status"]),
            ),
            active_run["status"],
        )
    summary_columns[2].markdown(
        t(
            "**Dönem**  \n{start} — {end}",
            start=active_run["date_range_start"] or t("Başlangıç yok"),
            end=active_run["date_range_end"] or t("Bitiş yok"),
        )
    )
    summary_columns[3].markdown(
        t(
            "**Kategori**  \n{category}",
            category=active_run["selected_category"] or t("Tümü"),
        )
    )
    summary_columns[4].caption(t("Rapor görünürlüğü"))
    with summary_columns[4]:
        share_label = (
            t("Paylaşım onaylı")
            if active_run["report_share_status"] == "approved_for_sharing"
            else t("Özel")
        )
        _render_status_badge(
            share_label,
            active_run["report_share_status"] or "private",
        )

# Temel tamlık, eşleşme, fiyat ve kanıt KPI'ları aynı koşu kapsamından hesaplanır.
# UI metrikleri backend evaluate_run sonucunu biçimlendirir; oran hesabını yeniden yapmaz.
metrics = evaluate_run(conn, active_run_id)
if metrics.get("historical_fallback_records"):
    st.warning(
        t(
            "{count} kayıt aynı sorgunun önceki koşusundan veritabanı yedeği olarak alındı. Kaynak URL/tarihleri korundu ve ürün eşleşmeleri yeniden insan incelemesine bırakıldı.",
            count=metrics["historical_fallback_records"],
        )
    )
if metrics.get("date_scope_fallback"):
    st.warning(
        t(
            "Seçili tarih aralığında kayıt bulunmadı. Mevcut koşu verileri gerçek fetched_at zamanları korunarak yedek gösteriliyor; bu veriler seçili tarih aralığının geçmiş gözlemi olarak yorumlanmamalıdır."
        )
    )
elif active_run["record_count"] == 0:
    st.warning(
        t(
            "İş akışı tamamlandı ancak bu koşuda ürün kaydı bulunmuyor. Canlı arama hata/sonuç bilgileri loglandı; örnek fiyat veya puan eklenmedi."
        )
    )
m1, m2, m3, m4, m5 = st.columns(5)
m1.metric(
    t("Veri alanı tamlığı"),
    f"{metrics.get('field_completeness_rate', 0):.0%}",
    help=t("Başlık, marka, model, kategori, fiyat ve stok alanlarının doluluk oranı."),
)
m2.metric(
    t("Ürün eşleşme onayı"),
    f"{metrics.get('matching_approval_rate', 0):.0%}",
    help=t("Otomatik veya analist onaylı, yinelenmeyen kayıtların uygun kayıtlar içindeki oranı."),
)
m3.metric(
    t("Analist doğruluğu"),
    f"{metrics.get('analyst_confirmed_match_accuracy', 0):.0%}",
    help=t("Analistçe onaylanan kayıt / (onaylanan + reddedilen). Henüz karar yoksa 0 gösterilir."),
)
m4.metric(
    t("Fiyat değişimi yakalama"),
    f"{metrics.get('price_change_capture_rate', 0):.0%}",
    help=t("Aynı ürün ve kaynakta birden çok tarihte fiyatı olan grupların gözlenen gruplara oranı."),
)
m5.metric(t("Toplam kayıt"), metrics.get("total_records", 0))
st.caption(
    t(
        "Fiyat değişimi görülen ürün grupları: {changed} / {observed} · Kanıtlı rapor oranı: {evidence:.0%} · İnceleme tamamlanma oranı: {review:.0%} · Yetersiz kanıtlı yorum raporu: {insufficient}",
        changed=metrics.get("price_change_groups", 0),
        observed=metrics.get("price_observation_groups", 0),
        evidence=metrics.get("evidence_backed_report_rate", 0),
        review=metrics.get("workflow_review_rate", 0),
        insufficient=metrics.get("insufficient_review_reports", 0),
    )
)

st.divider()
tab1, tab2, tab3, tab4, tab5 = st.tabs([
    t("Genel Bakış & Sıralamalar"),
    t("İnsan Onayı"),
    t("Kaynak Kanıtları"),
    t("Geçmiş Koşular"),
    t("Raporlar"),
])

with tab1:
    # Aynı koşudaki tüm kaynak gözlemlerini ortak fiyat ve puan havuzunda sıralar.
    rankings = rank_research_records(conn, active_run_id) or {}
    price_candidates = rankings.get("price_rankings", [])
    quality_candidates = rankings.get("quality_rankings", [])
    value_candidates = rankings.get("value_rankings", [])
    available_sources = sorted(
        {
            str(item.get("source_name"))
            for item in [*price_candidates, *quality_candidates, *value_candidates]
            if item.get("source_name")
        },
        key=str.casefold,
    )
    with st.container(border=True):
        st.markdown(f"**{t('Sonuç filtreleri')}**")
        st.caption(
            t(
                "Filtreler mevcut sıralama görünümünü değiştirir; arama ve kaynak toplama kapsamını değiştirmez. Üst fiyat sınırında 0, sınır yok demektir."
            )
        )
        filter_columns = st.columns(4)
        minimum_price = filter_columns[0].number_input(
            t("En düşük fiyat"),
            min_value=0.0,
            value=0.0,
            step=50.0,
            key=f"ranking_min_price_{active_run_id}",
        )
        maximum_price = filter_columns[1].number_input(
            t("En yüksek fiyat"),
            min_value=0.0,
            value=0.0,
            step=50.0,
            key=f"ranking_max_price_{active_run_id}",
        )
        minimum_rating = filter_columns[2].slider(
            t("Minimum puan"),
            min_value=0.0,
            max_value=5.0,
            value=0.0,
            step=0.1,
            key=f"ranking_min_rating_{active_run_id}",
        )
        selected_sellers = filter_columns[3].multiselect(
            t("Kaynak / satıcı"),
            options=available_sources,
            key=f"ranking_sources_{active_run_id}",
        )
    filters_valid = maximum_price == 0 or maximum_price >= minimum_price
    if not filters_valid:
        st.warning(t("En yüksek fiyat, en düşük fiyattan az olamaz."))
        price_rows = []
        quality_rows = []
        value_rows = []
    else:
        price_rows = _filter_rankings(
            price_candidates,
            minimum_price=minimum_price,
            maximum_price=maximum_price,
            minimum_rating=minimum_rating,
            selected_sources=selected_sellers,
        )
        quality_rows = _filter_rankings(
            quality_candidates,
            minimum_price=minimum_price,
            maximum_price=maximum_price,
            minimum_rating=minimum_rating,
            selected_sources=selected_sellers,
            rating_table=True,
        )
        value_rows = _filter_rankings(
            value_candidates,
            minimum_price=minimum_price,
            maximum_price=maximum_price,
            minimum_rating=minimum_rating,
            selected_sources=selected_sellers,
        )
    export_filters = {
        "minimum_price": minimum_price,
        "maximum_price": maximum_price or None,
        "minimum_rating": minimum_rating,
        "sources": selected_sellers,
    }
    review_status_labels = {
        "auto_approved": t("Otomatik eşleşme onayı"),
        "analyst_approved": t("Analist onayı"),
        "needs_review": t("İnceleme bekliyor"),
        "analyst_rejected": t("Reddedildi"),
    }
    with st.container(border=True):
        st.subheader(t("Ortak İlk 10 sıralaması"))
        if rankings.get("date_scope_fallback"):
            st.caption(
                t(
                    "Seçili aralıkta gözlem bulunmadığından aynı koşunun kayıtları yedek gösteriliyor. Tarih sütunu gerçek fetched_at zamanıdır; inceleme bekleyen satırlar geçici gözlemdir."
                )
            )
        else:
            st.caption(
                t(
                    "Tarih, kaydın fetched_at gözlem zamanıdır; seçili koşunun tarih aralığı uygulanır. İnceleme bekleyen satırlar geçici gözlem olarak gösterilir."
                )
            )
        history = rankings.get("historical_comparison")
        history_columns = st.columns(3)
        if isinstance(history, dict):
            change = history.get("average_price_change_percent")
            lowest_difference = history.get("lowest_price_difference")
            currency = history.get("currency") or "TRY"
            history_columns[0].metric(
                t("Ortalama fiyat değişimi"),
                f"{change:+.2f}%" if isinstance(change, (int, float)) else t("Yok"),
            )
            history_columns[1].metric(
                t("En düşük fiyat farkı"),
                (
                    f"{lowest_difference:+.2f} {currency}"
                    if isinstance(lowest_difference, (int, float))
                    else t("Yok")
                ),
            )
            seller_changes = []
            added_sources = history.get("added_sources")
            removed_sources = history.get("removed_sources")
            if not isinstance(added_sources, list):
                added_sources = []
            if not isinstance(removed_sources, list):
                removed_sources = []
            if added_sources:
                seller_changes.append(
                    t("Yeni: ") + ", ".join(str(source) for source in added_sources)
                )
            if removed_sources:
                seller_changes.append(
                    t("Artık görünmeyen: ")
                    + ", ".join(str(source) for source in removed_sources)
                )
            history_columns[2].markdown(f"**{t('Kaynak değişimi')}**")
            history_columns[2].caption(
                "; ".join(seller_changes)
                if seller_changes
                else t("Belirgin değişiklik yok")
            )
        else:
            history_columns[0].caption(
                t("Bu sorgu için önceki tamamlanmış koşu bulunamadı.")
            )
        if value_rows:
            best_value = max(
                value_rows,
                key=lambda item: float(item.get("deger_skoru") or 0),
            )
            st.metric(
                t("En yüksek değer skoru"),
                f"{float(best_value.get('deger_skoru') or 0):.1f} / 100",
                help=best_value.get("raw_title") or t("Ürün adı yok"),
            )
        price_column, quality_column = st.columns(2)
        with price_column:
            st.markdown(f"**{t('Fiyat · en ucuzdan en pahalıya')}**")
            if price_rows:
                # Sütun etiketleri de aynı çeviri anahtarlarından üretilir;
                # böylece görünen tablo ve Streamlit sütun yapılandırması eşleşir.
                price_table = [
                    {
                        t("Sıra"): item["rank"],
                        t("Ürün adı"): item["raw_title"],
                        t("Fiyat"): item["price"],
                        t("Para birimi"): item["currency"],
                        t("Değer skoru"): item.get("deger_skoru"),
                        t("Kaynak Site"): item["source_name"],
                        t("Tarih"): _format_timestamp(item["fetched_at"]),
                        t("Kaynak bağlantısı"): item["source_url"],
                    }
                    for item in price_rows
                ]
                st.dataframe(
                    price_table,
                    hide_index=True,
                    width="stretch",
                    column_config={
                        t("Sıra"): st.column_config.NumberColumn(t("Sıra"), format="%d"),
                        t("Fiyat"): st.column_config.NumberColumn(t("Fiyat"), format="%.2f"),
                        t("Değer skoru"): st.column_config.NumberColumn(
                            t("Değer skoru"), format="%.1f"
                        ),
                        t("Kaynak bağlantısı"): st.column_config.LinkColumn(
                            t("Kaynak bağlantısı"), display_text=t("Aç")
                        ),
                    },
                )
            else:
                _render_empty_state(
                    t("Fiyat sıralaması için veri yok"),
                    (
                        t("Mevcut koşu kayıtlarında sıralanabilir geçerli fiyat yok.")
                        if rankings.get("date_scope_fallback")
                        else t("Seçili tarih aralığında sıralanabilir geçerli fiyat gözlemi bulunamadı.")
                    ),
                )

        with quality_column:
            st.markdown(f"**{t('Kalite / puan · en yüksekten en düşüğe')}**")
            if quality_rows:
                quality_table = [
                    {
                        t("Sıra"): item["rank"],
                        t("Ürün adı"): item["raw_title"],
                        t("Puan / kalite"): item.get("quality_score"),
                        t("Değer skoru"): item.get("deger_skoru"),
                        t("Kaynak Site"): item["source_name"],
                        t("Tarih"): _format_timestamp(item["fetched_at"]),
                        t("Kaynak bağlantısı"): item["source_url"],
                    }
                    for item in quality_rows
                ]
                st.dataframe(
                    quality_table,
                    hide_index=True,
                    width="stretch",
                    column_config={
                        t("Sıra"): st.column_config.NumberColumn(t("Sıra"), format="%d"),
                        t("Puan / kalite"): st.column_config.NumberColumn(
                            t("Puan / kalite"), format="%.1f"
                        ),
                        t("Değer skoru"): st.column_config.NumberColumn(
                            t("Değer skoru"), format="%.1f"
                        ),
                        t("Kaynak bağlantısı"): st.column_config.LinkColumn(
                            t("Kaynak bağlantısı"), display_text=t("Aç")
                        ),
                    },
                )
            else:
                _render_empty_state(
                    t("Puan sıralaması için veri yok"),
                    t("Kayıtlarda doğrulanabilir ürün puanı/kalite değeri bulunmuyor; puan uydurulmaz."),
                )

        with st.expander(t("Değer skoruna göre öne çıkan ürünler"), expanded=False):
            if value_rows:
                st.dataframe(
                    [
                        {
                            t("Sıra"): item.get("rank"),
                            t("Ürün adı"): item.get("raw_title") or t("Ürün adı yok"),
                            t("Değer skoru"): item.get("deger_skoru"),
                            t("Fiyat avantajı"): item.get("price_advantage_score"),
                            t("Puan"): item.get("rating_score"),
                            t("Veri güveni"): item.get("data_confidence_score"),
                            t("Alternatif kaynaklar"): " · ".join(
                                str(source)
                                for source in item.get("alternative_sources", [])
                            ),
                        }
                        for item in value_rows
                    ],
                    hide_index=True,
                    width="stretch",
                    column_config={
                        t("Değer skoru"): st.column_config.NumberColumn(
                            t("Değer skoru"), format="%.1f / 100"
                        ),
                        t("Fiyat avantajı"): st.column_config.NumberColumn(
                            t("Fiyat avantajı"), format="%.1f / 100"
                        ),
                        t("Puan"): st.column_config.NumberColumn(t("Puan"), format="%.1f / 5"),
                        t("Veri güveni"): st.column_config.NumberColumn(
                            t("Veri güveni"), format="%.0f / 100"
                        ),
                    },
                )
            else:
                _render_empty_state(
                    t("Değer skoru hesaplanamadı"),
                    t("Filtrelere uyan fiyat veya puan verisi bulunmuyor."),
                )

        with st.expander(
            t("Fiyatı ve puanı eksik kayıtlar"),
            expanded=False,
        ):
            issue_rows = {}
            for item in rankings.get("excluded_records", []):
                issue_rows[item["record_id"]] = {
                    t("Ürün adı"): item["raw_title"] or t("Ürün adı yok"),
                    t("Kaynak Site"): item["source_name"],
                    t("Tarih"): _format_timestamp(item["fetched_at"]),
                    t("Veri türü"): (
                        t("Önceki koşu yedeği")
                        if item.get("is_database_fallback")
                        else t("Mevcut koşu kaydı")
                    ),
                    t("Kaynak bağlantısı"): item["source_url"],
                    t("İnceleme durumu"): review_status_labels.get(
                        item["review_status"],
                        t(item.get("review_status") or "unknown"),
                    ),
                    t("Durum / neden"): " · ".join(
                        t(reason.strip())
                        for reason in str(item.get("exclusion_reasons") or "").split(" · ")
                        if reason.strip()
                    ),
                }
            if issue_rows:
                st.dataframe(
                    list(issue_rows.values()),
                    hide_index=True,
                    width="stretch",
                    column_config={
                        t("Kaynak bağlantısı"): st.column_config.LinkColumn(
                            t("Kaynak bağlantısı"), display_text=t("Aç")
                        ),
                    },
                )
            else:
                st.success(t("Hem fiyatı hem puanı eksik kayıt bulunmuyor."))

with tab2:
    # Bekleyen ürün eşleşmeleri güven skoru düşük olandan başlayarak insan kararına açılır.
    # Otomatik eşleşme eşiğinin altındaki veya kalite işaretli ürünler burada analist onayı bekler.
    st.subheader(t("Ürün eşleşme incelemesi"))
    pending_recs = conn.execute(
        """
        SELECT record_id, source_name, source_url, raw_title, raw_brand, raw_model,
               raw_variant, raw_category,
               price, currency, rating_avg, review_count, match_confidence,
               review_status, fetched_at, data_quality_flags,
               missing_duplicate_flag
        FROM raw_product_records
        WHERE run_id = ? AND review_status = 'needs_review'
        ORDER BY match_confidence IS NULL, match_confidence ASC, fetched_at DESC
        """,
        (active_run_id,),
    ).fetchall()

    if not pending_recs:
        st.success(t("Bu araştırmada inceleme bekleyen ürün kaydı bulunmuyor."))
    else:
        st.caption(
            t(
                "{count} kayıt inceleme bekliyor. En düşük eşleşme güvenli kayıtlar listenin başında gösterilir.",
                count=len(pending_recs),
            )
        )
        for rec in pending_recs:
            with st.container(border=True):
                st.subheader(rec["raw_title"])
                _render_status_badge(t("İnceleme bekliyor"), "needs_review")
                st.info(_approval_reason(dict(rec)))
                price_text = (
                    f"{rec['price']:.2f} {rec['currency'] or 'TRY'}"
                    if rec["price"] is not None
                    else t("Fiyat bilgisi yok")
                )
                st.write(
                    t(
                        "**Kaynak:** {source} · **Fiyat:** {price} · **Eklenme:** {added}",
                        source=rec["source_name"],
                        price=price_text,
                        added=_format_timestamp(rec["fetched_at"]),
                    )
                )
                st.caption(
                    t(
                        "Marka: {brand} · Model: {model} · Varyant: {variant} · Kategori: {category}",
                        brand=rec["raw_brand"] or t("bilinmiyor"),
                        model=rec["raw_model"] or t("bilinmiyor"),
                        variant=rec["raw_variant"] or t("belirtilmemiş"),
                        category=rec["raw_category"] or t("belirtilmemiş"),
                    )
                )
                if rec["rating_avg"] is not None or rec["review_count"] is not None:
                    st.caption(
                        t(
                            "Puan: {rating} · Yorum sayısı: {count}",
                            rating=rec["rating_avg"] if rec["rating_avg"] is not None else t("yok"),
                            count=rec["review_count"] if rec["review_count"] is not None else t("yok"),
                        )
                    )
                if rec["match_confidence"] is not None:
                    st.write(
                        t(
                            "**Eşleşme güveni:** {confidence}",
                            confidence=f"{rec['match_confidence']:.0%}",
                        )
                    )
                if rec["source_url"]:
                    st.link_button(t("Ürün bağlantısını aç"), rec["source_url"])
                st.caption(
                    t(
                        "Onayla: ürün ve kaynak bilgileri doğruysa eşleşmeyi kabul eder. Reddet: bu kaydın yanlış ürünle eşleştiğini belirtir."
                    )
                )

                # Analist notu, onay/reddet kararıyla birlikte backend'e kaydedilir.
                # Karar güncellemesi sonrası rerun listeyi DB'deki yeni durumla yeniden çizer.
                analyst_note = st.text_input(
                    t("Analist Notu"),
                    key=f"record_note_{rec['record_id']}",
                )
                col_a, col_b = st.columns(2)
                if col_a.button(t("Kaydı Onayla"), key=f"app_rec_{rec['record_id']}"):
                    review_product_record(
                        conn,
                        rec["record_id"],
                        "analyst_approved",
                        analyst_note or None,
                    )
                    st.rerun()
                if col_b.button(t("Kaydı Reddet"), key=f"rej_rec_{rec['record_id']}"):
                    review_product_record(
                        conn,
                        rec["record_id"],
                        "analyst_rejected",
                        analyst_note or None,
                    )
                    st.rerun()

with tab5:
    # Rapor taslakları ve karşılaştırma özetleri, kayıt incelemesinden ayrı rapor alanında sunulur.
    # Kanıtı yetersiz taslak da gizlenmez; uyarı ve onay kontrolü analistin kararına görünür kalır.
    st.subheader(t("Rapor taslakları ve karşılaştırma özetleri"))
    reports = conn.execute(
        """
        SELECT report_id, agent_type, generated_insight, evidence_refs,
               analyst_status, analyst_notes, reviewed_at, evidence_status, evidence_notes
        FROM analysis_reports
        WHERE run_id = ?
          AND agent_type IN ('product_category', 'price_competitor', 'review_demand', 'research_rag')
        ORDER BY rowid DESC
        """,
        (active_run_id,),
    ).fetchall()

    if not reports:
        _render_empty_state(
            t("İncelenecek rapor yok"),
            t("Bu araştırma koşusu için henüz uzman ajan raporu oluşturulmamış."),
        )
    review_reports = [rep for rep in reports if rep["agent_type"] == "review_demand"]
    other_reports = [rep for rep in reports if rep["agent_type"] != "review_demand"]

    # Rapor metni düzenlenebilir; her karar ayrı backend fonksiyonuyla iz kaydına dönüşür.
    # Edited seçeneği yalnızca bu durumda textarea içeriğini kaydeder; normal onay özgün metni korur.
    for rep in other_reports:
        with st.container(border=True):
            report_type_label = REPORT_TYPE_LABELS.get(
                rep["agent_type"], "research_analysis"
            )
            status_label = ANALYST_STATUS_LABELS.get(
                rep["analyst_status"], "status_updating"
            )
            st.subheader(t(report_type_label))
            _render_status_badge(t(status_label), rep["analyst_status"])
            edited_insight = st.text_area(
                t("Rapor taslağı"),
                value=rep["generated_insight"],
                key=f"insight_{rep['report_id']}",
            )

            try:
                parsed_refs = json.loads(rep["evidence_refs"] or "[]")
            except (json.JSONDecodeError, TypeError):
                parsed_refs = []
            evidence_count = len(parsed_refs) if isinstance(parsed_refs, list) else 0
            if rep["evidence_status"] == "insufficient":
                _render_status_badge(t("Kanıt yetersiz"), "insufficient")
                st.warning(
                    t("Kanıt yetersiz: ")
                    + (
                        rep["evidence_notes"]
                        or t("Analist doğrulaması gereklidir.")
                    )
                )
            if evidence_count:
                st.caption(
                    t("Bu analiz {count} kanıt kaydına dayanıyor.", count=evidence_count)
                )
            elif (
                rep["agent_type"] == "price_competitor"
                and "Toplanan kayıtlar:" in rep["generated_insight"]
            ):
                st.caption(t("Listelenen ürün kayıtlarında fiyat bilgisi bulunmuyor."))
            if not evidence_count:
                st.caption(t("Bu analiz için kaynak kaydı bulunmuyor."))
            if rep["evidence_status"] == "insufficient":
                st.info(
                    t(
                        "Onay gerekçesi: kanıt sayısı/yeterliliği sınırlı; bulguları onaylamadan önce kaynakları ayrıca doğrulayın."
                    )
                )
            elif evidence_count:
                st.info(
                    t(
                        "Onay gerekçesi: rapora {count} kaynak kaydı bağlı; bulguların bu kaynaklarla tutarlılığını kontrol edin.",
                        count=evidence_count,
                    )
                )
            else:
                st.info(
                    t(
                        "Onay gerekçesi: rapora kaynak kaydı bağlı değil; metni doğrulamadan onaylamayın."
                    )
                )
            if isinstance(parsed_refs, list):
                for evidence_index, evidence in enumerate(parsed_refs):
                    if not isinstance(evidence, dict):
                        continue
                    source_url = evidence.get("source_url")
                    source_date = evidence.get("fetched_at") or evidence.get("review_date")
                    if source_url:
                        st.link_button(
                            t(
                                "Kanıt kaynağı · {date}",
                                date=source_date or t("tarih yok"),
                            ),
                            source_url,
                            key=f"evidence_{rep['report_id']}_{evidence_index}",
                        )
                    if evidence.get("review_text"):
                        st.caption(
                            t("Yorum kanıtı: ")
                            + evidence["review_text"][:300]
                        )

            note_val = st.text_input(
                t("Analist Notu"),
                value=rep["analyst_notes"] or "",
                key=f"note_{rep['report_id']}",
            )
            st.caption(
                t(
                    "Onayla özgün taslağı kabul eder; düzenlenmiş onay metin alanını kaydeder; reddet bulguyu onaylı raporlardan çıkarır."
                )
            )
            c1, c2, c3 = st.columns(3)
            if c1.button(t("Onayla"), key=f"ok_{rep['report_id']}"):
                review_analysis_report(conn, rep["report_id"], "approved", note_val or None)
                st.rerun()
            if c2.button(t("Düzenlenmiş Olarak Onayla"), key=f"ed_{rep['report_id']}"):
                review_analysis_report(
                    conn,
                    rep["report_id"],
                    "edited",
                    note_val or None,
                    edited_insight,
                )
                st.rerun()
            if c3.button(t("Reddet"), key=f"no_{rep['report_id']}"):
                review_analysis_report(conn, rep["report_id"], "rejected", note_val or None)
                st.rerun()

    # Yorum raporlarının birden çok sürümü birlikte gösterilir ve karar hepsine uygulanır.
    # Kaynak URL/tarih ve örnek yorumlar ayrı gösterilerek özetin kanıt zinciri denetlenebilir kalır.
    if review_reports:
        latest_review = review_reports[0]
        review_insight = _format_insight(latest_review["generated_insight"])
        for marker in ("Öne çıkan yorumlar:", "Öne çıkan kanıt alıntıları"):
            translated_marker = t(marker)
            if translated_marker in review_insight or marker in review_insight:
                marker_to_remove = (
                    translated_marker if translated_marker in review_insight else marker
                )
                review_insight = review_insight.split(marker_to_remove, 1)[0].rstrip()
        review_evidence = retrieve_evidence_reviews(conn, active_run_id)
        quote_lines = [
            f"- [{item['source_name']}]: \"{item['review_text']}\""
            for item in review_evidence[:3]
        ]
        if quote_lines:
            review_insight += "\n\n" + t("Öne çıkan yorumlar") + ":\n" + "\n".join(quote_lines)

        review_statuses = {rep["analyst_status"] for rep in review_reports}
        if len(review_statuses) == 1:
            status_label = ANALYST_STATUS_LABELS.get(
                latest_review["analyst_status"], "status_updating"
            )
        elif "pending" in review_statuses:
            status_label = t(ANALYST_STATUS_LABELS["pending"])
        else:
            status_label = t("Birleşik inceleme")

        review_notes = [rep["analyst_notes"] for rep in review_reports if rep["analyst_notes"]]
        with st.container(border=True):
            st.subheader(t(REPORT_TYPE_LABELS["review_demand"]))
            review_badge_status = (
                "pending"
                if "pending" in review_statuses
                else latest_review["analyst_status"]
            )
            _render_status_badge(t(status_label), review_badge_status)
            edited_review_insight = st.text_area(
                t("Yorum raporu taslağı"),
                value=review_insight,
                key=f"review_insight_{active_run_id}",
            )
            evidence_count = len(review_evidence)
            if evidence_count:
                st.caption(
                    t("Bu analiz {count} kanıt kaydına dayanıyor.", count=evidence_count)
                )
            if latest_review["evidence_status"] == "insufficient":
                _render_status_badge(t("Kanıt yetersiz"), "insufficient")
                st.warning(
                    t(
                        "Yorum özeti için kanıt yetersiz; yayımlanmadan önce analist değerlendirmesi gerekir. "
                    )
                    + (latest_review["evidence_notes"] or "")
                )
                st.info(
                    t(
                        "Onay gerekçesi: yorum kanıtı sınırlı; alıntıları ve özetin kanıtla uyumunu özellikle doğrulayın."
                    )
                )
            elif not evidence_count:
                st.caption(t("Bu analiz için kaynak kaydı bulunmuyor."))
                st.info(
                    t(
                        "Onay gerekçesi: iliştirilmiş yorum kaynağı yok; özeti doğrulamadan onaylamayın."
                    )
                )
            else:
                st.info(
                    t(
                        "Onay gerekçesi: {count} yorum kaydı iliştirilmiş; alıntıların özeti desteklediğini kontrol edin.",
                        count=evidence_count,
                    )
                )
            for evidence_index, evidence in enumerate(review_evidence):
                st.link_button(
                    t(
                        "Yorum kaynağı · {date}",
                        date=evidence.get("review_date") or t("tarih yok"),
                    ),
                    evidence["source_url"],
                    key=f"review_source_{active_run_id}_{evidence_index}",
                )

            note_val = st.text_input(
                t("Analist Notu"),
                value=review_notes[0] if review_notes else "",
                key=f"review_note_{active_run_id}",
            )
            st.caption(
                t(
                    "Onayla özgün özeti kabul eder; düzenlenmiş onay metni kaydeder; reddet bu rapor sürümlerini onaylı çıktılardan çıkarır."
                )
            )
            c1, c2, c3 = st.columns(3)
            if c1.button(t("Onayla"), key=f"review_ok_{active_run_id}"):
                for rep in review_reports:
                    review_analysis_report(conn, rep["report_id"], "approved", note_val or None)
                st.rerun()
            if c2.button(t("Düzenlenmiş Olarak Onayla"), key=f"review_ed_{active_run_id}"):
                for rep in review_reports:
                    review_analysis_report(
                        conn,
                        rep["report_id"],
                        "edited",
                        note_val or None,
                        edited_review_insight,
                    )
                st.rerun()
            if c3.button(t("Reddet"), key=f"review_no_{active_run_id}"):
                for rep in review_reports:
                    review_analysis_report(conn, rep["report_id"], "rejected", note_val or None)
                st.rerun()

    with st.container(border=True):
        st.subheader(t("Araştırma görünümünü indir"))
        st.caption(
            t(
                "Özet, kapsam/ölçütler, uygulanan filtreler, sonuç tabloları ve rapor özetleri seçtiğiniz biçimde indirilir."
            )
        )
        export_reports = [dict(report) for report in reports]
        export_buttons = st.columns(3)
        for column, export_format, extension, label in zip(
            export_buttons,
            ("json", "csv", "markdown"),
            ("json", "csv", "md"),
            (t("JSON"), t("CSV"), t("Markdown")),
        ):
            export_content, export_mime = _build_export_content(
                export_format,
                run=active_run,
                rankings=rankings,
                price_rows=price_rows,
                quality_rows=quality_rows,
                value_rows=value_rows,
                filters=export_filters,
                reports=export_reports,
            )
            column.download_button(
                t("{label} indir", label=label),
                data=export_content,
                file_name=f"{t('araştırma_özeti')}.{extension}",
                mime=export_mime,
                key=f"research_export_{active_run_id}_{export_format}",
            )

with tab5:
    with st.container(border=True):
        # Paylaşım durumu yalnızca onay kapısını yönetir; dışa aktarma/indirme ayrı kullanıcı eylemidir.
        st.subheader(t("Rapor paylaşım onayı"))
        run_share_status = conn.execute(
            "SELECT report_share_status FROM research_runs WHERE run_id = ?",
            (active_run_id,),
        ).fetchone()["report_share_status"]
        share_label = (
            t("Paylaşım için onaylandı")
            if run_share_status == "approved_for_sharing"
            else t("Özel · onay bekliyor")
        )
        _render_status_badge(share_label, run_share_status or "private")
        st.caption(
            t(
                "Paylaşım onayı için bekleyen rapor ve ürün incelemeleri tamamlanmalıdır. Onay, dışa aktarma işlemini otomatik yayımlamaz."
            )
        )
        share_note = st.text_input(
            t("Paylaşım / yayın notu"),
            key=f"share_note_{active_run_id}",
        )
        share_column, private_column = st.columns(2)
        if share_column.button(
            t("Raporu Paylaşım İçin Onayla"),
            key=f"share_approve_{active_run_id}",
        ):
            try:
                set_report_share_status(
                    conn,
                    active_run_id,
                    "approved_for_sharing",
                    share_note or None,
                )
                st.success(t("Rapor paylaşım için onaylandı. Dışa aktarma ayrıca yapılabilir."))
                st.rerun()
            except ValueError as exc:
                # Tanınan onay hataları çevrilir; bilinmeyen hata İngilizce ekranda
                # teknik/Türkçe metin sızdırmak yerine yönlendirme mesajına düşer.
                error_message = t(str(exc))
                if (
                    st.session_state.get("lang") == "en"
                    and error_message == str(exc)
                ):
                    error_message = t(
                        "Rapor paylaşım onayı tamamlanamadı. Bekleyen ürün ve rapor incelemelerini kontrol edin."
                    )
                st.error(error_message)
        if private_column.button(
            t("Paylaşım Onayını Kaldır"),
            key=f"share_revoke_{active_run_id}",
        ):
            set_report_share_status(
                conn,
                active_run_id,
                "private",
                share_note or None,
            )
            st.rerun()

with tab3:
    # Rapor metinlerini ve her URL/tarih/yorum referansını salt okunur izleme görünümünde sunar.
    # Bu sekme kanıtları görüntüler; rapor durumuna veya kaynak kayıtlarına yazma yapmaz.
    st.subheader(t("Kaynaklı rapor ve kanıtlar"))
    if not reports:
        _render_empty_state(
            t("İzlenecek ajan çıktısı yok"),
            t("Raporlar ve RAG kaynakları iş akışı tamamlandığında burada listelenir."),
        )
    for rep in reports:
        report_type_label = REPORT_TYPE_LABELS.get(
            rep["agent_type"], "research_analysis"
        )
        status_label = ANALYST_STATUS_LABELS.get(
            rep["analyst_status"], "status_updating"
        )
        with st.container(border=True):
            st.markdown(f"**{t(report_type_label)}**")
            _render_status_badge(t(status_label), rep["analyst_status"])
            st.write(_format_insight(rep["generated_insight"]))
            if rep["evidence_status"] == "insufficient":
                _render_status_badge(t("Kanıt yetersiz"), "insufficient")
                st.warning(
                    t("Kanıt yetersiz: ")
                    + (
                        rep["evidence_notes"]
                        or t("Analist doğrulaması gereklidir.")
                    )
                )
            try:
                report_evidence = json.loads(rep["evidence_refs"] or "[]")
            except (TypeError, json.JSONDecodeError):
                report_evidence = []
                st.warning(t("Bu raporun kanıt listesi okunamadı."))
            if not isinstance(report_evidence, list) or not report_evidence:
                st.caption(t("Rapora bağlanmış kaynak kaydı yok."))
                continue
            for evidence_index, evidence in enumerate(report_evidence):
                if not isinstance(evidence, dict):
                    continue
                source_date = (
                    evidence.get("fetched_at")
                    or evidence.get("review_date")
                    or t("Tarih yok")
                )
                source_name = evidence.get("source_name") or t("Kaynak")
                source_url = evidence.get("source_url")
                st.markdown(f"**{source_name}** · {source_date}")
                if source_url:
                    st.link_button(
                        t("Kaynağı aç"),
                        source_url,
                        key=f"monitor_evidence_{rep['report_id']}_{evidence_index}",
                    )
                if evidence.get("review_text"):
                    st.caption(
                        t("Yorum kanıtı: ") + evidence["review_text"][:500]
                    )

with tab4:
    # Geçmiş koşuların sayıları ve paylaşım durumu bu salt okunur alanda listelenir.
    # Yeni koşu seçimi yukarıdaki run_id seçiminde yapılır.
    st.subheader(t("Önceki araştırma koşuları"))
    history_rows = []
    for run in run_rows:
        history_rows.append(
            {
                t("Araştırma"): run["researcher_query"],
                t("Tarih"): _format_timestamp(run["created_at"]),
                t("Durum"): t(run["status"]),
                t("Kayıt"): run["record_count"],
                t("Rapor"): run["report_count"],
                t("Paylaşım"): (
                    t("Onaylandı")
                    if run["report_share_status"] == "approved_for_sharing"
                    else t("Özel")
                ),
                t("Seçili"): "●" if run["run_id"] == active_run_id else "",
            }
        )
    st.dataframe(history_rows, hide_index=True, width="stretch")

with tab5:
    st.subheader(t("Onaylanmış rapor çıktısı"))
    approved_bundle = build_approved_report(conn, active_run_id)
    findings = approved_bundle["approved_findings"]
    approved_records = approved_bundle.get("approved_records", [])
    st.write(
        t(
            "**Onaylanmış Bulgu Sayısı:** {count}",
            count=len(findings) + len(approved_records),
        )
    )
    if not findings and not approved_records:
        _render_empty_state(
            t("Henüz onaylı çıktı yok"),
            t("İnsan onayı tamamlanan ürünler ve rapor bulguları burada yer alacak."),
        )
    for record in approved_records:
        with st.container(border=True):
            approval_label = (
                t("Otomatik eşleşme onayı")
                if record["review_status"] == "auto_approved"
                else t("Analist onayı")
            )
            st.markdown(f"**{approval_label}:** {record['raw_title']}")
            _render_status_badge(
                approval_label,
                record["review_status"],
            )
            st.write(
                t(
                    "Kaynak: {source} · Fiyat: {price} {currency} · Puan: {rating} · Yorum sayısı: {reviews} · Tarih: {date}",
                    source=record["source_name"],
                    price=record["price"] if record["price"] is not None else t("Fiyat yok"),
                    currency=record.get("currency") or "",
                    rating=record.get("rating_avg") if record.get("rating_avg") is not None else t("yok"),
                    reviews=record.get("review_count") if record.get("review_count") is not None else t("yorum sayısı yok"),
                    date=record["fetched_at"],
                )
            )
            if record["source_url"]:
                st.link_button(t("Kaynağı aç"), record["source_url"])
            if record["analyst_notes"]:
                st.caption(t("Analist Notu: ") + record["analyst_notes"])
    for finding in findings:
        with st.container(border=True):
            report_type_label = REPORT_TYPE_LABELS.get(
                finding["agent_type"], "research_analysis"
            )
            status_label = ANALYST_STATUS_LABELS.get(
                finding["analyst_status"], "status_updating"
            )
            st.markdown(f"**{t(report_type_label)}**")
            _render_status_badge(t(status_label), finding["analyst_status"])
            st.write(_format_insight(finding["generated_insight"]))
            if finding["analyst_notes"]:
                st.caption(t("Analist Notu: ") + finding["analyst_notes"])

    # Dışa aktarma biçimi tools katmanındaki mevcut JSON/CSV/Markdown üreticisine iletilir.
    # Dosya yalnızca onaylı rapor/kayıtları içerir; indirme raporu otomatik yayımlamaz.
    export_format = st.selectbox(
        t("Dışa aktarma biçimi"),
        ["markdown", "json", "csv"],
        format_func=lambda value: t(value.upper()) if value != "markdown" else t("Markdown"),
        key="report_export_format",
    )
    filename, export_content, mime_type = export_approved_report(
        conn, active_run_id, export_format
    )
    # Mevcut tools dışa aktarma imzası ve veri filtresi korunur; yalnızca bu
    # arayüz oturumunun diline göre dosya başlıkları/şema etiketleri çevrilir.
    filename, export_content = _localize_approved_export(
        filename,
        export_content,
        export_format,
    )
    st.download_button(
        t("Onaylı Raporu Dışa Aktar"),
        data=export_content,
        file_name=filename,
        mime=mime_type,
        key=f"export_{active_run_id}_{export_format}",
    )
    run_share_status = conn.execute(
        "SELECT report_share_status FROM research_runs WHERE run_id = ?",
        (active_run_id,),
    ).fetchone()["report_share_status"]
    share_label = (
        t("Paylaşım için onaylandı")
        if run_share_status == "approved_for_sharing"
        else t("Özel · onay bekliyor")
    )
    _render_status_badge(share_label, run_share_status or "private")
    st.caption(t("İndirme işlemi raporu otomatik yayımlamaz."))

conn.close()