"""Katman 5 — Araç Katmanı: kaynak bağlayıcıları.

İzinli dosya, API ve web arama kaynaklarını ortak ürün şemasına uyarlar; kaynak
doğrulaması ve kaynağa özgü ayrıştırmayı workflow orkestrasyonundan ayrı tutar.
"""

import csv
import json
import logging
import math
import os
from pathlib import Path
import re
import sqlite3
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from database import (
    insert_product_review,
    insert_raw_product,
    register_source as _register_source,
)


SourceConnector = Callable[[sqlite3.Connection, str, dict[str, Any]], list[str]]
_SOURCE_CONNECTORS: dict[str, SourceConnector] = {}
logger = logging.getLogger(__name__)
_SITE_CATALOG = {
    "trendyol": ("trendyol.com", "Trendyol"),
    "hepsiburada": ("hepsiburada.com", "Hepsiburada"),
    "n11": ("n11.com", "n11"),
    "amazon": ("amazon.com.tr", "Amazon"),
    "pazarama": ("pazarama.com", "Pazarama"),
    "idefix": ("idefix.com", "idefix"),
    "mediamarkt": ("mediamarkt.com.tr", "MediaMarkt"),
    "vatan": ("vatanbilgisayar.com", "Vatan Bilgisayar"),
}
_SITE_ALIASES = {
    alias: site
    for short_name, site in _SITE_CATALOG.items()
    for alias in (short_name, site[0], site[1].casefold())
}


def resolve_site_name(value: str) -> tuple[str, str]:
    """Resolve a short store name to its search domain and standard display label."""
    raw_value = value.strip()
    if not raw_value:
        return "", ""
    parsed = urlparse(raw_value if "://" in raw_value else f"//{raw_value}")
    candidate = (parsed.hostname or raw_value).lower().removeprefix("www.").rstrip(".")
    known_site = _SITE_ALIASES.get(candidate.casefold())
    if known_site:
        return known_site
    for domain, display_name in _SITE_CATALOG.values():
        if candidate.endswith("." + domain):
            return domain, display_name
    return candidate, raw_value


# Katman: bağlayıcı yönlendirme tablosu. Adapter imzaları ortak DB/koşu/config sözleşmesini kullanır.
# Anahtar tabanlı kayıt, veri kaynağı tanımlarını workflow çalıştırma kodundan ayırır.
def register_source_connector(
    connector_key: str, connector: SourceConnector
) -> None:
    """Çağrılabilir bağlayıcıyı kayıtlı kaynakların kullandığı anahtarla kaydeder."""
    # Girdi: boş olmayan bağlayıcı anahtarı ve çağrılabilir adapter; dönüş: None.
    # Geçersiz anahtar veya çağrılamayan adapter kaydını erken reddeder.
    if not connector_key.strip() or not callable(connector):
        raise ValueError("Bağlayıcı anahtarı ve çağrılabilir connector gereklidir.")
    _SOURCE_CONNECTORS[connector_key.strip()] = connector


def register_source(
    conn: sqlite3.Connection,
    source_name: str,
    connector_key: str,
    config: dict[str, Any],
) -> str:
    """Kaynak yapılandırmasını doğrular ve kimlik bilgilerini saklamadan kaydeder."""
    # Katman: kaynak yapılandırma sınırı. Ad/adapter/config alır; izinli adapter ve sır güvenliğini doğrular.
    # Dönüş: veritabanındaki kaynak kimliği; gizli anahtarların kalıcı config'e yazılmasına izin verilmez.
    # Sır kontrolü iç içe alanlara iner; endpoint sorgusunda da token türü anahtarları kalıcılaştırmayı engeller.
    if connector_key not in _SOURCE_CONNECTORS:
        raise ValueError(
            f"'{connector_key}' bağlayıcısı kayıtlı değil. "
            "Önce register_source_connector ile adapter ekleyin."
        )
    if not isinstance(config, dict):
        raise ValueError("Kaynak yapılandırması JSON nesnesi olmalıdır.")
    sensitive_terms = ("secret", "password", "token", "api_key", "apikey", "authorization")

    # İç yardımcı: iç içe dict/list değerlerinde sır benzeri alan adlarını arar; headers_env istisnadır.
    # Dönüş: kimlik bilgisi saptandıysa True; değerleri değil yalnızca anahtar adlarını denetler.
    def contains_credential(value: Any) -> bool:
        """İç içe yapılandırmada sır benzeri alan adlarının bulunup bulunmadığını döndürür."""
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "headers_env":
                    continue
                if any(term in str(key).lower() for term in sensitive_terms):
                    return True
                if contains_credential(item):
                    return True
            return False
        if isinstance(value, list):
            return any(contains_credential(item) for item in value)
        return False

    if contains_credential(config):
        raise ValueError(
            "API anahtarlarını kaynak yapılandırmasına yazmayın; headers_env ile ortam değişkeni kullanın."
        )
    endpoint = config.get("endpoint")
    if isinstance(endpoint, str):
        parsed_endpoint = urlparse(endpoint)
        if any(
            any(term in key.lower() for term in sensitive_terms)
            for key, _value in parse_qsl(parsed_endpoint.query)
        ):
            raise ValueError("API kimlik bilgilerini URL sorgusuna kaydetmeyin.")
    return _register_source(conn, source_name, connector_key, config)


def list_registered_sources(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Etkin kayıtlı kaynakları görünen adlarına göre sıralı döndürür."""
    # Katman: kaynak okuma. DB bağlantısını alır; yalnızca etkin bağlayıcıları sözlük listesi döndürür.
    # Arayüz ve workflow için kaynak adlarını alfabetik sırada sunar.
    # Arayüz ve workflow için yalnızca etkin kaynakları adlarına göre sıralar.
    return [
        dict(row)
        for row in conn.execute(
            """
            SELECT source_id, source_name, connector_key, config, enabled, created_at
            FROM registered_sources
            WHERE enabled = 1
            ORDER BY source_name
            """
        ).fetchall()
    ]


def list_connector_keys() -> list[str]:
    """Kayıtlı bağlayıcı anahtarlarını belirli ve tutarlı sırada döndürür."""
    # Katman: adapter keşfi. Parametre almaz; bellekte kayıtlı bağlayıcı anahtarlarını sıralı döndürür.
    # Arayüze kaydedilmiş bağlayıcı türlerini deterministik sırada verir.
    return sorted(_SOURCE_CONNECTORS)


def _file_connector(
    conn: sqlite3.Connection, run_id: str, config: dict[str, Any]
) -> list[str]:
    """Yapılandırılmış JSON veya CSV dosyasını ürün kaydı olarak içe aktarır."""
    # Katman: dosya adapter'ı. SQLite bağlantısı, koşu kimliği ve path/format config'ini alır.
    # Dönüş: JSON/CSV içe aktarma yollarının eklediği ürün record_id listesi; desteklenmeyen format hata verir.
    # Dosya bağlayıcısı, uzantıya göre mevcut JSON/CSV içe aktarma yollarını çağırır.
    path = Path(str(config.get("path") or ""))
    if not path.is_file():
        raise FileNotFoundError(f"Kaynak dosyası bulunamadı: {path}")
    fmt = str(config.get("format") or path.suffix.lstrip(".")).lower()
    if fmt == "json":
        return import_products_from_json(conn, run_id, path)
    if fmt == "csv":
        return import_products_from_csv(conn, run_id, path)
    raise ValueError("Dosya kaynağı yalnızca JSON veya CSV olabilir.")


def _web_search_connector(
    conn: sqlite3.Connection, run_id: str, config: dict[str, Any]
) -> list[str]:
    """Ortak web arama bağlayıcısı üzerinden canlı ürün kanıtı toplar."""
    # Katman: web adapter'ı. Koşu config'inden sorgu/kaynak/kategori/sonuç sınırını çözer.
    # Dönüş: canlı toplayıcının eklediği kayıt kimlikleri; ortak adapter sözleşmesine uyar.
    # Canlı web toplamasını ortak adapter arayüzüyle çağırır.
    from web_collector import collect_live_market_data

    return collect_live_market_data(
        conn,
        run_id,
        str(config["query"]),
        int(config.get("max_results", 6)),
        selected_sources=config.get("selected_sources"),
        category=config.get("category"),
        analysis_criteria=config.get("analysis_criteria"),
        campaign_context=config.get("campaign_context"),
    )


def _api_response_path(payload: Any, response_path: str) -> Any:
    """JSON içindeki noktalı alan yolunu izleyerek karşılık gelen değeri bulur."""
    # Katman: API yanıt uyarlama. JSON payload ve noktalı alan yolu alır; ara değeri döndürür.
    # Sayısal yol bileşeni liste indeksi, diğer bileşenler nesne anahtarı olarak yorumlanır.
    # Noktalı yol bileşenlerini JSON nesneleri ve sayısal liste indekslerinde izler.
    value = payload
    for key in response_path.split(".") if response_path else []:
        if isinstance(value, dict):
            value = value.get(key)
        elif isinstance(value, list) and key.isdigit():
            index = int(key)
            value = value[index] if index < len(value) else None
        else:
            return None
    return value


# Katman: API taşıma güvenliği. urllib redirect davranışını kapatarak ilk endpoint sınırını korur.
class _NoRedirect(HTTPRedirectHandler):
    """API isteklerinde otomatik yönlendirmeyi devre dışı bırakan handler."""

    # Katman: HTTP güvenlik sınırı. API isteğinde yönlendirme hedefinin otomatik izlenmesini engeller.
    # Girdi: standart urllib redirect parametreleri; dönüş: None, böylece hedefe ikinci istek gönderilmez.
    # API yönlendirmelerini takip etmeyerek ilk HTTPS endpoint sınırını korur.
    def redirect_request(self, req, fp, code, msg, headers, new_url):
        """Yeni istek üretmeyerek yönlendirmeyi çağırana hata olarak bırakır."""
        # Standart redirect handler arayüzü için yeni istek üretmez; üst katman HTTP hatasını görür.
        return None


def _fetch_api_json(config: dict[str, Any]) -> Any:
    """Kimlik bilgisi içermeyen HTTPS adresinden boyutu sınırlı JSON yanıtı alır."""
    # Katman: dış API taşıma. HTTPS endpoint ve ortam değişkeni adıyla eşlenmiş başlıkları alır.
    # Dönüş: boyutu sınırlandırılmış JSON değeri; URL içi sır, yönlendirme ve hatalı yanıt reddedilir.
    # Yalnızca kimlik bilgisi içermeyen HTTPS adresini ve ortamdan alınan başlık sırlarını kullanır.
    endpoint = str(config.get("endpoint") or "").strip()
    parsed = urlparse(endpoint)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        raise ValueError("JSON API endpoint'i kimlik bilgisi içermeyen HTTPS URL olmalıdır.")

    params = config.get("params") or {}
    if not isinstance(params, dict):
        raise ValueError("API params alanı JSON nesnesi olmalıdır.")
    if params:
        query = urlencode(params, doseq=True)
        endpoint = urlunparse(
            parsed._replace(query="&".join(filter(None, (parsed.query, query))))
        )

    headers = {"Accept": "application/json"}
    headers_env = config.get("headers_env") or {}
    if not isinstance(headers_env, dict):
        raise ValueError("headers_env alanı HTTP başlıkları ve ortam değişkenleri eşlemesi olmalıdır.")
    # Gizli değer veritabanındaki yapılandırmada değil, çalışma ortamında tutulur.
    for header, environment_variable in headers_env.items():
        if not isinstance(header, str) or not isinstance(environment_variable, str):
            raise ValueError("headers_env anahtarları ve değerleri metin olmalıdır.")
        secret = os.getenv(environment_variable)
        if not secret:
            raise ValueError(
                f"API kimlik bilgisi ortam değişkeninde tanımlı değil: {environment_variable}"
            )
        headers[header] = secret

    request = Request(endpoint, headers=headers, method="GET")
    opener = build_opener(_NoRedirect())
    # Yanıt boyutu sınırı bellek kullanımını sınırlar; geçersiz JSON açıkça reddedilir.
    with opener.open(request, timeout=20) as response:
        raw_body = response.read(5 * 1024 * 1024 + 1)
    if len(raw_body) > 5 * 1024 * 1024:
        raise ValueError("API yanıtı 5 MB sınırını aşıyor.")
    try:
        return json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("JSON API geçerli UTF-8 JSON döndürmedi.") from exc


def _api_json_connector(
    conn: sqlite3.Connection, run_id: str, config: dict[str, Any]
) -> list[str]:
    """İzinli JSON API yanıtını ürün kayıtlarına dönüştürür."""
    # Katman: yetkili API adapter'ı. Alan eşlemesini ve response_path'i ortak ürün importuna uygular.
    # Dönüş: eklenen record_id listesi; yalnızca authorized=true olarak işaretlenmiş API çalıştırılır.
    # Yetkili API yanıtını alan eşlemesiyle ortak ham ürün şemasına dönüştürür.
    if config.get("authorized") is not True:
        raise ValueError(
            "Yalnızca kullanım izni bulunan API'ler için authorized=true ayarlayın."
        )
    payload = _fetch_api_json(config)
    response_path = str(config.get("response_path") or "")
    items = _api_response_path(payload, response_path)
    if not isinstance(items, list):
        raise ValueError("API response_path bir ürün listesine çözülmelidir.")
    field_mapping = config.get("field_mapping") or {"raw_title": "name"}
    if not isinstance(field_mapping, dict):
        raise ValueError("field_mapping JSON nesnesi olmalıdır.")
    source_name = str(
        config.get("source_name") or urlparse(config["endpoint"]).hostname
    )
    endpoint = str(config["endpoint"])
    normalized_items: list[dict[str, Any]] = []
    # Liste dışındaki öğeleri atlar; eşlenen alanları kaynak ve URL varsayılanlarıyla tamamlar.
    for item in items:
        if not isinstance(item, dict):
            continue
        normalized: dict[str, Any] = {}
        for normalized_key, api_key in field_mapping.items():
            if not isinstance(normalized_key, str) or not isinstance(api_key, str):
                raise ValueError("field_mapping alan adları metin olmalıdır.")
            if api_key in item:
                normalized[normalized_key] = item[api_key]
        normalized.setdefault("source_name", source_name)
        normalized.setdefault("source_url", endpoint)
        normalized_items.append(normalized)
    return import_products_from_list(
        conn,
        run_id,
        normalized_items,
        default_source_name=source_name,
        default_source_url=endpoint,
    )


# Varsayılan adapter'lar kayıt anında tek bir anahtar tablosuna bağlanır.
register_source_connector("file", _file_connector)
register_source_connector("web_search", _web_search_connector)
register_source_connector("api_json", _api_json_connector)


def collect_selected_sources(
    conn: sqlite3.Connection,
    run_id: str,
    query: str,
    selected_sources: list[str],
    *,
    category: str | None = None,
    max_results: int = 6,
    analysis_criteria: str | None = None,
    campaign_context: str | None = None,
) -> list[str]:
    # Katman: kaynak orkestrasyonu. Seçili adları, sorgu/kategori ve sonuç sınırını alır.
    # Dönüş: adapter ve web aramasının ürettiği record_id'ler; seçilmeyen kayıtlı kaynaklar çalıştırılmaz.
    """Run selected persisted connectors and legacy domain-filtered web searches."""
    # Seçilen adları kayıtlı adapter'lara veya alan adı filtresiyle canlı aramaya yönlendirir.
    selected_sources = list(
        dict.fromkeys(
            source.strip()
            for source in (selected_sources or [])
            if isinstance(source, str) and source.strip()
        )
    )
    if not selected_sources:
        selected_sources = ["Canlı Web Araması"]
    definitions = {
        row["source_name"]: row for row in list_registered_sources(conn)
    }
    record_ids: list[str] = []
    web_domains: list[str] = []
    search_requested = False
    # Her kaynak için yapılandırmayı çözüp adapter'ın kayıt kimliği sözleşmesini doğrular.
    for source_name in selected_sources:
        source = definitions.get(source_name)
        if source is not None:
            connector = _SOURCE_CONNECTORS.get(source["connector_key"])
            if connector is None:
                raise RuntimeError(
                    f"Kaynak adapter'i kayıtlı değil: {source['connector_key']}"
                )
            config = json.loads(source["config"] or "{}")
            if not isinstance(config, dict):
                raise ValueError(f"Kaynak yapılandırması nesne değil: {source_name}")
            config.setdefault("query", query)
            config.setdefault("category", category)
            config.setdefault("max_results", max_results)
            if source["connector_key"] == "web_search":
                config.setdefault("analysis_criteria", analysis_criteria)
                config.setdefault("campaign_context", campaign_context)
            connector_record_ids = connector(conn, run_id, config)
            if not isinstance(connector_record_ids, list) or any(
                not isinstance(record_id, str) for record_id in connector_record_ids
            ):
                raise TypeError(
                    f"Kaynak adapter'i kayıt kimlikleri listesi döndürmeli: {source_name}"
                )
            record_ids.extend(connector_record_ids)
        elif source_name.strip().lower() in {
            "canlı web araması",
            "web araması",
            "web search",
        }:
            search_requested = True
        else:
            # Kısa mağaza takma adları alan adına çevrilir; özel adlar filtre değeri olarak korunur.
            site_domain, _display_name = resolve_site_name(source_name)
            web_domains.append(site_domain)

    web_domains = list(dict.fromkeys(web_domains))
    if search_requested or web_domains:
        record_ids.extend(
            _web_search_connector(
                conn,
                run_id,
                {
                    "query": query,
                    "max_results": max_results,
                    "selected_sources": web_domains or None,
                    "category": category,
                    "analysis_criteria": analysis_criteria,
                    "campaign_context": campaign_context,
                },
            )
        )
    if selected_sources and not record_ids:
        logger.warning(
            "Seçilen kaynaklardan kayıt alınamadı: run_id=%s sorgu=%r kaynaklar=%s",
            run_id,
            query,
            selected_sources,
        )
    return record_ids


def _pick_first(row: dict[str, Any], keys: list[str], default: Any = None) -> Any:
    """Aday alan adları içinden ilk mevcut ve boş olmayan değeri seçer."""
    # Katman: kaynak alan normalizasyonu. Satır, alan adı adayları ve varsayılanı alır.
    # Dönüş: ilk mevcut ve boş olmayan değer; kaynaklar arası isim farkını tek şemaya indirger.
    # Farklı kaynak şemalarındaki eşdeğer alan adlarından ilk dolu değeri seçer.
    for key in keys:
        if key in row and row[key] is not None and str(row[key]).strip() != "":
            return row[key]
    return default


def _parse_price(value: Any) -> float | None:
    """Yerel TL sayı biçimlerini pozitif, sonlu bir float değerine dönüştürür."""
    # Katman: veri dönüşümü. Metin/sayısal fiyatı alır; pozitif ve sonlu float veya None döndürür.
    # Yerel binlik/ondalık ayraçları ayrıştırılamazsa güvenli biçimde fiyatı boş bırakır.
    # Para birimi işaretlerini ayıklar ve yerel ondalık/binlik ayraçlarını sayıya çevirir.
    if value is None or str(value).strip() == "":
        return None
    if isinstance(value, (int, float)):
        try:
            price = float(value)
        except OverflowError:
            return None
        return price if math.isfinite(price) and 0 < price <= 10_000_000 else None
    raw_value = str(value).strip()
    try:
        numeric_value = float(raw_value)
        if math.isfinite(numeric_value) and 0 < numeric_value <= 10_000_000:
            return numeric_value
    except ValueError:
        pass
    cleaned = re.sub(r"[^0-9.,+-]", "", raw_value)
    # İki ayraç varsa en sağdaki ayraç ondalık işaret kabul edilir.
    if "," in cleaned and "." in cleaned:
        # İki ayraç birlikteyse son görülen ayraç ondalık kabul edilir; diğeri binliktir.
        decimal_separator = "," if cleaned.rfind(",") > cleaned.rfind(".") else "."
        grouping_separator = "." if decimal_separator == "," else ","
        trailing_digits = len(cleaned.rsplit(decimal_separator, 1)[1])
        if trailing_digits <= 2:
            cleaned = cleaned.replace(grouping_separator, "")
            if decimal_separator == ",":
                cleaned = cleaned.replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "").replace(".", "")
    elif "," in cleaned or "." in cleaned:
        # Tek ayraçta son grup üç basamaklıysa binlik, aksi durumda ondalık ayracı sayılır.
        separator = "," if "," in cleaned else "."
        groups = cleaned.split(separator)
        if len(groups) > 2 or len(groups[-1]) == 3:
            cleaned = "".join(groups)
        else:
            cleaned = "".join(groups[:-1]) + "." + groups[-1]
    try:
        price = float(cleaned)
        return (
            price
            if math.isfinite(price) and 0 < price <= 10_000_000
            else None
        )
    except ValueError:
        return None


def _parse_rating(value: Any) -> int | None:
    """Yorum puanını 1–5 aralığında tam sayıya normalize eder."""
    if value is None or str(value).strip() == "":
        return None
    try:
        raw_rating = str(value).strip().replace(",", ".")
        match = re.search(r"[-+]?\d+(?:\.\d+)?", raw_rating)
        if not match:
            return None
        rating = float(match.group())
        if not math.isfinite(rating) or rating < 0:
            return None
        # 5 üstündeki makul puanlar yüzde/100 ölçeği kabul edilip 5'lik ölçeğe çevrilir.
        if rating > 5 and rating <= 100:
            rating /= 20
        if rating <= 0 or rating > 5:
            return None
        return min(5, int(math.floor(rating + 0.5)))
    except (TypeError, ValueError, OverflowError):
        return None


def _parse_average_rating(value: Any) -> float | None:
    """0–5, 0–100 veya yüzde gösterimindeki ortalama puanı 0–5'e dönüştürür."""
    # Katman: ürün puanı dönüşümü. Kaynak puanını 0–5 aralığında float'a çevirir veya None döndürür.
    # Ürün ortalama puanını 0–5 aralığında sayısal değere çevirir.
    if value is None or str(value).strip() == "":
        return None
    try:
        raw_rating = str(value).strip().replace(",", ".")
        match = re.search(r"[-+]?\d+(?:\.\d+)?", raw_rating)
        if not match:
            return None
        rating = float(match.group())
        if not math.isfinite(rating) or rating < 0:
            return None
        if rating > 5 and rating <= 100:
            rating /= 20
        return rating if 0 <= rating <= 5 else None
    except (TypeError, ValueError, OverflowError):
        return None


def import_products_from_list(
    conn: sqlite3.Connection,
    run_id: str,
    items: list[dict[str, Any]],
    default_source_name: str = "Dosya İçe Aktarımı",
    default_source_url: str = "local://file-import",
) -> list[str]:
    """Ürün sözlüklerini ortak biçime getirir, ürün ve yorum verilerini saklar."""
    # Katman: ortak içe aktarma. Ürün sözlüğü listesi ve kaynak varsayılanlarını alır.
    # Dönüş: eklenen record_id listesi; normalize ürün alanlarına ek olarak geçerli yorumları bağlar.
    # Kaynak alan adlarını ortak ürün alanlarına normalize edip ürün ve yorumları ekler.
    inserted_ids: list[str] = []

    # Her ürün satırında eşdeğer alan adlarını ve varsayılan kaynak bilgilerini çözer.
    for item in items:
        source_name = str(
            _pick_first(item, ["source_name", "source", "kaynak"], default_source_name)
        ).strip()
        source_url = str(
            _pick_first(item, ["source_url", "url", "link"], default_source_url)
        ).strip()
        raw_title = str(
            _pick_first(item, ["raw_title", "title", "urun_adi", "product_name"], "")
        )
        price = _parse_price(_pick_first(item, ["price", "fiyat"]))
        raw_brand = _pick_first(item, ["raw_brand", "brand", "marka"])
        raw_model = _pick_first(item, ["raw_model", "model"])
        raw_variant = _pick_first(item, ["raw_variant", "variant", "varyant"])
        raw_category = _pick_first(item, ["raw_category", "category", "kategori"])
        rating_avg = _parse_average_rating(
            _pick_first(item, ["rating_avg", "average_rating", "puan_ortalamasi"])
        )
        review_count_value = _pick_first(
            item, ["review_count", "yorum_sayisi", "rating_count"]
        )
        try:
            review_count = max(0, int(review_count_value)) if review_count_value is not None else None
        except (TypeError, ValueError):
            review_count = None
        currency = str(
            _pick_first(item, ["currency", "para_birimi"], "TRY")
        ).strip() or "TRY"
        stock_status = str(
            _pick_first(item, ["stock_status", "stock", "stok_durumu"], "unknown")
        ).strip() or "unknown"

        # Normalize edilen ürün, mevcut veritabanı kayıt fonksiyonu üzerinden saklanır.
        rec_id = insert_raw_product(
            conn=conn,
            run_id=run_id,
            source_name=source_name,
            source_url=source_url,
            raw_title=raw_title,
            price=price,
            raw_brand=str(raw_brand).strip() if raw_brand is not None else None,
            raw_model=str(raw_model).strip() if raw_model is not None else None,
            raw_variant=str(raw_variant).strip() if raw_variant is not None else None,
            raw_category=str(raw_category).strip() if raw_category is not None else None,
            currency=currency,
            stock_status=stock_status,
            rating_avg=rating_avg,
            review_count=review_count,
            fetched_at=str(item["fetched_at"]) if item.get("fetched_at") else None,
        )
        inserted_ids.append(rec_id)
        # Tek yorum, yorum listesi veya satıra gömülü yorum biçimlerini ortaklaştırır.
        reviews = item.get("reviews")
        if isinstance(reviews, dict):
            reviews = [reviews]
        elif not isinstance(reviews, list):
            reviews = [item]
        # Boş/uygunsuz yorumları atlar; geçerli yorumları ürün kaydına bağlar.
        for review in reviews:
            if not isinstance(review, dict):
                continue
            review_text = str(
                _pick_first(
                    review, ["review_text", "review", "comment", "yorum"], ""
                )
            ).strip()
            if not review_text:
                continue
            review_url = str(
                _pick_first(
                    review, ["source_url", "url", "link"], source_url
                )
            ).strip()
            review_aspects = _pick_first(
                review, ["extracted_aspects", "aspects"], []
            )
            insert_product_review(
                conn,
                rec_id,
                None,
                source_name,
                review_url,
                review_text,
                _parse_rating(_pick_first(review, ["rating", "puan"])),
                (
                    str(review["review_date"])
                    if review.get("review_date")
                    else None
                ),
                review_aspects if isinstance(review_aspects, list) else [],
            )

    return inserted_ids


def import_products_from_json(
    conn: sqlite3.Connection,
    run_id: str,
    file_path: str | Path,
    default_source_name: str = "JSON Dosyası",
) -> list[str]:
    """Desteklenen ürün listesi JSON biçimlerini ortak içe aktarıcıya iletir."""
    # Katman: JSON dosya içe aktarma. DB, koşu ve dosya yolunu alır; ortak importer'ın ID listesini döndürür.
    # JSON listesi veya yaygın ürün listesi anahtarlarını kabul eder.
    path = Path(file_path)
    data = json.loads(path.read_text(encoding="utf-8"))

    # JSON doğrudan liste olabilir veya {"products": [...]} / {"items": [...]} şeklinde gelebilir
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        items = data.get("products") or data.get("items") or data.get("records") or []
    else:
        raise ValueError("JSON dosyası ürün listesi veya nesne içermelidir.")

    return import_products_from_list(
        conn=conn,
        run_id=run_id,
        items=items,
        default_source_name=default_source_name,
        default_source_url=f"file://{path.resolve()}",
    )


def import_products_from_csv(
    conn: sqlite3.Connection,
    run_id: str,
    file_path: str | Path,
    default_source_name: str = "CSV Dosyası",
    delimiter: str = ",",
) -> list[str]:
    """CSV satırlarını sözlük olarak okuyup ortak içe aktarıcıya iletir."""
    # Katman: CSV dosya içe aktarma. DB, koşu, path ve ayırıcıyı alır; ortak importer'ın ID listesini döndürür.
    # BOM içerebilen CSV başlıklarını DictReader ile alan sözlüğüne dönüştürür.
    path = Path(file_path)
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter=delimiter)
        items = [dict(row) for row in reader]

    return import_products_from_list(
        conn=conn,
        run_id=run_id,
        items=items,
        default_source_name=default_source_name,
        default_source_url=f"file://{path.resolve()}",
    )


def import_reviews_from_json(
    conn: sqlite3.Connection,
    default_record_id: str,
    default_canonical_id: str | None,
    file_path: str | Path,
    default_source_name: str = "Yorum JSON",
) -> list[str]:
    """Yorum JSON'unu yükler ve geçerli yorumları seçili ürün kaydına bağlar."""
    # Katman: yorum dosyası içe aktarma. Varsayılan ürün/kaynak ile JSON yorumlarını alır.
    # Dönüş: eklenen review_id listesi; yorum URL'si, puanı ve tarih metaverisini kayıtla ilişkilendirir.
    # JSON yorum listesini seçili varsayılan ürün ve kanonik kimliklerle eşler.
    path = Path(file_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    reviews = data if isinstance(data, list) else (data.get("reviews") or data.get("items") or [])

    inserted_review_ids: list[str] = []
    for rev in reviews:
        review_text = str(_pick_first(rev, ["review_text", "text", "comment", "yorum"], "")).strip()
        if not review_text:
            continue

        record_id = str(_pick_first(rev, ["record_id"], default_record_id))
        canonical_id = _pick_first(rev, ["canonical_id"], default_canonical_id)
        source_name = str(_pick_first(rev, ["source_name", "source", "kaynak"], default_source_name))
        source_url = str(_pick_first(rev, ["source_url", "url"], f"file://{path.resolve()}"))
        rating = _parse_rating(_pick_first(rev, ["rating", "score", "puan"]))
        review_date = _pick_first(rev, ["review_date", "date", "tarih"])
        aspects = rev.get("extracted_aspects") or rev.get("aspects") or []

        rid = insert_product_review(
            conn=conn,
            record_id=record_id,
            canonical_id=str(canonical_id) if canonical_id else None,
            source_name=source_name,
            source_url=source_url,
            review_text=review_text,
            rating=rating,
            review_date=str(review_date) if review_date else None,
            aspects=aspects if isinstance(aspects, list) else [],
        )
        inserted_review_ids.append(rid)

    return inserted_review_ids