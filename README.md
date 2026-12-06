# E-Ticaret Pazar Araştırma Otomasyonu

Python 3.10+ ile sanal ortam oluşturup bağımlılıkları yükleyin:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

`.env.example` dosyasını `.env` adıyla kopyalayın ve kullanacağınız LLM
sağlayıcısının API anahtarını girin. Gemini için `GEMINI_API_KEY`, OpenAI için
`LLM_PROVIDER=openai` ve `OPENAI_API_KEY` kullanın. `.env` gizli anahtar içerir;
repoya eklemeyin. Anahtar olmadan da temel yerel/fallback akışları kullanılabilir.

Araştırmayı komut satırından başlatın:

```powershell
python main.py "Samsung Galaxy S24"
```

Streamlit arayüzünü başlatın:

```powershell
python -m streamlit run ui_app.py
```

Temel testleri ağ veya harici API çağrısı olmadan çalıştırın:

```powershell
python -m unittest discover
```
