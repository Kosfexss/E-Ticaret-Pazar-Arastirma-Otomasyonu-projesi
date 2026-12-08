"""Streamlit araştırma panosunun sekme akışını orkestre eden görünüm bileşeni."""

# Sekme çizimleri servis modüllerine delege edilir; sorgu, onay ve veri kuralları burada kopyalanmaz.
from datetime import datetime
import csv
import html
import io
import json
import re
import streamlit as st
from i18n import ANALYST_STATUS_LABELS, REPORT_TYPE_LABELS, t
from main import (
    build_approved_report, create_research_run, evaluate_run, get_conn,
    rank_research_records, review_analysis_report, review_product_record,
    retrieve_evidence_reviews, run_price_competitor_agent,
    run_product_category_agent, run_review_demand_rag_agent,
    run_workflow_step, run_research_workflow, set_report_share_status,
)
from styles import apply_styles
from tools import export_approved_report
from .formatting import (
    _approval_reason, _build_export_content, _export_row, _filter_rankings,
    _format_insight, _format_timestamp, _historical_summary,
    _localize_approved_export, _localize_export_payload,
)
from .panels import _render_empty_state, _render_status_badge

def _sync_language_choice():
    """Seçici değiştiği anda kanonik oturum dilini günceller."""
    # Streamlit callback'i yeniden çizimden önce çalıştığından başlık ve tüm
    # aşağı akış bileşenleri aynı rerun içinde yeni dil değerini okur.
    st.session_state["lang"] = st.session_state["ui_language_choice"]

# Ana çizim fonksiyonu rerun başına pano durumunu ve sekme bileşenlerini yeniden kurar.
def render_dashboard():
    """Araştırma formunu, analiz sekmelerini, onay panellerini ve indirmeleri çizer."""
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

    apply_styles(st)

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
    # Tamlık alanı placeholder/bozuk fiyatı saymaz; eşleşme onayı kullanılabilir başlık ve fiyatı şart koşar.
    m1.metric(
        t("Veri alanı tamlığı"),
        f"{metrics.get('field_completeness_rate', 0):.0%}",
        help=t("Geçerli başlık, marka, model, kategori, fiyat ve tanınan stok durumlarının doluluk oranı."),
    )
    m2.metric(
        t("Ürün eşleşme onayı"),
        f"{metrics.get('matching_approval_rate', 0):.0%}",
        help=t("Kullanılabilir ürün adı ve fiyatı bulunan, otomatik/analist onaylı kayıtların yinelenmeyen tüm kayıtlara oranı."),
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
                        "Uyarı: Seçilen tarih aralığı koşu kayıtlarının tarihleriyle uyuşmuyor; sıralamada aynı koşunun kayıtları korunuyor. Tarih sütunu gerçek fetched_at zamanıdır; inceleme bekleyen satırlar geçici gözlemdir."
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
