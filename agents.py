"""Geriye uyumlu agent giriş noktası; asıl uygulamalar agent_modules paketindedir."""

# Alan modülleri yüklenir ve tarihsel agents ad alanındaki semboller yeniden dışa aktarılır.
import agent_modules as _agent_modules
from agent_modules import helpers as _helpers
from agent_modules import collector as _collector
from agent_modules import product_agent as _product_agent
from agent_modules import pricing_agent as _pricing_agent
from agent_modules import review_agent as _review_agent
from agent_modules import agent_classes as _agent_classes
import sqlite3
from typing import Any, Callable

# Özel yardımcılar ve sınıflar dahil eski import yüzeyi aynı sembol adlarıyla korunur.
for _agent_module in _agent_modules._AGENT_MODULES:
    globals().update(
        {name: value for name, value in vars(_agent_module).items() if not name.startswith("__")}
    )

# Cephe sarmalayıcıları kendi hedef işlevlerinin özgün nesnelerini saklayarak özyinelemeyi önler.
_fetch_product_page_data_impl = _helpers._fetch_product_page_data
_extract_gemini_live_attributes_impl = _helpers._extract_gemini_live_attributes


# Eski test ve entegrasyonların yamadığı bağımlılıklar gerçek çağrıdan önce ilgili modüllere aktarılır.
def _sync_legacy_agent_hooks() -> None:
    """agents üzerinden değiştirilen eski monkeypatch sembollerini hedef modüllere yansıtır."""
    import sys

    # HTTP/LLM bağımlılıkları helpers ad alanında, toplayıcı geri çağrıları collector içinde çözülür.
    facade_module = sys.modules.get(__name__)
    if facade_module is None:
        return
    helper_hooks = (
        "_is_public_http_url",
        "_site_request_permit",
        "_PRODUCT_PAGE_OPENER",
        "generate_grounded_summary",
    )
    collector_hooks = (
        "_fetch_product_page_data",
        "_extract_gemini_live_attributes",
    )
    # Eski agents.<sembol> yaması, aynı çağrı başlamadan doğru alt modül globaline bağlanır.
    for hook_name in helper_hooks:
        if hasattr(facade_module, hook_name):
            setattr(_helpers, hook_name, getattr(facade_module, hook_name))
    for hook_name in collector_hooks:
        if hasattr(facade_module, hook_name):
            setattr(_collector, hook_name, getattr(facade_module, hook_name))


# Ürün sayfası giriş noktası orijinal imzayı korur ve eski monkeypatch bağımlılıklarını eşitler.
def _fetch_product_page_data(url: str) -> dict[str, Any] | None:
    """Ürün sayfasını mevcut agents imzasıyla getirip ortak HTML ayrıştırıcısına aktarır."""
    _sync_legacy_agent_hooks()
    return _fetch_product_page_data_impl(url)


# LLM kanıt çıkarıcısı da aynı şekilde agents üzerindeki test/entegrasyon yama noktasını korur.
def _extract_gemini_live_attributes(
    items: list[dict[str, Any]],
    page_data_by_url: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Canlı ürün özniteliklerini eski tip ve argüman sözleşmesiyle çıkarır."""
    _sync_legacy_agent_hooks()
    return _extract_gemini_live_attributes_impl(items, page_data_by_url)


# Canlı toplama API'si eski parametre sırası, adları ve varsayılan değerleriyle dışa aktarılır.
def collect_live_market_data(
    conn: sqlite3.Connection,
    run_id: str,
    query: str,
    max_results: int = 6,
    *,
    insert_product: Callable[..., str],
    insert_review: Callable[..., str],
    selected_sources: list[str] | None = None,
    category: str | None = None,
    analysis_criteria: str | None = None,
    campaign_context: str | None = None,
) -> list[str]:
    """Canlı veri toplamayı aynı imzalı çağrı sözleşmesiyle collector modülüne devreder."""
    _sync_legacy_agent_hooks()
    return _collector.collect_live_market_data(
        conn,
        run_id,
        query,
        max_results,
        insert_product=insert_product,
        insert_review=insert_review,
        selected_sources=selected_sources,
        category=category,
        analysis_criteria=analysis_criteria,
        campaign_context=campaign_context,
    )
