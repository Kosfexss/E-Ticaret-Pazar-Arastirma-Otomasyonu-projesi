"""Geriye uyumlu Streamlit giriş noktası; çeviri, stil ve panolar ayrı modüllerdedir."""

# Dışarıdan kullanılan dil ve sunum yardımcı adları korunarak eski import beklentileri sürdürülür.
from i18n import ANALYST_STATUS_LABELS, REPORT_TYPE_LABELS, TRANSLATIONS, t
from ui_components.formatting import (
    _approval_reason, _build_export_content, _export_row, _filter_rankings,
    _format_insight, _format_timestamp, _historical_summary,
    _localize_approved_export, _localize_export_payload,
)
from ui_components.panels import _render_empty_state, _render_status_badge
from ui_components.dashboard import render_dashboard

# Streamlit ui_app.py dosyasını her rerun'da yeniden çalıştırdığı için çizim fonksiyonu çağrılır.
render_dashboard()
