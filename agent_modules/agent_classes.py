"""Uzman ajan sınıflarını alan işlevlerine bağlayan uyumlu sınıf arayüzlerini tanımlar."""

from . import helpers as _helpers
# Eski agents.py tek modülündeki ortak import ve yardımcı adlarını bu alt modüle taşır.
globals().update({name: value for name, value in vars(_helpers).items() if not name.startswith("__")})

class ProductCategoryAgent:
    """Ürün temizleme, eşleştirme ve kategori analizi için uyumluluk cephesi."""
    # Ajan örneği aynı bağlantıyı sonraki run()/clean_and_match() çağrılarında kullanır.
    # Girdi: açık SQLite bağlantısı; dönüş: bağlantıyı saklayan ürün/kategori ajanı örneği.
    def __init__(self, conn: sqlite3.Connection):
        """Bu ajan örneğinin kullanacağı veritabanı bağlantısını bağlar."""
        # Yeni bağlantı açmadan workflow tarafından verilen bağlantıyı kullanır.
        self.conn = conn

    # Girdi: koşu kimliği; dönüş: temizlenmiş/eşleştirilmiş kayıt listesi.
    # Workflow temizleme ve eşleştirme fonksiyonlarını aynı ajan bağlantısıyla art arda çağırır.
    def clean_and_match(self, run_id: str) -> list[dict]:
        """Araştırma koşusuna ait kayıtları temizler ve eşleştirir."""
        # Kayıt normalizasyonu ve kanonik ürün eşleştirmesini ardışık uygular.
        clean_records(self.conn, run_id)
        return match_records(self.conn, run_id)

    # Girdi: koşu kimliği; dönüş: ürün-kategori rapor ID'si.
    # Rapor üretimini fonksiyon tabanlı uzman ajanına yönlendirir.
    def run(self, run_id: str) -> str:
        """Ürün-kategori analizini çalıştırır ve rapor kimliğini döndürür."""
        # Analiz ve rapor yazma mantığı, mevcut ortak ajan fonksiyonunda kalır.
        return run_product_category_agent(self.conn, run_id)


# Katman: uzman ajan cephe sınıfı. Bağlantıyı örnekte tutup koşu bazlı fiyat raporunu sunar.
class PriceCompetitorAgent:
    """Kaynak bağlantılı fiyat karşılaştırması için uyumluluk cephesi."""
    # Fiyat karşılaştırma ajanına kullanılacak SQLite bağlantısını bağlar.
    # Girdi: SQLite bağlantısı; dönüş: bu bağlantıyı saklayan ajan örneği.
    def __init__(self, conn: sqlite3.Connection):
        """Bu ajan örneğinin kullanacağı veritabanı bağlantısını bağlar."""
        # Aynı bağlantı run() çağrılarında doğrudan kullanılır.
        self.conn = conn

    # Girdi: koşu kimliği; dönüş: fiyat ajanının oluşturduğu veya güncellediği rapor ID'si.
    # Asıl karşılaştırma ve kanıt bağlama run_price_competitor_agent içinde yapılır.
    def run(self, run_id: str) -> str:
        """Fiyat karşılaştırmasını çalıştırır ve rapor kimliğini döndürür."""
        # Bu cephe fiyatlama işlemi yapmaz; yalnızca rapor analizini çağırır.
        return run_price_competitor_agent(self.conn, run_id)


# Katman: uzman ajan cephe sınıfı. Bağlantıyı örnekte tutup RAG yorum raporunu sunar.
class ReviewDemandAgent:
    """Kanıta dayalı yorum analizi için uyumluluk cephesi."""
    # Yorum ve talep ajanına kullanılacak SQLite bağlantısını bağlar.
    # Girdi: SQLite bağlantısı; dönüş: bu bağlantıyı saklayan ajan örneği.
    def __init__(self, conn: sqlite3.Connection):
        """Bu ajan örneğinin kullanacağı veritabanı bağlantısını bağlar."""
        # Aynı bağlantı RAG kanıtı sorgusu ve rapor kaydı için yeniden kullanılır.
        self.conn = conn

    # Girdi: koşu kimliği; dönüş: RAG yorum ajanının oluşturduğu veya güncellediği rapor ID'si.
    # Asıl kanıt toplama ve özetleme run_review_demand_rag_agent içinde yapılır.
    def run(self, run_id: str) -> str:
        """Yorum analizini çalıştırır ve rapor kimliğini döndürür."""
        # İnsan incelemesi bekleyen rapor sürümünü güncelleme kuralı hedef fonksiyondadır.
        return run_review_demand_rag_agent(self.conn, run_id)
