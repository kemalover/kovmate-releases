# kovmate (Python gerektirmeyen deneme sürümü)

**Sürüm 27.01.1** · Linux + Windows (64 bit, x86-64) · [English](README.en.md)

Kanal geçişi yapabilen klavye ve fareyi bilgisayarlar arasında geçirir; isterseniz monitörlerin girişini de aynı anda değiştirir.
Bu paket, kovmate'in tek program dosyası olan **deneme sürümüdür**: Python gerekmez, kurulum internete çıkmaz. Uygulama, komutlar ve
yapılandırma dosyaları Python sürümüyle aynıdır.

## Kurulum

Zip'i **boş bir klasöre** çıkarın (zip'in içinden çalışmaz). Kurulum sayfası tarayıcıda açılır; **Kur**'a basın.

- **Windows:** `Install-Windows.cmd`'ye çift tıklayın. Yönetici izni gerekmez.
- **Linux:** `Install-Linux.sh`'e sağ tıklayıp **Program Olarak Çalıştır**'ı seçin. Aygıt izinleri için sudo şifresi istenir.

Komut satırından (Linux'ta `sudo` olmadan):

```
bash scripts/install-linux.sh [--lang en] [--channel 1|2|3]
powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 [-Lang en] [-Channel 1]
```

**Windows uyarısı:** program dosyaları henüz imzalı değildir. Windows ya da güvenlik yazılımı tanınmayan program uyarısı
gösterebilir; şirket bilgisayarında çalışmasına izin verilmeyebilir. Bu durumda kararı bilgisayarı yöneten kişiye bırakın;
Python sürümünü kullanmaya devam edebilirsiniz.

## Python sürümü kuruluysa

Aynı kurulum onun üstüne kurar (26.12 sürümünden geçilir; daha eskiyse önce Python sürümünü 26.12'ye güncelleyin). Python sürümünün
servisi durdurulur, program dosyaları silinir. Yapılandırma ve ayarlar aynen kalır; önce
`config_backup/before_v27.01.1_<tarih>/` klasörüne kopyalanır. Klavye, fare ve ortak klasör başka bilgisayarlardaki Python sürümüyle
birlikte çalışır; bütün bilgisayarları aynı anda değiştirmeniz gerekmez.

## Python sürümüne dönmek

Yapılandırma iki yönde de korunur.

1. Bu sürümü kaldırın: `kovmate uninstall` (yapılandırma kalır). Windows'ta Başlat menüsü → kovmate → Uninstall kovmate de olur; “Ayarları
   ve yapılandırma geçmişini de sil” kutusunu işaretlemeyin.
2. Python sürümünün **ilk kurulum** paketini (`kovmate-setup-v…zip`) kurun:
   <https://kemalover.github.io/kovmate-releases/>

Windows'ta kaldırmadan üstüne kurulursa da Python sürümü çalışır: bu sürümün servisi birkaç saniye içinde kendiliğinden kapanır, `kovmate`
komutu Python sürümünü açar. Kullanılmayan `kovmate.exe` ve `kovmatew.exe` program klasöründe kalır.

## Güncelleme ve kaldırma

- **Güncelleme:** uygulamada **Sistem → Hakkında → Güncelle** ya da yeni zip'i boş bir klasöre çıkarıp kurulumu yeniden çalıştırın.
  Bu sürüm yalnız kendi güncellemelerini alır, Python sürümüne kendiliğinden dönmez. Kapalı ağda: indirme sitesinin `rust/`
  klasörünü kendi sunucunuza ya da paylaşılan klasöre kopyalayın, **Özel kaynak** olarak o yeri yazın.
- Paket kurulu sürümden eskiyse kurulum durur (çıkış kodu 3); yine de kurmak için `--force` / `-Force`.
- **Kaldırma:** `kovmate uninstall`; `--purge` yapılandırmayı ve geçmişini de siler.

## Kullanım

Uygulamayı Başlat / uygulama menüsünden ya da `kovmate setup` ile açın. İlk kurulumda **Masamı kur** adımları açılır. Komutların
listesi: `kovmate --help`. Bir sorun olursa: Sistem → Servis ve Tanılama → Tanılama → **Kısa tanı** ya da **Tam tanı**.

| Pakette | İçinde |
|---|---|
| `bin/` | Program: `kovmate` (Linux), `kovmate.exe` ve penceresiz `kovmatew.exe` (Windows) |
| `scripts/` | Kurulum betikleri |
| `data/` | Kurulum sayfası, uygulama arayüzü, dil dosyası, udev/systemd dosyaları, GNOME eklentisi |
| `examples/` | Örnek yapılandırma dosyaları; program bunları kullanmaz |
