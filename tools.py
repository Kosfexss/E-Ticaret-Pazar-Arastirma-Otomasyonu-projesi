"""Dosya içe aktarma, koşu kayıtlarına erişim ve onaylı rapor dışa aktarımı sağlar.

Yardımcılar mevcut veritabanı ve bağlayıcı sözleşmelerini kullanır; dışa
aktarımlar denetim bağlamını içerir ancak harici bir hedefte yayımlama yapmaz.
"""

import csv
import io
import json
from pathlib import Path
import sqlite3
from typing import Any

from connectors import import_products_from_csv, import_products_from_json
from database import init_db, insert_raw_product, insert_product_review
from web_collector import collect_live_market_data


# Koşu kayıtlarını dışa aktarma ve yükleme arayüzleri bu modülde bir araya gelir.
# Katman: dışa aktarma/veri aracı. DB bağlantısı ve koşu kimliğini alır; ham satırları sözlük listesi döndürür.
# Sıralama en yeni fetched_at gözleminden başlar; onay filtresi bu yardımcıda uygulanmaz.
def list_run_records(conn: sqlite3.Connection, run_id: str) -> list[dict[str, Any]]:
    """Bir koşunun ham ürün gözlemlerini edinim zamanına göre sıralı döndürür."""
    # Seçilen koşunun ham kayıtlarını en yeni gözlem sırasıyla sözlük listesi döndürür.
    rows = conn.execute(
        """
        SELECT *
        FROM raw_product_records
        WHERE run_id = ?
        ORDER BY fetched_at DESC
        """,
        (run_id,),
    ).fetchall()
    return [dict(row) for row in rows]


# Katman: dosya içe aktarma aracı. Bağlantı, koşu ve JSON/CSV dosya yolunu alır.
# Dönüş: eklenen ürün record_id listesi; diğer uzantılar açıkça ValueError ile reddedilir.
def import_product_file(
    conn: sqlite3.Connection,
    run_id: str,
    file_path: str | Path,
) -> list[str]:
    """JSON veya CSV ürün dosyasını içe aktarır ve eklenen kayıt kimliklerini döndürür."""
    # Dosya uzantısına göre mevcut JSON veya CSV içe aktarma yolunu seçer.
    path = Path(file_path)
    if path.suffix.lower() == ".json":
        return import_products_from_json(conn, run_id, path)
    if path.suffix.lower() == ".csv":
        return import_products_from_csv(conn, run_id, path)
    raise ValueError("Yalnızca JSON ve CSV ürün dosyaları içe aktarılabilir.")


# Katman: denetimli rapor dışa aktarma. DB bağlantısı, koşu kimliği ve json/csv/markdown biçimini alır.
# Dönüş: (dosya adı, içerik, MIME türü); build_approved_report onay filtresini uygular, bu işlem yayımlama yapmaz.
# Workflow, ajan, kaynak ve analist izleri onaylı içerikle ilişkilendirilerek denetlenebilirlik korunur.
def export_approved_report(
    conn: sqlite3.Connection,
    run_id: str,
    format_name: str = "markdown",
) -> tuple[str, str, str]:
    """Onaylı bulguları ve denetim bağlamını istenen biçimde serileştirir."""
    # Onaylı bulgularla denetim izlerini seçilen JSON/CSV/Markdown biçimine paketler.
    from main import build_approved_report

    bundle = build_approved_report(conn, run_id)
    # İş akışı ve ajan geçmişi, rapor içeriğiyle birlikte izlenebilir biçimde dışa aktarılır.
    bundle["workflow_history"] = [
        dict(row)
        for row in conn.execute(
            """
            SELECT step, details, created_at
            FROM workflow_events
            WHERE run_id = ?
            ORDER BY created_at ASC
            """,
            (run_id,),
        ).fetchall()
    ]
    bundle["agent_traces"] = [
        dict(row)
        for row in conn.execute(
            """
            SELECT agent_name, input_payload, output_payload, source_refs, status,
                   error_message, started_at, completed_at
            FROM agent_traces
            WHERE run_id = ?
            ORDER BY started_at ASC
            """,
            (run_id,),
        ).fetchall()
    ]
    run = bundle.get("run") or {}
    try:
        selected_source_names = json.loads(run.get("selected_sources") or "[]")
    except (TypeError, json.JSONDecodeError):
        selected_source_names = []
    registered_source_names = [
        name for name in selected_source_names if isinstance(name, str)
    ]
    # Seçili kaynak adlarına ait yapılandırma değişikliklerini rapora ekler.
    bundle["source_history"] = []
    if registered_source_names:
        placeholders = ",".join("?" for _ in registered_source_names)
        bundle["source_history"] = [
            dict(row)
            for row in conn.execute(
                f"""
                SELECT source_name, connector_key, config, action, changed_at
                FROM source_history
                WHERE source_name IN ({placeholders})
                ORDER BY changed_at ASC
                """,
                registered_source_names,
            ).fetchall()
        ]
    bundle["analyst_history"] = []

    finding_ids = [
        item["report_id"] for item in bundle["approved_findings"]
    ]
    record_ids = [
        item["record_id"] for item in bundle.get("approved_records", [])
    ]
    # Sadece dışa aktarılan onaylı rapor ve ürün kimliklerine ait analist kararları eklenir.
    entity_ids = finding_ids + record_ids
    if entity_ids:
        placeholders = ",".join("?" for _ in entity_ids)
        bundle["analyst_history"] = [
            dict(row)
            for row in conn.execute(
                f"""
                SELECT entity_type, entity_id, action, analyst_notes, changed_at
                FROM analyst_actions
                WHERE entity_id IN ({placeholders})
                ORDER BY changed_at ASC
                """,
                entity_ids,
            ).fetchall()
        ]

    fmt = format_name.strip().lower()
    # Her dışa aktarma biçimi aynı onaylı veri kümesini uygun MIME türüyle sunar.
    # Paylaşım onayı ile dosya üretimi ayrı akışlardır; bu fonksiyon harici kanala gönderim yapmaz.
    if fmt == "json":
        return (
            f"research-{run_id}.json",
            json.dumps(bundle, ensure_ascii=False, indent=2),
            "application/json",
        )
    # CSV satırları ürünleri, analizleri ve tarihçedeki karar/ajan/kaynak izlerini tipler.
    if fmt == "csv":
        output = io.StringIO(newline="")
        writer = csv.DictWriter(
            output,
            fieldnames=(
                "type",
                "id",
                "title",
                "agent_type",
                "insight",
                "status",
                "price",
                "currency",
                "stock_status",
                "rating_avg",
                "review_count",
                "source_url",
                "fetched_at",
                "analyst_notes",
                "evidence_refs",
            ),
        )
        writer.writeheader()
        for record in bundle.get("approved_records", []):
            writer.writerow(
                {
                    "type": "product",
                    "id": record["record_id"],
                    "title": record["raw_title"],
                    "status": record["review_status"],
                    "price": record["price"],
                    "currency": record["currency"],
                    "stock_status": record["stock_status"],
                    "rating_avg": record["rating_avg"],
                    "review_count": record["review_count"],
                    "source_url": record["source_url"],
                    "fetched_at": record["fetched_at"],
                    "analyst_notes": record["analyst_notes"],
                }
            )
        for finding in bundle["approved_findings"]:
            writer.writerow(
                {
                    "type": "analysis",
                    "id": finding["report_id"],
                    "agent_type": finding["agent_type"],
                    "insight": finding["generated_insight"],
                    "status": finding["analyst_status"],
                    "analyst_notes": finding["analyst_notes"],
                    "evidence_refs": finding["evidence_refs"],
                }
            )
        for action in bundle["analyst_history"]:
            writer.writerow(
                {
                    "type": "analyst_action",
                    "id": action["entity_id"],
                    "status": action["action"],
                    "fetched_at": action["changed_at"],
                    "analyst_notes": action["analyst_notes"],
                }
            )
        for trace in bundle["agent_traces"]:
            writer.writerow(
                {
                    "type": "agent_trace",
                    "agent_type": trace["agent_name"],
                    "id": trace["started_at"],
                    "insight": trace["output_payload"] or trace["error_message"],
                    "status": trace["status"],
                    "fetched_at": trace["completed_at"],
                    "evidence_refs": trace["source_refs"],
                }
            )
        for source in bundle["source_history"]:
            writer.writerow(
                {
                    "type": "source_history",
                    "agent_type": source["connector_key"],
                    "title": source["source_name"],
                    "status": source["action"],
                    "fetched_at": source["changed_at"],
                    "evidence_refs": source["config"],
                }
            )
        return (
            f"research-{run_id}.csv",
            output.getvalue(),
            "text/csv; charset=utf-8",
        )
    # Markdown raporu kapsam, onaylı bulgu, kanıt ve denetim geçmişini okunabilir kılar.
    if fmt == "markdown":
        run = bundle.get("run") or {}
        try:
            selected_sources = json.loads(run.get("selected_sources") or "[]")
        except (TypeError, json.JSONDecodeError):
            selected_sources = []
        lines = [
            f"# Araştırma Raporu: {run.get('researcher_query', run_id)}",
            "",
            f"- Araştırma kimliği: `{run_id}`",
            f"- Oluşturulma: {run.get('created_at', 'bilinmiyor')}",
            f"- Kaynaklar: {', '.join(selected_sources) or 'belirtilmedi'}",
            f"- Kategori kapsamı: {run.get('selected_category') or 'belirtilmedi'}",
            f"- Tarih aralığı: {run.get('date_range_start') or 'başlangıç yok'} — "
            f"{run.get('date_range_end') or 'bitiş yok'}",
            f"- Paylaşım durumu: {run.get('report_share_status') or 'private'}",
            f"- Analiz ölçütleri: {run.get('analysis_criteria') or 'belirtilmedi'}",
            f"- Kampanya bağlamı: {run.get('campaign_context') or 'belirtilmedi'}",
            "",
            "## Onaylanmış ürün kayıtları",
        ]
        approved_records = bundle.get("approved_records", [])
        if not approved_records:
            lines.append("Onaylanmış ürün kaydı yok.")
        for record in approved_records:
            lines.extend(
                [
                    f"- **{record['raw_title']}** — "
                    f"{record['price'] if record['price'] is not None else 'Fiyat yok'} "
                    f"{record.get('currency') or ''}; {record['source_name']}; "
                    f"puan {record.get('rating_avg') if record.get('rating_avg') is not None else 'yok'}; "
                    f"yorum sayısı {record.get('review_count') if record.get('review_count') is not None else 'yok'}; "
                    f"{record['fetched_at']}",
                    f"  - Kaynak: {record['source_url']}",
                    f"  - Analist notu: {record.get('analyst_notes') or 'yok'}",
                ]
            )
        lines.extend(["", "## Onaylanmış analiz bulguları"])
        findings = bundle["approved_findings"]
        if not findings:
            lines.append("Onaylanmış analiz bulgusu yok.")
        for finding in findings:
            lines.extend(
                [
                    f"### {finding['agent_type']} ({finding['analyst_status']})",
                    "",
                    finding["generated_insight"],
                    "",
                    f"Analist notu: {finding.get('analyst_notes') or 'yok'}",
                    "",
                    "Kanıtlar:",
                ]
            )
            try:
                evidence = json.loads(finding["evidence_refs"] or "[]")
            except (TypeError, json.JSONDecodeError):
                evidence = []
            if evidence:
                for item in evidence:
                    citation = (
                        f"- {item.get('fetched_at') or item.get('review_date') or 'tarih yok'} "
                        f"— {item.get('source_url') or item.get('source_name') or 'kaynak yok'}"
                    )
                    if item.get("review_text"):
                        citation += f" — Yorum: \"{item['review_text'][:300]}\""
                    lines.append(citation)
            else:
                lines.append("- Kaynak kanıtı yok.")
            lines.append("")
        lines.extend(["", "## İzlenebilirlik"])
        if not bundle["agent_traces"]:
            lines.append("Ajan izi bulunmuyor.")
        for trace in bundle["agent_traces"]:
            lines.append(
                f"- {trace['agent_name']} — {trace['status']} — "
                f"{trace['started_at']} → {trace['completed_at']}"
            )
        lines.extend(["", "## İş akışı geçmişi"])
        for event in bundle["workflow_history"]:
            lines.append(
                f"- {event['created_at']} — {event['step']}: {event['details']}"
            )
        lines.extend(["", "## İnsan onayı ve analist notları"])
        if not bundle["analyst_history"]:
            lines.append("Analist işlem geçmişi bulunmuyor.")
        for action in bundle["analyst_history"]:
            lines.append(
                f"- {action['changed_at']} — {action['entity_type']} "
                f"`{action['entity_id']}`: {action['action']} — "
                f"{action['analyst_notes'] or 'not yok'}"
            )
        lines.extend(["", "## Kaynak bağlantısı geçmişi"])
        if not bundle["source_history"]:
            lines.append("Kayıtlı kaynak yapılandırması değişikliği bulunmuyor.")
        for source in bundle["source_history"]:
            lines.append(
                f"- {source['changed_at']} — {source['source_name']} "
                f"({source['connector_key']}): {source['action']}"
            )
        return (
            f"research-{run_id}.md",
            "\n".join(lines),
            "text/markdown; charset=utf-8",
        )
    raise ValueError("Dışa aktarma biçimi json, csv veya markdown olmalıdır.")


__all__ = [
    "collect_live_market_data",
    "export_approved_report",
    "import_product_file",
    "init_db",
    "insert_product_review",
    "insert_raw_product",
    "list_run_records",
]
