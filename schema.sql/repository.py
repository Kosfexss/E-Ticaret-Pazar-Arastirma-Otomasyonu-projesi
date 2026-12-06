import sqlite3
from pathlib import Path

from database import (
    DB_PATH,
    SCHEMA_SQL,
    create_research_run,
    init_db,
    insert_raw_product,
    now_iso,
)


def list_records_for_run(conn: sqlite3.Connection, run_id: str) -> list[dict]:
    # Sorgu parametresi bağlama yoluyla verilir; kullanıcı girdisi SQL metnine eklenmez.
    rows = conn.execute(
        """
        SELECT record_id, product_id, canonical_id, source_name, source_url,
               raw_title, raw_brand, raw_model, raw_variant, raw_category,
               price, currency, stock_status, rating_avg, review_count,
               fetched_at, missing_duplicate_flag, match_confidence,
               review_status, analyst_notes
        FROM raw_product_records
        WHERE run_id = ?
        ORDER BY fetched_at DESC
        """,
        (run_id,),
    ).fetchall()
    return [dict(row) for row in rows]


if __name__ == "__main__":
    # Dosya doğrudan çalıştırıldığında yalnızca şema/migration hazırlığı doğrulanır.
    conn = init_db(Path(DB_PATH))
    print("Veritabanı şeması ve geriye dönük migration'lar hazır.")
    conn.close()
