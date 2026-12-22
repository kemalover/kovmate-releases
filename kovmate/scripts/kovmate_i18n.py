"""kovmate: dil desteği (Türkçe / İngilizce).

Kaynak metinler Türkçedir; İngilizce karşılıkları lang.tr_en.json içindedir (anahtar: Türkçe metin).
Dil config'te seçilir:  [general] language = "tr" | "en"  (ortak.toml; varsayılan "tr").
KOVMATE_LANG ortam değişkeni config'i geçersiz kılar.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def data_file(name):
    """Veri dosyasının yolu. Kurulu programda dosyalar yan yanadır; kurulum paketinde ve
    depoda betikler scripts/, veri dosyaları data/ altındadır."""
    for d in (HERE, os.path.join(os.path.dirname(HERE), "data")):
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return os.path.join(HERE, name)


CATALOG_NAME = "lang.tr_en.json"
CATALOG = data_file(CATALOG_NAME)
LANGS = ("tr", "en")
_lang = "tr"
_cat = None


def _catalog():
    global _cat
    if _cat is None:
        try:
            with open(CATALOG, encoding="utf-8") as f:
                _cat = json.load(f)
        except (OSError, ValueError):
            _cat = {}
    return _cat


def normalize(lang):
    lang = str(lang or "").strip().lower()
    return "en" if lang.startswith("en") else "tr"


def set_language(lang):
    """Dili ayarlar; ortam değişkeni varsa o geçerlidir. Dönüş: geçerli dil."""
    global _lang
    env = os.environ.get("KOVMATE_LANG")
    _lang = normalize(env if env else lang)
    return _lang


def language():
    return _lang


def T(text):
    """Metni geçerli dile çevirir (Türkçe kaynak metin anahtardır)."""
    if _lang == "tr":
        return text
    return _catalog().get(text, text)


def catalog():
    return dict(_catalog())
