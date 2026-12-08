"""Tema renklerini kullanan yeniden kullanılabilir küçük Streamlit panel bileşenleri."""

# Bileşenler yalnız görünümü çizer; karar ve veritabanı işlemleri uygulama katmanında kalır.
import html
import streamlit as st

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
