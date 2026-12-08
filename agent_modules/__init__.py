"""Agent işlevlerini sorumluluk modüllerine yükleyen ve ortak ad alanını uyumlu tutan paket."""

# Alt modüller import sırasıyla yüklenir; bağımlı ajanlar temel yardımcıların ardından gelir.
from . import helpers, collector, product_agent, pricing_agent, review_agent, agent_classes

# Eski agents.py içindeki fonksiyonlar aynı global ad alanını paylaşıyordu; ortak semboller çağrı anında korunur.
_AGENT_MODULES = (helpers, collector, product_agent, pricing_agent, review_agent, agent_classes)
_AGENT_SHARED_SYMBOLS = {}
for _agent_module in _AGENT_MODULES:
    _AGENT_SHARED_SYMBOLS.update(
        {name: value for name, value in vars(_agent_module).items() if not name.startswith("__")}
    )
for _agent_module in _AGENT_MODULES:
    _agent_module.__dict__.update(_AGENT_SHARED_SYMBOLS)
