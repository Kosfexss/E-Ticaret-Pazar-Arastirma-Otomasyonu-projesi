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


# Üç uzman ajan türünü ve workflow'un ürettiği RAG taslağını rapor olarak etiketler.
REPORT_TYPE_LABELS = {
    "product_category": "Ürün ve kategori analizi",
    "price_competitor": "Fiyat karşılaştırması",
    "review_demand": "Müşteri yorumları ve talep",
    "research_rag": "Kaynaklı araştırma raporu taslağı",
}
ANALYST_STATUS_LABELS = {
    "pending": "İnceleme bekliyor",
    "approved": "Onaylandı",
    "edited": "Düzenlenerek onaylandı",
    "rejected": "Reddedildi",
}


# Katman: Streamlit sunum yardımcısı. Kullanıcıya gösterilecek etiket ve iç durum kodunu alır.
# Dönüş: None; güvenli kaçışla renklendirilmiş HTML rozeti üretir, backend durumunu değiştirmez.
def _render_status_badge(label, status):
    """Durum kodunu güvenli HTML rozetiyle görsel olarak sunar."""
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
    """Boş sonuç alanında başlık ve açıklama kartı gösterir."""
    st.markdown(
        '<div class="empty-state">'
        '<div class="empty-state-icon">—</div>'
        f'<div class="empty-state-title">{html.escape(title)}</div>'
        f'<div class="empty-state-message">{html.escape(message)}</div>'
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
        return "Tarih bilgisi yok"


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
        text = re.sub(rf"\b{field_name}\b", label, text, flags=re.IGNORECASE)
    return text


def _historical_summary(comparison):
    """Turn optional historical metrics into a short analyst-facing summary."""
    if not isinstance(comparison, dict):
        return "Bu sorgu ve kategori için önceki tamamlanmış koşu bulunamadı."
    currency = comparison.get("currency") or "ortak para birimi"
    try:
        change = float(comparison.get("average_price_change_percent"))
    except (TypeError, ValueError, OverflowError):
        change = None
    if change is None:
        price_summary = "Ortak ürünlerde karşılaştırılabilir fiyat yok."
    else:
        price_summary = (
            f"Ortalama fiyat değişimi %{change:+.2f} ({currency})"
        )
    try:
        lowest_difference = float(comparison.get("lowest_price_difference"))
    except (TypeError, ValueError, OverflowError):
        lowest_difference = None
    if lowest_difference is not None:
        price_summary += (
            f"; en düşük fiyat farkı {lowest_difference:+.2f} {currency}"
        )
    source_changes = []
    added = comparison.get("added_sources") or []
    removed = comparison.get("removed_sources") or []
    if not isinstance(added, list):
        added = []
    if not isinstance(removed, list):
        removed = []
    if added:
        source_changes.append("Yeni kaynaklar: " + ", ".join(added))
    if removed:
        source_changes.append("Artık görünmeyen kaynaklar: " + ", ".join(removed))
    if not source_changes:
        source_changes.append("Kaynak kümesinde belirgin değişiklik yok")
    return (
        f"Önceki koşuyla karşılaştırma: {price_summary}. "
        + "; ".join(source_changes)
        + "."
    )


def _approval_reason(record):
    """Explain why a pending product record needs a human decision."""
    confidence = record.get("match_confidence")
    reasons = []
    try:
        confidence = float(confidence) if confidence is not None else None
    except (TypeError, ValueError, OverflowError):
        confidence = None
    if confidence is None:
        reasons.append("Eşleşme güveni hesaplanamamış")
    elif confidence < 0.8:
        reasons.append(f"Eşleşme güveni düşük (%{confidence * 100:.0f})")

    flags = record.get("data_quality_flags") or []
    if isinstance(flags, str):
        try:
            flags = json.loads(flags)
        except (json.JSONDecodeError, TypeError):
            flags = []
    flag_labels = {
        "missing_title": "ürün adı eksik",
        "missing_brand": "marka bilgisi eksik",
        "missing_model": "model bilgisi eksik",
        "missing_category": "kategori bilgisi eksik",
        "missing_price": "fiyat bilgisi eksik",
        "invalid_price": "fiyat biçimi geçersiz",
        "duplicate_in_run": "benzer kayıt bulunuyor",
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
    } and "benzer kayıt bulunuyor" not in reasons:
        reasons.append("benzer kayıt bulunuyor")
    if not reasons:
        reasons.append("Kayıt otomatik onay eşiğini geçmedi; başlık ve kaynak doğrulanmalı")
    return "İnceleme nedeni: " + "; ".join(dict.fromkeys(reasons)) + "."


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
        "sıralama_türü": ranking_type,
        "sıra": item.get("rank"),
        "ürün": item.get("raw_title") or "Ürün adı yok",
        "fiyat": item.get("lowest_price", item.get("price")),
        "para_birimi": item.get("lowest_price_currency") or item.get("currency") or "TRY",
        "puan": rating,
        "değer_skoru": item.get("deger_skoru"),
        "kaynak": item.get("source_name") or "Kaynak bilgisi yok",
        "kaynak_url": item.get("source_url") or "",
        "gözlem_tarihi": item.get("fetched_at") or "",
        "alternatif_kaynaklar": ", ".join(str(source) for source in alternatives),
        "diğer_fiyatlar": "; ".join(
            f"{option.get('source_name') or 'Kaynak'}: "
            f"{option.get('price')} {option.get('currency') or 'TRY'}"
            for option in price_options
            if isinstance(option, dict)
            and option.get("record_id") != item.get("record_id")
        ),
    }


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
            "kategori": run.get("selected_category") or "Tümü",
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
                    report.get("agent_type"), "Araştırma analizi"
                ),
                "durum": ANALYST_STATUS_LABELS.get(
                    report.get("analyst_status"), "İnceleme durumu bilinmiyor"
                ),
                "özet": _format_insight(report.get("generated_insight") or ""),
            }
            for report in reports
        ],
    }
    if export_format == "json":
        return json.dumps(payload, ensure_ascii=False, indent=2), "application/json"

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
            "filtreler": json.dumps(filters, ensure_ascii=False),
            "geçmiş_karşılaştırması": _historical_summary(historical),
        }
        csv_rows = [{**summary_fields, **row} for row in rows] or [summary_fields]
        fieldnames = list(csv_rows[0]) if rows else [
            *summary_fields,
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
        ]
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(csv_rows)
        return output.getvalue(), "text/csv"

    lines = [
        f"# Araştırma Özeti: {payload['özet']['araştırma']}",
        "",
        f"- Durum: {payload['özet']['durum']}",
        f"- Kategori: {payload['özet']['kategori']}",
        f"- Kayıt sayısı: {payload['özet']['kayıt_sayısı']}",
        f"- Değer skoru önceliği: {payload['özet']['öncelik_modu']}",
        f"- Tarih aralığı: {payload['özet']['tarih_aralığı']['başlangıç'] or 'Belirtilmedi'} – "
        f"{payload['özet']['tarih_aralığı']['bitiş'] or 'Belirtilmedi'}",
        f"- Kaynaklar: {', '.join(payload['özet']['kaynaklar']) or 'Belirtilmedi'}",
        f"- Analiz ölçütleri: {payload['özet']['analiz_ölçütleri'] or 'Belirtilmedi'}",
        f"- Kampanya bağlamı: {payload['özet']['kampanya_bağlamı'] or 'Belirtilmedi'}",
        f"- Uygulanan filtreler: {json.dumps(filters, ensure_ascii=False)}",
        f"- Geçmiş karşılaştırması: {_historical_summary(historical)}",
    ]
    for section, title in (
        ("fiyat", "Fiyat sıralaması"),
        ("puan", "Puan sıralaması"),
        ("değer", "Değer skoru sıralaması"),
    ):
        # Markdown her sıralama grubunu ayrı tutar; filtre sonrası boş gruplar da açıkça belirtilir.
        lines.extend(["", f"## {title}", ""])
        table_rows = payload["sonuçlar"][section]
        if not table_rows:
            lines.append("Filtrelere uyan sonuç bulunamadı.")
            continue
        lines.extend(
            [
                "| Sıra | Ürün | Fiyat | Puan | Değer skoru | Kaynak | Tarih |",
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
        lines.extend(["", "## Rapor özetleri"])
        for report in payload["rapor_özetleri"]:
            lines.extend(
                ["", f"### {report['tür']} · {report['durum']}", report["özet"]]
            )
    return "\n".join(lines), "text/markdown"


# Geniş yerleşim, metrik ve inceleme panelleri için yatay alan sağlar.
st.set_page_config(
    page_title="E-Ticaret Pazar Araştırma Otomasyonu",
    layout="wide",
)

st.markdown(
    """
    <style>
    :root {
        --panel-ink: #1f2937;
        --panel-muted: #6b7280;
        --panel-border: #e5e7eb;
        --panel-bg: #f6f7f9;
        --panel-white: #ffffff;
        --panel-accent: #16846f;
    }
    .stApp {
        background: var(--panel-bg) !important;
        color: var(--panel-ink) !important;
        --text-color: #1f2937;
        --background-color: #f6f7f9;
        --secondary-background-color: #ffffff;
        --input-background-color: #ffffff;
        --primary-color: #16846f;
        --border-color: #e5e7eb;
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
    .dashboard-header {
        display: flex; align-items: center; gap: 14px; margin: 0 0 4px;
    }
    .dashboard-logo {
        width: 42px; height: 42px; border-radius: 12px; display: grid;
        place-items: center; color: #fff; background: #16846f;
        font-size: 15px; font-weight: 800; letter-spacing: -.04em;
        box-shadow: 0 4px 10px rgba(22, 132, 111, .2);
    }
    .dashboard-title { color: #0F172A; font-size: 1.45rem; font-weight: 720; line-height: 1.2; }
    .dashboard-subtitle { color: #6b7280; font-size: .88rem; margin-top: 4px; }
    .section-eyebrow {
        color: #718096; font-size: .72rem; font-weight: 700;
        letter-spacing: .08em; text-transform: uppercase;
    }
    [data-testid="stMetric"] {
        background: var(--panel-white); border: 1px solid var(--panel-border);
        border-radius: 13px; padding: 1rem 1.05rem;
        box-shadow: 0 2px 6px rgba(31, 41, 55, .035);
        min-height: 112px;
    }
    [data-testid="stMetricLabel"] p { color: #687386; font-size: .8rem; font-weight: 600; }
    [data-testid="stMetricValue"] { color: #18212f; font-size: 1.55rem; font-weight: 700; }
    [data-testid="stMetricDelta"] { font-size: .78rem; }
    div[data-testid="stVerticalBlockBorderWrapper"] {
        background: var(--panel-white); border: 1px solid var(--panel-border);
        border-radius: 13px; box-shadow: 0 2px 7px rgba(31, 41, 55, .035);
    }
    div[data-testid="stTabs"] [data-baseweb="tab-list"] {
        gap: 5px; border-bottom: 1px solid var(--panel-border);
    }
    div[data-testid="stTabs"] button {
        color: #687386; font-size: .9rem; font-weight: 650;
        padding: 12px 16px;
    }
    div[data-testid="stTabs"] button[aria-selected="true"] {
        color: var(--panel-accent); border-bottom-color: var(--panel-accent);
    }
    .stButton > button, .stDownloadButton > button {
        border: 1px solid #d6dbe2; border-radius: 9px; font-weight: 650;
        min-height: 40px; box-shadow: 0 1px 2px rgba(31, 41, 55, .04);
        background: #ffffff !important; color: #344054 !important;
        transition: border-color .15s ease, background .15s ease, transform .15s ease;
    }
    .stButton > button:hover, .stDownloadButton > button:hover {
        border-color: #9aa5b3; background: #f9fafb !important; transform: translateY(-1px);
    }
    .stButton > button:disabled, .stDownloadButton > button:disabled {
        background: #f9fafb !important; color: #98a2b3 !important;
    }
    [data-testid="stButton"] > button[data-testid^="stBaseButton-"],
    [data-testid="stDownloadButton"] > button[data-testid^="stBaseButton-"] {
        background-color: #ffffff !important;
        color: #344054 !important;
    }
    .stTextInput input, .stTextArea textarea, [data-baseweb="select"] > div {
        border-radius: 9px; border-color: #d7dce3; background: #fff;
    }
    input::placeholder, textarea::placeholder {
        color: #98a2b3 !important; opacity: 1;
    }
    [data-testid="stWidgetLabel"] p,
    [data-testid="stWidgetLabel"] label,
    [data-testid="stMarkdownContainer"] p,
    [data-testid="stCaptionContainer"] p,
    [data-testid="stText"] {
        color: #344054 !important;
    }
    input, textarea, [data-testid="stDateInput"] input {
        background: #ffffff !important;
        color: #273244 !important;
        border-color: #d7dce3 !important;
    }
    [data-testid="stMultiSelect"] [data-baseweb="select"],
    [data-testid="stSelectbox"] [data-baseweb="select"],
    [data-testid="stMultiSelect"] [role="combobox"],
    [data-testid="stSelectbox"] [role="combobox"] {
        background: #ffffff !important;
        color: #273244 !important;
        border-color: #d7dce3 !important;
    }
    [data-testid="stMultiSelect"] [data-baseweb="select"] *,
    [data-testid="stSelectbox"] [data-baseweb="select"] * {
        color: #273244 !important;
    }
    [data-testid="stDateInputField"],
    [data-testid="stSelectbox"] [role="group"],
    [data-testid="stMultiSelect"] [role="group"],
    [data-testid="stMultiSelectTagsContainer"] {
        background: #ffffff !important;
        color: #273244 !important;
        border-color: #d7dce3 !important;
        border-radius: 9px !important;
    }
    [data-testid="stDateInputField"] [role="spinbutton"],
    [data-testid="stDateInputField"] [data-testid="stDateInputFieldsScroller"] {
        color: #273244 !important;
    }
    [data-testid="stMultiSelect"] [data-baseweb="tag"] {
        color: #146c43 !important;
        background: #e8f5ed !important;
    }
    .status-badge {
        display: inline-flex; align-items: center; gap: 5px;
        border-radius: 999px; padding: 4px 10px; font-size: .74rem;
        font-weight: 700; line-height: 1.25; white-space: nowrap;
    }
    .badge-success { color: #146c43; background: #e8f5ed; border: 1px solid #c8e8d2; }
    .badge-pending { color: #875b08; background: #fff6dd; border: 1px solid #f2df9e; }
    .badge-evidence { color: #7042a2; background: #f3eafd; border: 1px solid #e1cff5; }
    .badge-rejected { color: #a83232; background: #fdecec; border: 1px solid #f3caca; }
    .badge-neutral { color: #5c6675; background: #f1f3f5; border: 1px solid #e0e4e8; }
    .empty-state {
        padding: 28px 20px; text-align: center; background: #fff;
        border: 1px dashed #d6dce4; border-radius: 13px; margin: 8px 0 14px;
    }
    .empty-state-icon { color: #9aa5b3; font-size: 1.35rem; font-weight: 700; }
    .empty-state-title { color: #273244; font-weight: 700; margin: 6px 0 3px; }
    .empty-state-message { color: #6b7280; font-size: .86rem; }
    [data-testid="stAlert"] { border-radius: 10px; }
    h1, h2, h3 { letter-spacing: -.025em; color: #1c2635; }
    </style>
    """,
    unsafe_allow_html=True,
)

st.markdown(
    '<div class="dashboard-header">'
    '<div class="dashboard-logo" aria-hidden="true">'
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" focusable="false">'
    '<path d="M4 19V14H7V19M10.5 19V10H13.5V19M17 19V5H20V19" stroke="white" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>'
    '<path d="M3 10L8 7L12 9L20 3M16.5 3H20V6.5" stroke="white" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>'
    '</svg></div>'
    '<div><div class="dashboard-title">E-Ticaret Pazar Araştırma Otomasyonu</div>'
    '<div class="dashboard-subtitle">Ürün, fiyat ve müşteri içgörülerini tek merkezden yönetin</div></div>'
    "</div>",
    unsafe_allow_html=True,
)

# Katman: UI-DB bağlantısı. Her Streamlit çalıştırmasında aynı başlatıcı üzerinden kalıcı DB açılır.
# Arayüz iş kurallarını kopyalamaz; yazma/onay/rapor kararlarını ana modül ve veri katmanına yönlendirir.
conn = get_conn()

# Yeni koşu sorgusu ve serbest biçimli web mağazası filtresi.
st.markdown('<div class="section-eyebrow">Yeni araştırma</div>', unsafe_allow_html=True)
live_query = st.text_input("Araştırma Sorgusu", placeholder="Ürün adını yazın")
# Kaldırılan kayıtlı kaynak seçicisinin varsayılanı boştur; kategori ve tarih yeni koşu kapsamını belirler.
selected_registered_sources: list[str] = []
selected_source_text = st.text_area(
    "Web mağazaları (isteğe bağlı; virgül veya satırla ayırın)",
    placeholder="trendyol, hepsiburada\nn11, amazon",
    height=80,
    help=(
        "Boş bırakılırsa genel web araması yapılır. Site adları isteğe bağlı "
        "filtrelerdir; birden fazla site için sayı sınırı yoktur."
    ),
)
filter_columns = st.columns([1.4, 1, 1])
with filter_columns[0]:
    selected_category = st.text_input("Kategori kapsamı (isteğe bağlı)")
with filter_columns[1]:
    date_start_value = st.date_input("Başlangıç tarihi", value=None)
with filter_columns[2]:
    date_end_value = st.date_input("Bitiş tarihi", value=None)
analysis_columns = st.columns(2)
with analysis_columns[0]:
    analysis_criteria = st.text_area(
        "Analiz ölçütleri (isteğe bağlı)",
        placeholder="Örn. yalnızca aynı varyantı karşılaştır; fiyatları para birimine göre ayır.",
    )
with analysis_columns[1]:
    campaign_context = st.text_area(
        "Fiyat/kampanya yorumlama bağlamı (analist notu)",
        placeholder="Bu alan kaynakta doğrulanmış kampanya bilgisi değildir.",
    )
st.caption(
    "Kategori, analiz ölçütleri ve analist notu arama varyasyonlarında kullanılır; "
    "tarih aralığı kayıtların gözlem tarihlerini filtreler."
)
if st.button("Web'den Ara ve Analiz Et"):
    # Tarih aralığını ve sorguyu doğrulamadan önce araştırma koşusu oluşturmaz.
    query = live_query.strip()
    if not query:
        st.warning("Lütfen araştırmak istediğiniz ürün adını girin.")
    elif (
        date_start_value is not None
        and date_end_value is not None
        and date_start_value > date_end_value
    ):
        st.warning("Başlangıç tarihi bitiş tarihinden sonra olamaz.")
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
        with st.spinner("Web'de ürün ve fiyat bilgileri aranıyor..."):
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
        "Bu koşuda canlı kaynaklardan ürün kaydı alınamadı ve aynı sorgu/kaynak "
        "kapsamında kullanılabilir önceki veritabanı yedeği bulunamadı. Arama "
        "hataları ve genişletilmiş sorgu denemeleri loglandı; örnek fiyat veya "
        "puan üretilmedi."
    )
elif search_status == "completed":
    st.success("Canlı araştırma tamamlandı.")
elif search_status == "database_fallback":
    st.warning(
        "Canlı arama kayıt döndürmedi; aynı ürün sorgusunun önceki koşudaki "
        "kaynaklı verileri yedek olarak kullanıldı ve insan incelemesine bırakıldı."
    )
elif search_status == "failed":
    st.error(
        "Araştırma iş akışı tamamlanamadı: "
        + st.session_state.pop("last_live_search_error", "Ayrıntı yok.")
    )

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
    st.info("Henüz bir araştırma bulunmuyor. Başlamak için bir ürün sorgusu girin.")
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
    "İncelenecek Araştırma Koşusu",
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
selected_sources_summary = active_run["selected_sources"] or "Kaynak belirtilmemiş"
try:
    parsed_selected_sources = json.loads(selected_sources_summary)
    if isinstance(parsed_selected_sources, list):
        selected_sources_summary = ", ".join(str(source) for source in parsed_selected_sources)
except (TypeError, json.JSONDecodeError):
    pass

with st.container(border=True):
    summary_columns = st.columns([2.2, 1, 1.4, 1, 1])
    summary_columns[0].markdown(f"**{active_run['researcher_query']}**")
    summary_columns[0].caption(f"Kaynaklar · {selected_sources_summary}")
    run_status_labels = {
        "completed": "Tamamlandı",
        "running": "Çalışıyor",
        "failed": "Başarısız",
    }
    summary_columns[1].caption("Koşu durumu")
    with summary_columns[1]:
        _render_status_badge(
            run_status_labels.get(active_run["status"], active_run["status"]),
            active_run["status"],
        )
    summary_columns[2].markdown(
        f"**Dönem**  \n{active_run['date_range_start'] or 'Başlangıç yok'} — "
        f"{active_run['date_range_end'] or 'Bitiş yok'}"
    )
    summary_columns[3].markdown(
        f"**Kategori**  \n{active_run['selected_category'] or 'Tümü'}"
    )
    summary_columns[4].caption("Rapor görünürlüğü")
    with summary_columns[4]:
        share_label = (
            "Paylaşım onaylı"
            if active_run["report_share_status"] == "approved_for_sharing"
            else "Özel"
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
        f"{metrics['historical_fallback_records']} kayıt aynı sorgunun önceki "
        "koşusundan veritabanı yedeği olarak alındı. Kaynak URL/tarihleri korundu "
        "ve ürün eşleşmeleri yeniden insan incelemesine bırakıldı."
    )
if metrics.get("date_scope_fallback"):
    st.warning(
        "Seçili tarih aralığında kayıt bulunmadı. Mevcut koşu verileri "
        "gerçek fetched_at zamanları korunarak yedek gösteriliyor; bu veriler "
        "seçili tarih aralığının geçmiş gözlemi olarak yorumlanmamalıdır."
    )
elif active_run["record_count"] == 0:
    st.warning(
        "İş akışı tamamlandı ancak bu koşuda ürün kaydı bulunmuyor. "
        "Canlı arama hata/sonuç bilgileri loglandı; örnek fiyat veya puan eklenmedi."
    )
m1, m2, m3, m4, m5 = st.columns(5)
m1.metric(
    "Veri alanı tamlığı",
    f"{metrics.get('field_completeness_rate', 0):.0%}",
    help="Başlık, marka, model, kategori, fiyat ve stok alanlarının doluluk oranı.",
)
m2.metric(
    "Ürün eşleşme onayı",
    f"{metrics.get('matching_approval_rate', 0):.0%}",
    help="Otomatik veya analist onaylı, yinelenmeyen kayıtların uygun kayıtlar içindeki oranı.",
)
m3.metric(
    "Analist doğruluğu",
    f"{metrics.get('analyst_confirmed_match_accuracy', 0):.0%}",
    help="Analistçe onaylanan kayıt / (onaylanan + reddedilen). Henüz karar yoksa 0 gösterilir.",
)
m4.metric(
    "Fiyat değişimi yakalama",
    f"{metrics.get('price_change_capture_rate', 0):.0%}",
    help="Aynı ürün ve kaynakta birden çok tarihte fiyatı olan grupların gözlenen gruplara oranı.",
)
m5.metric("Toplam kayıt", metrics.get("total_records", 0))
st.caption(
    f"Fiyat değişimi görülen ürün grupları: {metrics.get('price_change_groups', 0)} / "
    f"{metrics.get('price_observation_groups', 0)} · "
    f"Kanıtlı rapor oranı: {metrics.get('evidence_backed_report_rate', 0):.0%} · "
    f"İnceleme tamamlanma oranı: {metrics.get('workflow_review_rate', 0):.0%} · "
    f"Yetersiz kanıtlı yorum raporu: {metrics.get('insufficient_review_reports', 0)}"
)

st.divider()
tab1, tab2, tab3, tab4, tab5 = st.tabs([
    "Genel Bakış & Sıralamalar",
    "İnsan Onayı",
    "Kaynak Kanıtları",
    "Geçmiş Koşular",
    "Raporlar",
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
        st.markdown("**Sonuç filtreleri**")
        st.caption(
            "Filtreler mevcut sıralama görünümünü değiştirir; arama ve kaynak "
            "toplama kapsamını değiştirmez. Üst fiyat sınırında 0, sınır yok demektir."
        )
        filter_columns = st.columns(4)
        minimum_price = filter_columns[0].number_input(
            "En düşük fiyat",
            min_value=0.0,
            value=0.0,
            step=50.0,
            key=f"ranking_min_price_{active_run_id}",
        )
        maximum_price = filter_columns[1].number_input(
            "En yüksek fiyat",
            min_value=0.0,
            value=0.0,
            step=50.0,
            key=f"ranking_max_price_{active_run_id}",
        )
        minimum_rating = filter_columns[2].slider(
            "Minimum puan",
            min_value=0.0,
            max_value=5.0,
            value=0.0,
            step=0.1,
            key=f"ranking_min_rating_{active_run_id}",
        )
        selected_sellers = filter_columns[3].multiselect(
            "Kaynak / satıcı",
            options=available_sources,
            key=f"ranking_sources_{active_run_id}",
        )
    filters_valid = maximum_price == 0 or maximum_price >= minimum_price
    if not filters_valid:
        st.warning("En yüksek fiyat, en düşük fiyattan az olamaz.")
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
        "auto_approved": "Otomatik eşleşme onayı",
        "analyst_approved": "Analist onayı",
        "needs_review": "İnceleme bekliyor",
        "analyst_rejected": "Reddedildi",
    }
    with st.container(border=True):
        st.subheader("Ortak İlk 10 sıralaması")
        if rankings.get("date_scope_fallback"):
            st.caption(
                "Seçili aralıkta gözlem bulunmadığından aynı koşunun kayıtları "
                "yedek gösteriliyor. Tarih sütunu gerçek fetched_at zamanıdır; "
                "inceleme bekleyen satırlar geçici gözlemdir."
            )
        else:
            st.caption(
                "Tarih, kaydın fetched_at gözlem zamanıdır; seçili koşunun tarih aralığı uygulanır. "
                "İnceleme bekleyen satırlar geçici gözlem olarak gösterilir."
            )
        history = rankings.get("historical_comparison")
        history_columns = st.columns(3)
        if isinstance(history, dict):
            change = history.get("average_price_change_percent")
            lowest_difference = history.get("lowest_price_difference")
            currency = history.get("currency") or "TRY"
            history_columns[0].metric(
                "Ortalama fiyat değişimi",
                f"{change:+.2f}%" if isinstance(change, (int, float)) else "Yok",
            )
            history_columns[1].metric(
                "En düşük fiyat farkı",
                (
                    f"{lowest_difference:+.2f} {currency}"
                    if isinstance(lowest_difference, (int, float))
                    else "Yok"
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
                    "Yeni: " + ", ".join(str(source) for source in added_sources)
                )
            if removed_sources:
                seller_changes.append(
                    "Artık görünmeyen: "
                    + ", ".join(str(source) for source in removed_sources)
                )
            history_columns[2].markdown("**Kaynak değişimi**")
            history_columns[2].caption(
                "; ".join(seller_changes) if seller_changes else "Belirgin değişiklik yok"
            )
        else:
            history_columns[0].caption(
                "Bu sorgu için önceki tamamlanmış koşu bulunamadı."
            )
        if value_rows:
            best_value = max(
                value_rows,
                key=lambda item: float(item.get("deger_skoru") or 0),
            )
            st.metric(
                "En yüksek değer skoru",
                f"{float(best_value.get('deger_skoru') or 0):.1f} / 100",
                help=best_value.get("raw_title") or "Ürün adı yok",
            )
        price_column, quality_column = st.columns(2)
        with price_column:
            st.markdown("**Fiyat · en ucuzdan en pahalıya**")
            if price_rows:
                price_table = [
                    {
                        "Sıra": item["rank"],
                        "Ürün adı": item["raw_title"],
                        "Fiyat": item["price"],
                        "Para birimi": item["currency"],
                        "Değer skoru": item.get("deger_skoru"),
                        "Kaynak Site": item["source_name"],
                        "Tarih": _format_timestamp(item["fetched_at"]),
                        "Kaynak bağlantısı": item["source_url"],
                    }
                    for item in price_rows
                ]
                st.dataframe(
                    price_table,
                    hide_index=True,
                    width="stretch",
                    column_config={
                        "Sıra": st.column_config.NumberColumn("Sıra", format="%d"),
                        "Fiyat": st.column_config.NumberColumn("Fiyat", format="%.2f"),
                        "Değer skoru": st.column_config.NumberColumn(
                            "Değer skoru", format="%.1f"
                        ),
                        "Kaynak bağlantısı": st.column_config.LinkColumn(
                            "Kaynak bağlantısı", display_text="Aç"
                        ),
                    },
                )
            else:
                _render_empty_state(
                    "Fiyat sıralaması için veri yok",
                    (
                        "Mevcut koşu kayıtlarında sıralanabilir geçerli fiyat yok."
                        if rankings.get("date_scope_fallback")
                        else "Seçili tarih aralığında sıralanabilir geçerli fiyat gözlemi bulunamadı."
                    ),
                )

        with quality_column:
            st.markdown("**Kalite / puan · en yüksekten en düşüğe**")
            if quality_rows:
                quality_table = [
                    {
                        "Sıra": item["rank"],
                        "Ürün adı": item["raw_title"],
                        "Puan / kalite": item.get("quality_score"),
                        "Değer skoru": item.get("deger_skoru"),
                        "Kaynak Site": item["source_name"],
                        "Tarih": _format_timestamp(item["fetched_at"]),
                        "Kaynak bağlantısı": item["source_url"],
                    }
                    for item in quality_rows
                ]
                st.dataframe(
                    quality_table,
                    hide_index=True,
                    width="stretch",
                    column_config={
                        "Sıra": st.column_config.NumberColumn("Sıra", format="%d"),
                        "Puan / kalite": st.column_config.NumberColumn(
                            "Puan / kalite", format="%.1f"
                        ),
                        "Değer skoru": st.column_config.NumberColumn(
                            "Değer skoru", format="%.1f"
                        ),
                        "Kaynak bağlantısı": st.column_config.LinkColumn(
                            "Kaynak bağlantısı", display_text="Aç"
                        ),
                    },
                )
            else:
                _render_empty_state(
                    "Puan sıralaması için veri yok",
                    "Kayıtlarda doğrulanabilir ürün puanı/kalite değeri bulunmuyor; puan uydurulmaz.",
                )

        with st.expander("Değer skoruna göre öne çıkan ürünler", expanded=False):
            if value_rows:
                st.dataframe(
                    [
                        {
                            "Sıra": item.get("rank"),
                            "Ürün adı": item.get("raw_title") or "Ürün adı yok",
                            "Değer skoru": item.get("deger_skoru"),
                            "Fiyat avantajı": item.get("price_advantage_score"),
                            "Puan": item.get("rating_score"),
                            "Veri güveni": item.get("data_confidence_score"),
                            "Alternatif kaynaklar": " · ".join(
                                str(source)
                                for source in item.get("alternative_sources", [])
                            ),
                        }
                        for item in value_rows
                    ],
                    hide_index=True,
                    width="stretch",
                    column_config={
                        "Değer skoru": st.column_config.NumberColumn(
                            "Değer skoru", format="%.1f / 100"
                        ),
                        "Fiyat avantajı": st.column_config.NumberColumn(
                            "Fiyat avantajı", format="%.1f / 100"
                        ),
                        "Puan": st.column_config.NumberColumn("Puan", format="%.1f / 5"),
                        "Veri güveni": st.column_config.NumberColumn(
                            "Veri güveni", format="%.0f / 100"
                        ),
                    },
                )
            else:
                _render_empty_state(
                    "Değer skoru hesaplanamadı",
                    "Filtrelere uyan fiyat veya puan verisi bulunmuyor.",
                )

        with st.expander(
            "Fiyatı ve puanı eksik kayıtlar",
            expanded=False,
        ):
            issue_rows = {}
            for item in rankings.get("excluded_records", []):
                issue_rows[item["record_id"]] = {
                    "Ürün adı": item["raw_title"] or "Ürün adı yok",
                    "Kaynak Site": item["source_name"],
                    "Tarih": _format_timestamp(item["fetched_at"]),
                    "Veri türü": (
                        "Önceki koşu yedeği"
                        if item.get("is_database_fallback")
                        else "Mevcut koşu kaydı"
                    ),
                    "Kaynak bağlantısı": item["source_url"],
                    "İnceleme durumu": review_status_labels.get(
                        item["review_status"], item["review_status"]
                    ),
                    "Durum / neden": item["exclusion_reasons"],
                }
            if issue_rows:
                st.dataframe(
                    list(issue_rows.values()),
                    hide_index=True,
                    width="stretch",
                    column_config={
                        "Kaynak bağlantısı": st.column_config.LinkColumn(
                            "Kaynak bağlantısı", display_text="Aç"
                        ),
                    },
                )
            else:
                st.success("Hem fiyatı hem puanı eksik kayıt bulunmuyor.")

with tab2:
    # Bekleyen ürün eşleşmeleri güven skoru düşük olandan başlayarak insan kararına açılır.
    # Otomatik eşleşme eşiğinin altındaki veya kalite işaretli ürünler burada analist onayı bekler.
    st.subheader("Ürün eşleşme incelemesi")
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
        st.success("Bu araştırmada inceleme bekleyen ürün kaydı bulunmuyor.")
    else:
        st.caption(
            f"{len(pending_recs)} kayıt inceleme bekliyor. En düşük eşleşme güvenli "
            "kayıtlar listenin başında gösterilir."
        )
        for rec in pending_recs:
            with st.container(border=True):
                st.subheader(rec["raw_title"])
                _render_status_badge("İnceleme bekliyor", "needs_review")
                st.info(_approval_reason(dict(rec)))
                price_text = (
                    f"{rec['price']:.2f} {rec['currency'] or 'TRY'}"
                    if rec["price"] is not None
                    else "Fiyat bilgisi yok"
                )
                st.write(
                    f"**Kaynak:** {rec['source_name']} · **Fiyat:** {price_text} · "
                    f"**Eklenme:** {_format_timestamp(rec['fetched_at'])}"
                )
                st.caption(
                    f"Marka: {rec['raw_brand'] or 'bilinmiyor'} · "
                    f"Model: {rec['raw_model'] or 'bilinmiyor'} · "
                    f"Varyant: {rec['raw_variant'] or 'belirtilmemiş'} · "
                    f"Kategori: {rec['raw_category'] or 'belirtilmemiş'}"
                )
                if rec["rating_avg"] is not None or rec["review_count"] is not None:
                    st.caption(
                        f"Puan: {rec['rating_avg'] if rec['rating_avg'] is not None else 'yok'} · "
                        f"Yorum sayısı: {rec['review_count'] if rec['review_count'] is not None else 'yok'}"
                    )
                if rec["match_confidence"] is not None:
                    st.write(f"**Eşleşme güveni:** {rec['match_confidence']:.0%}")
                if rec["source_url"]:
                    st.link_button("Ürün bağlantısını aç", rec["source_url"])
                st.caption(
                    "Onayla: ürün ve kaynak bilgileri doğruysa eşleşmeyi kabul eder. "
                    "Reddet: bu kaydın yanlış ürünle eşleştiğini belirtir."
                )

                # Analist notu, onay/reddet kararıyla birlikte backend'e kaydedilir.
                # Karar güncellemesi sonrası rerun listeyi DB'deki yeni durumla yeniden çizer.
                analyst_note = st.text_input(
                    "Analist Notu",
                    key=f"record_note_{rec['record_id']}",
                )
                col_a, col_b = st.columns(2)
                if col_a.button("Kaydı Onayla", key=f"app_rec_{rec['record_id']}"):
                    review_product_record(
                        conn,
                        rec["record_id"],
                        "analyst_approved",
                        analyst_note or None,
                    )
                    st.rerun()
                if col_b.button("Kaydı Reddet", key=f"rej_rec_{rec['record_id']}"):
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
    st.subheader("Rapor taslakları ve karşılaştırma özetleri")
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
            "İncelenecek rapor yok",
            "Bu araştırma koşusu için henüz uzman ajan raporu oluşturulmamış.",
        )
    review_reports = [rep for rep in reports if rep["agent_type"] == "review_demand"]
    other_reports = [rep for rep in reports if rep["agent_type"] != "review_demand"]

    # Rapor metni düzenlenebilir; her karar ayrı backend fonksiyonuyla iz kaydına dönüşür.
    # Edited seçeneği yalnızca bu durumda textarea içeriğini kaydeder; normal onay özgün metni korur.
    for rep in other_reports:
        with st.container(border=True):
            report_type_label = REPORT_TYPE_LABELS.get(
                rep["agent_type"], "Araştırma analizi"
            )
            status_label = ANALYST_STATUS_LABELS.get(
                rep["analyst_status"], "İnceleme durumu güncelleniyor"
            )
            st.subheader(report_type_label)
            _render_status_badge(status_label, rep["analyst_status"])
            edited_insight = st.text_area(
                "Rapor taslağı",
                value=rep["generated_insight"],
                key=f"insight_{rep['report_id']}",
            )

            try:
                parsed_refs = json.loads(rep["evidence_refs"] or "[]")
            except (json.JSONDecodeError, TypeError):
                parsed_refs = []
            evidence_count = len(parsed_refs) if isinstance(parsed_refs, list) else 0
            if rep["evidence_status"] == "insufficient":
                _render_status_badge("Kanıt yetersiz", "insufficient")
                st.warning(
                    "Kanıt yetersiz: "
                    + (rep["evidence_notes"] or "Analist doğrulaması gereklidir.")
                )
            if evidence_count:
                st.caption(f"Bu analiz {evidence_count} kanıt kaydına dayanıyor.")
            elif (
                rep["agent_type"] == "price_competitor"
                and "Toplanan kayıtlar:" in rep["generated_insight"]
            ):
                st.caption("Listelenen ürün kayıtlarında fiyat bilgisi bulunmuyor.")
            if not evidence_count:
                st.caption("Bu analiz için kaynak kaydı bulunmuyor.")
            if rep["evidence_status"] == "insufficient":
                st.info(
                    "Onay gerekçesi: kanıt sayısı/yeterliliği sınırlı; "
                    "bulguları onaylamadan önce kaynakları ayrıca doğrulayın."
                )
            elif evidence_count:
                st.info(
                    f"Onay gerekçesi: rapora {evidence_count} kaynak kaydı bağlı; "
                    "bulguların bu kaynaklarla tutarlılığını kontrol edin."
                )
            else:
                st.info(
                    "Onay gerekçesi: rapora kaynak kaydı bağlı değil; "
                    "metni doğrulamadan onaylamayın."
                )
            if isinstance(parsed_refs, list):
                for evidence_index, evidence in enumerate(parsed_refs):
                    if not isinstance(evidence, dict):
                        continue
                    source_url = evidence.get("source_url")
                    source_date = evidence.get("fetched_at") or evidence.get("review_date")
                    if source_url:
                        st.link_button(
                            f"Kanıt kaynağı · {source_date or 'tarih yok'}",
                            source_url,
                            key=f"evidence_{rep['report_id']}_{evidence_index}",
                        )
                    if evidence.get("review_text"):
                        st.caption(
                            f"Yorum kanıtı: {evidence['review_text'][:300]}"
                        )

            note_val = st.text_input(
                "Analist Notu",
                value=rep["analyst_notes"] or "",
                key=f"note_{rep['report_id']}",
            )
            st.caption(
                "Onayla özgün taslağı kabul eder; düzenlenmiş onay metin alanını "
                "kaydeder; reddet bulguyu onaylı raporlardan çıkarır."
            )
            c1, c2, c3 = st.columns(3)
            if c1.button("Onayla", key=f"ok_{rep['report_id']}"):
                review_analysis_report(conn, rep["report_id"], "approved", note_val or None)
                st.rerun()
            if c2.button("Düzenlenmiş Olarak Onayla", key=f"ed_{rep['report_id']}"):
                review_analysis_report(
                    conn,
                    rep["report_id"],
                    "edited",
                    note_val or None,
                    edited_insight,
                )
                st.rerun()
            if c3.button("Reddet", key=f"no_{rep['report_id']}"):
                review_analysis_report(conn, rep["report_id"], "rejected", note_val or None)
                st.rerun()

    # Yorum raporlarının birden çok sürümü birlikte gösterilir ve karar hepsine uygulanır.
    # Kaynak URL/tarih ve örnek yorumlar ayrı gösterilerek özetin kanıt zinciri denetlenebilir kalır.
    if review_reports:
        latest_review = review_reports[0]
        review_insight = _format_insight(latest_review["generated_insight"])
        for marker in ("Öne çıkan yorumlar:", "Öne çıkan kanıt alıntıları"):
            if marker in review_insight:
                review_insight = review_insight.split(marker, 1)[0].rstrip()
        review_evidence = retrieve_evidence_reviews(conn, active_run_id)
        quote_lines = [
            f"- [{item['source_name']}]: \"{item['review_text']}\""
            for item in review_evidence[:3]
        ]
        if quote_lines:
            review_insight += "\n\nÖne çıkan yorumlar:\n" + "\n".join(quote_lines)

        review_statuses = {rep["analyst_status"] for rep in review_reports}
        if len(review_statuses) == 1:
            status_label = ANALYST_STATUS_LABELS.get(
                latest_review["analyst_status"], "İnceleme durumu güncelleniyor"
            )
        elif "pending" in review_statuses:
            status_label = ANALYST_STATUS_LABELS["pending"]
        else:
            status_label = "Birleşik inceleme"

        review_notes = [rep["analyst_notes"] for rep in review_reports if rep["analyst_notes"]]
        with st.container(border=True):
            st.subheader(REPORT_TYPE_LABELS["review_demand"])
            review_badge_status = (
                "pending"
                if "pending" in review_statuses
                else latest_review["analyst_status"]
            )
            _render_status_badge(status_label, review_badge_status)
            edited_review_insight = st.text_area(
                "Yorum raporu taslağı",
                value=review_insight,
                key=f"review_insight_{active_run_id}",
            )
            evidence_count = len(review_evidence)
            if evidence_count:
                st.caption(f"Bu analiz {evidence_count} kanıt kaydına dayanıyor.")
            if latest_review["evidence_status"] == "insufficient":
                _render_status_badge("Kanıt yetersiz", "insufficient")
                st.warning(
                    "Yorum özeti için kanıt yetersiz; yayımlanmadan önce analist "
                    "değerlendirmesi gerekir. "
                    + (latest_review["evidence_notes"] or "")
                )
                st.info(
                    "Onay gerekçesi: yorum kanıtı sınırlı; alıntıları ve özetin "
                    "kanıtla uyumunu özellikle doğrulayın."
                )
            elif not evidence_count:
                st.caption("Bu analiz için kaynak kaydı bulunmuyor.")
                st.info(
                    "Onay gerekçesi: iliştirilmiş yorum kaynağı yok; özeti "
                    "doğrulamadan onaylamayın."
                )
            else:
                st.info(
                    f"Onay gerekçesi: {evidence_count} yorum kaydı iliştirilmiş; "
                    "alıntıların özeti desteklediğini kontrol edin."
                )
            for evidence_index, evidence in enumerate(review_evidence):
                st.link_button(
                    f"Yorum kaynağı · {evidence.get('review_date') or 'tarih yok'}",
                    evidence["source_url"],
                    key=f"review_source_{active_run_id}_{evidence_index}",
                )

            note_val = st.text_input(
                "Analist Notu",
                value=review_notes[0] if review_notes else "",
                key=f"review_note_{active_run_id}",
            )
            st.caption(
                "Onayla özgün özeti kabul eder; düzenlenmiş onay metni kaydeder; "
                "reddet bu rapor sürümlerini onaylı çıktılardan çıkarır."
            )
            c1, c2, c3 = st.columns(3)
            if c1.button("Onayla", key=f"review_ok_{active_run_id}"):
                for rep in review_reports:
                    review_analysis_report(conn, rep["report_id"], "approved", note_val or None)
                st.rerun()
            if c2.button("Düzenlenmiş Olarak Onayla", key=f"review_ed_{active_run_id}"):
                for rep in review_reports:
                    review_analysis_report(
                        conn,
                        rep["report_id"],
                        "edited",
                        note_val or None,
                        edited_review_insight,
                    )
                st.rerun()
            if c3.button("Reddet", key=f"review_no_{active_run_id}"):
                for rep in review_reports:
                    review_analysis_report(conn, rep["report_id"], "rejected", note_val or None)
                st.rerun()

    with st.container(border=True):
        st.subheader("Araştırma görünümünü indir")
        st.caption(
            "Özet, kapsam/ölçütler, uygulanan filtreler, sonuç tabloları ve rapor "
            "özetleri seçtiğiniz biçimde indirilir."
        )
        export_reports = [dict(report) for report in reports]
        export_buttons = st.columns(3)
        for column, export_format, extension, label in zip(
            export_buttons,
            ("json", "csv", "markdown"),
            ("json", "csv", "md"),
            ("JSON", "CSV", "Markdown"),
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
                f"{label} indir",
                data=export_content,
                file_name=f"arastirma_ozeti.{extension}",
                mime=export_mime,
                key=f"research_export_{active_run_id}_{export_format}",
            )

with tab5:
    with st.container(border=True):
        # Paylaşım durumu yalnızca onay kapısını yönetir; dışa aktarma/indirme ayrı kullanıcı eylemidir.
        st.subheader("Rapor paylaşım onayı")
        run_share_status = conn.execute(
            "SELECT report_share_status FROM research_runs WHERE run_id = ?",
            (active_run_id,),
        ).fetchone()["report_share_status"]
        share_label = (
            "Paylaşım için onaylandı"
            if run_share_status == "approved_for_sharing"
            else "Özel · onay bekliyor"
        )
        _render_status_badge(share_label, run_share_status or "private")
        st.caption(
            "Paylaşım onayı için bekleyen rapor ve ürün incelemeleri tamamlanmalıdır. "
            "Onay, dışa aktarma işlemini otomatik yayımlamaz."
        )
        share_note = st.text_input(
            "Paylaşım / yayın notu",
            key=f"share_note_{active_run_id}",
        )
        share_column, private_column = st.columns(2)
        if share_column.button(
            "Raporu Paylaşım İçin Onayla",
            key=f"share_approve_{active_run_id}",
        ):
            try:
                set_report_share_status(
                    conn,
                    active_run_id,
                    "approved_for_sharing",
                    share_note or None,
                )
                st.success("Rapor paylaşım için onaylandı. Dışa aktarma ayrıca yapılabilir.")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
        if private_column.button(
            "Paylaşım Onayını Kaldır",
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
    st.subheader("Kaynaklı rapor ve kanıtlar")
    if not reports:
        _render_empty_state(
            "İzlenecek ajan çıktısı yok",
            "Raporlar ve RAG kaynakları iş akışı tamamlandığında burada listelenir.",
        )
    for rep in reports:
        report_type_label = REPORT_TYPE_LABELS.get(
            rep["agent_type"], "Araştırma analizi"
        )
        status_label = ANALYST_STATUS_LABELS.get(
            rep["analyst_status"], "İnceleme durumu güncelleniyor"
        )
        with st.container(border=True):
            st.markdown(f"**{report_type_label}**")
            _render_status_badge(status_label, rep["analyst_status"])
            st.write(_format_insight(rep["generated_insight"]))
            if rep["evidence_status"] == "insufficient":
                _render_status_badge("Kanıt yetersiz", "insufficient")
                st.warning(
                    "Kanıt yetersiz: "
                    + (rep["evidence_notes"] or "Analist doğrulaması gereklidir.")
                )
            try:
                report_evidence = json.loads(rep["evidence_refs"] or "[]")
            except (TypeError, json.JSONDecodeError):
                report_evidence = []
                st.warning("Bu raporun kanıt listesi okunamadı.")
            if not isinstance(report_evidence, list) or not report_evidence:
                st.caption("Rapora bağlanmış kaynak kaydı yok.")
                continue
            for evidence_index, evidence in enumerate(report_evidence):
                if not isinstance(evidence, dict):
                    continue
                source_date = (
                    evidence.get("fetched_at")
                    or evidence.get("review_date")
                    or "Tarih yok"
                )
                source_name = evidence.get("source_name") or "Kaynak"
                source_url = evidence.get("source_url")
                st.markdown(f"**{source_name}** · {source_date}")
                if source_url:
                    st.link_button(
                        "Kaynağı aç",
                        source_url,
                        key=f"monitor_evidence_{rep['report_id']}_{evidence_index}",
                    )
                if evidence.get("review_text"):
                    st.caption(f"Yorum kanıtı: {evidence['review_text'][:500]}")

with tab4:
    # Geçmiş koşuların sayıları ve paylaşım durumu bu salt okunur alanda listelenir.
    # Yeni koşu seçimi yukarıdaki run_id seçiminde yapılır.
    st.subheader("Önceki araştırma koşuları")
    history_rows = []
    for run in run_rows:
        history_rows.append(
            {
                "Araştırma": run["researcher_query"],
                "Tarih": _format_timestamp(run["created_at"]),
                "Durum": run["status"],
                "Kayıt": run["record_count"],
                "Rapor": run["report_count"],
                "Paylaşım": (
                    "Onaylandı"
                    if run["report_share_status"] == "approved_for_sharing"
                    else "Özel"
                ),
                "Seçili": "●" if run["run_id"] == active_run_id else "",
            }
        )
    st.dataframe(history_rows, hide_index=True, width="stretch")

with tab5:
    st.subheader("Onaylanmış rapor çıktısı")
    approved_bundle = build_approved_report(conn, active_run_id)
    findings = approved_bundle["approved_findings"]
    approved_records = approved_bundle.get("approved_records", [])
    st.write(
        f"**Onaylanmış Bulgu Sayısı:** {len(findings) + len(approved_records)}"
    )
    if not findings and not approved_records:
        _render_empty_state(
            "Henüz onaylı çıktı yok",
            "İnsan onayı tamamlanan ürünler ve rapor bulguları burada yer alacak.",
        )
    for record in approved_records:
        with st.container(border=True):
            approval_label = (
                "Otomatik eşleşme onayı"
                if record["review_status"] == "auto_approved"
                else "Analist onayı"
            )
            st.markdown(f"**{approval_label}:** {record['raw_title']}")
            _render_status_badge(
                approval_label,
                record["review_status"],
            )
            st.write(
                f"{record['source_name']} · "
                f"{record['price'] if record['price'] is not None else 'Fiyat yok'} "
                f"{record.get('currency') or ''} · "
                f"puan {record.get('rating_avg') if record.get('rating_avg') is not None else 'yok'} · "
                f"{record.get('review_count') if record.get('review_count') is not None else 'yorum sayısı yok'} · "
                f"{record['fetched_at']}"
            )
            if record["source_url"]:
                st.link_button("Kaynağı aç", record["source_url"])
            if record["analyst_notes"]:
                st.caption(f"Analist Notu: {record['analyst_notes']}")
    for finding in findings:
        with st.container(border=True):
            report_type_label = REPORT_TYPE_LABELS.get(
                finding["agent_type"], "Araştırma analizi"
            )
            status_label = ANALYST_STATUS_LABELS.get(
                finding["analyst_status"], "İnceleme durumu güncelleniyor"
            )
            st.markdown(f"**{report_type_label}**")
            _render_status_badge(status_label, finding["analyst_status"])
            st.write(_format_insight(finding["generated_insight"]))
            if finding["analyst_notes"]:
                st.caption(f"Analist Notu: {finding['analyst_notes']}")

    # Dışa aktarma biçimi tools katmanındaki mevcut JSON/CSV/Markdown üreticisine iletilir.
    # Dosya yalnızca onaylı rapor/kayıtları içerir; indirme raporu otomatik yayımlamaz.
    export_format = st.selectbox(
        "Dışa aktarma biçimi", ["markdown", "json", "csv"], key="report_export_format"
    )
    filename, export_content, mime_type = export_approved_report(
        conn, active_run_id, export_format
    )
    st.download_button(
        "Onaylı Raporu Dışa Aktar",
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
        "Paylaşım için onaylandı"
        if run_share_status == "approved_for_sharing"
        else "Özel · onay bekliyor"
    )
    _render_status_badge(share_label, run_share_status or "private")
    st.caption("İndirme işlemi raporu otomatik yayımlamaz.")

conn.close()