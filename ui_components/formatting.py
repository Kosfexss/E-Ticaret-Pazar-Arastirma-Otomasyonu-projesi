"""Pano bulgularını, sıralamalarını ve onaylı dışa aktarma içeriklerini biçimlendirir."""

# Bu modül veri kararını değiştirmez; arayüzün tarih, kaynak ve dil sunumunu ortaklaştırır.
from datetime import datetime
import csv
import io
import json
import re
import streamlit as st
from i18n import ANALYST_STATUS_LABELS, REPORT_TYPE_LABELS, t

def _format_timestamp(value):
    """ISO zaman damgasını yerel gösterime çevirip hatalı değeri belirtir."""
    # ISO zaman damgasını yerel gösterime çevirir; eksik/geçersiz değeri açıkça belirtir.
    try:
        return datetime.fromisoformat(value).astimezone().strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError):
        return t("Tarih bilgisi yok")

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
