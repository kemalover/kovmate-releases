<a id="top"></a>

<p><picture><source media="(prefers-color-scheme: dark)" srcset="data/icons/kovmate-logo-text-dark.svg"><img src="data/icons/kovmate-logo-text.svg" alt="KoVMaTe" height="72"></picture></p>

# kovmate

**Sürüm 27.01.1** · Linux + Windows · Ağ gerekmez · [English](README.en.md)

Kanal geçişi yapabilen klavye ve fareyi, her bilgisayardaki **USB alıcısı** ya da
**Bluetooth** bağlantısı (karışık da olur) üzerinden kanallar (1–3) arasında geçirir; isterseniz **monitörlerin girişini** de aynı anda
değiştirir. Bilgisayarların birbirini görmesine gerek yoktur.

| Ne yapar | Nasıl tetiklenir |
|---|---|
| Klavye ve fareyi başka bilgisayara geçirir | Ekran kenarı / köşesi, kısayol tuşu, klavyedeki Hızlı Geçiş tuşları |
| Monitörlerin girişini (DisplayPort / HDMI) değiştirir | Aynı tetikleyiciler ya da yalnız monitör kısayolu |

<a id="hizli-baslangic"></a>

## Hızlı başlangıç

1. **Hazırlık:** klavye ve fare her bilgisayara eşlenmiş olsun (Hızlı Geçiş 1, 2, 3 tuşlarının her biri bir bilgisayar;
   USB alıcısı ya da Bluetooth).
2. **Kurun:** son sürümü [indirme sayfasından](https://kemalover.github.io/kovmate-releases/) alın, zip'i her
   bilgisayarda bir klasöre çıkarın; Windows'ta `Install-Windows.cmd`'ye çift tıklayın, Linux'ta
   `Install-Linux.sh`'e sağ tıklayıp **Program Olarak Çalıştır**'ı seçin. Kurulum sayfası tarayıcıda açılır, **Kur**'a basın.
3. **Ayarlayın:** kurulum bitince **kovmate** uygulaması **Masamı kur** adımlarıyla açılır: bu bilgisayar, diğer
   bilgisayarlar, monitörler, nasıl geçileceği (ekran kenarı, Hızlı Geçiş tuşları, fare). Son adımda **Kaydet ve bitir**'e basın.
   Aynı ayarlar sonra menüdeki **Masamı düzenle** sayfasında durur.
4. **Diğer bilgisayarlara taşıyın:** **Dosyalar ve Aktarma → Yapılandırmayı yedekle** ile tek bir `.json` dosyası alın; diğer
   bilgisayarda **Masamı kur** ekranında **Yapılandırmayı içe aktar** ile seçin.
5. **Kullanın:** imleci tanımladığınız kenara götürün ya da Hızlı Geçiş tuşuna basın; klavye, fare ve monitörler birlikte geçer.
   Ana sayfa masanızın o anki hâlini gösterir; bir monitöre tıklayarak da geçebilirsiniz.

Aşağıdaki bölümler başvuru içindir: ayrıntılı ayarlar, komut satırı ve yapılandırma dosyası. Bir şey ters giderse:
[Hata ayıklama](#hata-ayiklama).

---

<a id="icindekiler"></a>

## İçindekiler

| Bölüm | İçinde ne var |
|---|---|
| **[Hızlı başlangıç](#hizli-baslangic)** | Beş adımda kurup kullanmaya başlamak |
| **1. [Genel bakış](#genel-bakis)** | [Nasıl çalışır](#nasil-calisir) |
| **2. [Kurulum ve bakım](#kurulum)** | [Linux](#kurulum-linux) · [Windows](#kurulum-windows) · [Güncelleme](#guncelleme) · [Kaldırma](#kaldirma) |
| **3. [Kullanım](#kullanim)** | [Uygulama (kovmate)](#ayar-uygulamasi) · [Uçan pano](#ucan-pano) · [Servisi yönetme](#servis) · [Klavye/fare komutları](#cihaz-komutlari) · [Monitör komutları](#monitor-komutlari) |
| **4. [Yapılandırma](#yapilandirma)** | [Yapılandırma dosyaları](#config-dosyasi) · [Yeni bilgisayar](#yeni-bilgisayar) · [Yapılandırma geçmişi](#gecmis) · [Genel ayarlar](#genel-ayarlar) · [Dil](#dil) · [Bölgeler](#bolgeler) · [Kısayollar](#kisayollar) · [Hızlı Geçiş tuşları](#switch-keys) · [Monitörler](#monitorler) |
| **5. [Sorunlar](#sorunlar)** | [Hata ayıklama](#hata-ayiklama) · [Sorun giderme](#sorun-giderme) |

---

<a id="genel-bakis"></a>

## 1. Genel bakış

Desteklenen sistemler: Linux (Ubuntu 20.04 → 26.04, GNOME Wayland/X11; X11 ve Hyprland
kısmen) ve Windows 10/11.

<a id="nasil-calisir"></a>

### Nasıl çalışır

1. Her bilgisayarda küçük bir servis imleç konumunu ~30 ms'de bir okur, kısayolları ve
   alıcı bildirimlerini dinler.
2. Bir tetik olunca servis kendi alıcısı üzerinden klavyeye ve fareye HID++ 2.0
   `CHANGE_HOST.setCurrentHost(kanal-1)` komutunu gönderir.
3. Cihazlar hedef kanala, yani o bilgisayarın alıcısına bağlanır. Orada çalışan servis
   aynı şekilde kendi tetiklerini izler.
4. Geri sekmeyi önlemek için geçişten sonra imleç tüm bölgelerin **dışına çıkmadan**
   yeni kenar geçişi yapılmaz.

> **Ön koşul:** Klavye ve fare her bilgisayara eşlenmiş olmalı: USB alıcısıyla (üreticinin
> eşleme programıyla) ya da Bluetooth ile. Örnek yerleşim, soldan sağa:
> **Linux (kanal 2) | Windows (kanal 1) | Windows 2 (kanal 3)**

<a id="bluetooth"></a>

**Bluetooth ve karışık kullanım:** Cihaz bir bilgisayara alıcı olmadan, doğrudan
Bluetooth ile bağlıysa servis onu kendi HID++ arayüzünden bulur (cihaz numarası `0xFF`) ve
aynı `CHANGE_HOST` komutunu oradan gönderir. Her kanal ayrı eşlendiği için
karışık kullanım da olur: örneğin kanal 1'de (Windows) USB alıcısı, kanal 2'de (Ubuntu)
Bluetooth. Komut her zaman cihazın o an bağlı olduğu bilgisayardan gider; her bilgisayar
cihazı kendi bağlantı yolundan bulması yeter. Bluetooth cihazı başka bilgisayara geçince
o bilgisayarda görünmez olur; geri gelince servis birkaç saniye içinde yeniden bulur.
Yalnız alıcı kullanılsın isterseniz `config_<Ad>.toml`'da `[devices]` altına
`bluetooth = false` yazın. Linux'ta Bluetooth cihazlarına erişim için udev kuralı
genişletildi: eski sürümden güncellemeden sonra cihazın Bluetooth bağlantısını bir kez kesip yeniden
bağlayın. Windows'ta Bluetooth (özellikle BLE) üzerinden HID++ erişimi gerçek cihazla henüz
denenmedi.

Her tetikleyiciye isteğe bağlı olarak **monitörler** de bağlanabilir. Monitörün giriş kaynağı
DDC/CI ile değiştirilir; monitörlerin arkasındaki tuşlara gerek kalmaz. Bkz.
[Monitörler](#monitorler).

[↑ İçindekiler](#icindekiler)

---

<a id="kurulum"></a>

## 2. Kurulum ve bakım

Son sürüm indirme sayfasında: **<https://kemalover.github.io/kovmate-releases/>**. Kurulum paketi (`kovmate-setup-v27.01.1.zip`) Windows ve Linux içindir ve
internetsiz kurulur; `archive/` altındaki küçük zip'ler kurulu kovmate'i güncellemek içindir. Zip'i bir klasöre çıkarın (zip'in içinden çalışmaz) ve en üstteki başlatıcıyı çalıştırın:
Windows'ta **`Install-Windows.cmd`**'ye çift tıklayın, Linux'ta **`Install-Linux.sh`**'e sağ tıklayıp
**Program Olarak Çalıştır**'ı seçin. Kurulumun geri kalanı
tarayıcıda açılan kurulum sayfasında ilerler. Paketin düzeni:

| Klasör / dosya | İçinde |
|---|---|
| `Install-Windows.cmd`, `Install-Linux.sh` | Başlatıcılar: kurulum sayfasını tarayıcıda açar |
| `README.md`, `README.en.md` | Kullanım kılavuzu |
| `examples/` | Örnek yapılandırma dosyaları (iki bilgisayar, iki monitör); program bunları kullanmaz, yalnız örnektir |
| `scripts/` | Kurulum betikleri (`install-windows.ps1`, `install-linux.sh`, `install_server.py`) ve program (`kovmate*.py`) |
| `data/` | Kurulum sayfası (`install.html`), uygulama arayüzü (`setup_ui.html`), dil dosyası (`lang.tr_en.json`), udev/systemd dosyaları (`linux/`), GNOME eklentisi (`gnome-extension/`), `VERSION` |

**Tarayıcıdan kurulum:** Tarayıcı güvenlik gereği bilgisayarda program başlatamadığı için kurulum
başlatıcıyla açılır. Başlatıcı yalnız bu bilgisayardan (127.0.0.1) erişilen küçük bir kurulum
sunucusu açar ve kurulum sayfasını tarayıcıda açar: dil, kanal (otomatik ya
da 1/2/3), Linux'ta sudo şifresi; **Kur**'a basınca ilerleme çubuğu o anki adımı ve yüzdeyi gösterir, altındaki **Ayrıntılar**
penceresinde yapılan her adım akar (gizlenebilir, kopyalanabilir); sonunda **kovmate'i
aç** düğmesi çıkar. Bilgisayarda kurulu sürüm varsa sayfa onu gösterir; yeni sürüm üzerine
kurulur, yapılandırma korunur. Sayfa kapatılınca sunucu birkaç dakika içinde kendiliğinden kapanır.

<a id="kurulum-linux"></a>

### Linux

Desteklenen: Ubuntu 20.04 ve sonrası (Python 3.8+, GNOME 3.36+). Ek Python paketi gerekmez.

**Fareyle:** zip'i çıkarın (Dosyalar'da sağ tık → Buraya Çıkar), **`Install-Linux.sh`**'e sağ
tıklayıp **Program Olarak Çalıştır**'ı (Run as a Program) seçin. Kurulum tarayıcıda açılır;
`gio launch` ya da "Başlatmaya İzin Ver" gerekmez. Yeni GNOME Dosyalar, çift tıklanan betiği metin
düzenleyicide açar ve Masaüstü dışındaki `.desktop` başlatıcılarını çalıştırmaz; bu yüzden sağ tık
menüsü kullanılır. Menüde bu seçenek yoksa dosyanın çalıştırma izni düşmüştür (ör. zip başka bir
araçla açıldıysa): Özellikler'den çalıştırmaya izin verin ya da klasörde terminal açıp
`bash Install-Linux.sh` yazın. Sudo şifresi sayfadan alınır; yalnız bu kurulumda kullanılır,
bu kullanıcıya ait geçici bir dosyada durur ve kurulum bitince silinir.

**Terminalde:**

```bash
unzip ~/İndirilenler/kovmate-setup-v27.01.1.zip -d ~/kovmate-kurulum
cd ~/kovmate-kurulum/kovmate
bash scripts/install-linux.sh            # terminalde kurulum
bash scripts/install-linux.sh --web      # ya da tarayıcıda kurulum
```

> **Önemli:** Betiği `sudo` **olmadan**, masaüstünde oturum açtığınız kullanıcıyla ve
> masaüstündeki bir terminalden çalıştırın. Gereken adımlarda sudo şifresini kendisi sorar.
> `su` ya da SSH ile açılmış bir terminalden çalıştırırsanız dosyalar kurulur ama servis
> başlatılamaz; bkz. [Sorun giderme](#sorun-giderme).

Kurulum şunları yapar:

- Programı `~/.local/share/kovmate/` altına kopyalar: betikler `scripts/`, veri dosyaları `data/`
  altında.
- kovmate klasörünü (`~/.config/kovmate/`; yapılandırma dosyaları `config/` altında) hazırlar: v1.x düzenini dönüştürür, yapılandırma varsa bu
  bilgisayarınkini seçer ve donanıma uyup uymadığını denetler (bkz. [Yeni bilgisayar](#yeni-bilgisayar)).
  Paket hazır yapılandırma getirmez.
- Alıcıya erişim için udev kuralını kurar (sudo şifresi ister).
- GNOME yardımcı eklentisini kurar.
- systemd kullanıcı servisini kurar, açılışta başlatmayı açar ve servisi başlatır.
- `kovmate` komutunu ekler.

**Wayland notu:** Wayland'da uygulamalar imleç konumunu okuyamaz ve global kısayol
kaydedemez. Bu işleri paketteki küçük GNOME eklentisi (`kovmate@local`) yapar.
Eklenti ilk kez kurulduğunda bir kez **oturumu kapatıp açmak** gerekir; sonraki güncellemeler
oturum açıkken yüklenir. Yeniden oturum gerekiyorsa kurulum ve kovmate uygulaması bunu ve o zamana
kadar neyin çalışmadığını söyler; acele etmeyin, uygun olduğunuzda yapın. X11 oturumunda Alt+F2 → `r` → Enter ile GNOME'u yeniden
başlatmak da yeter.

Dil: mesajlar, günlük, kovmate uygulaması ve yapılandırma açıklamaları Türkçe ya da İngilizce olabilir
(bkz. [Dil](#dil)). İngilizce kurmak için: `bash scripts/install-linux.sh --lang en`. İlk kurulumda
bu bilgisayarın kanalını elle vermek için: `--channel 2`.

Kurulum GNOME sürümüne göre doğru eklentiyi seçer: GNOME 45 ve sonrası için yeni biçim,
GNOME 3.36–44 için (ör. Ubuntu 20.04 / 22.04) eski biçim. Eklentiye ulaşılamazsa ve oturum
X11 ise servis imleci doğrudan X11'den okur; bu durumda kenar geçişleri çalışır, ama
kısayollar ve kilit ekranı algısı çalışmaz (günlükte uyarı çıkar).

<a id="kurulum-windows"></a>

### Windows

**Fareyle:** zip'i bir klasöre çıkarın (sağ tık → **Tümünü ayıkla**), **`Install-Windows.cmd`**'ye
çift tıklayın. Kurulum tarayıcıda açılır; PowerShell penceresi
görünmez. Windows “bilgisayarınız korundu” uyarısı verirse **Ek bilgi → Yine de çalıştır**. Kurulum
sunucusu PowerShell ile çalışır; Python'un önceden kurulu olması gerekmez.

**PowerShell'de**, çıkardığınız klasörde:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1            # kanal cihazlardan algılanır
powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -Channel 3 # veya elle
powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -Lang en   # İngilizce (bkz. Dil)
powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -Web       # tarayıcıda kurulum
```

Kurulum şunları yapar:

- Bilgisayarda uyumlu bir Python (64 bit, 3.11 - 3.15) varsa kovmate onu kullanır, içine bir şey kurmaz. Yoksa kovmate-setup paketindeki Python yalnız kovmate klasörüne (`%LOCALAPPDATA%\kovmate\python`) kurulur. Kovmate'in kullandığı Python'u sonradan kaldırırsanız kurulumu yeniden çalıştırın.
- Kurulum internete çıkmaz; kapalı ağdaki bilgisayarda da tamamlanır.
- Dosyaları `%LOCALAPPDATA%\kovmate\` altına koyar: betikler `scripts\`, veri dosyaları `data\`,
  yapılandırma `config\`, uygulama ayarları `settings\` altında; kökte yalnız `kovmate.cmd` (bkz. [Yapılandırma dosyaları](#config-dosyasi)).
- Servisi pencere açmadan (`pythonw`) arka planda başlatır ve açılışta başlatmayı açar.
- Başlat menüsüne tek kısayol ekler: **"kovmate"** (uygulama; konsol / PowerShell penceresi
  açmadan, `pythonw` ile). Eski kısayollar (Yeniden başlat, Ayarlar) silinir.
- `kovmate` komutunu ekler (klasörü kullanıcı PATH'ine ekleyerek). Komut **yeni
  açılan** PowerShell veya komut istemi pencerelerinde çalışır; yönetici izni ve betik
  çalıştırma ayarı gerekmez.
- Uygulamayı **Ayarlar → Uygulamalar** listesine "kovmate" olarak kaydeder.

İlk kurulumda yapılandırma oluşmaz: uygulama açılınca **Masamı kur** ekranı gelir (bkz. [Yeni
bilgisayar](#yeni-bilgisayar)). Klavye ve fare o an bu bilgisayara bağlıysa kanal cihazlardan
algılanır (ya da kanalı sayfada / `-Channel N` ile seçin); ekran bu kanalla açılır. Günlükler:
`%LOCALAPPDATA%\kovmate\logs\` (bkz. [Günlük klasörü ve tam tanı](#tani)).

<a id="guncelleme"></a>

### Güncelleme

Her bilgisayarda yeni zip'i **boş bir klasöre** çıkarın ve kurulumu oradan yeniden çalıştırın
(başlatıcı ya da yukarıdaki komutlar). Zip'i eski klasörün üzerine açarsanız
dosyalar değişmeyebilir. Mevcut yapılandırma **her zaman korunur**; yeni sürümde gelen ayarlar yapılandırmada
yoksa varsayılan değerleriyle çalışır.

Kurulum ekranı bilgisayarda kurulu sürümü algılar ve ona göre seçenek sunar:

| Durum | Önerilen | Diğer |
|---|---|---|
| Kurulu değil | **Kur** (önceki kurulumdan yapılandırma kaldıysa o kullanılır, kanal sorulmaz) | — |
| Paket daha yeni | **Güncelle (eski → yeni)** | Kaldır |
| Aynı sürüm | **Onar** (dosyalar, servis, kısayollar yeniden kurulur; yapılandırmaya dokunulmaz) | Kaldır |
| Eksik/bozuk kurulum | **Onar** | Kaldır |
| Paket daha eski | **Kaldır** | Eski sürüme geç (onay kutusuyla) |

Sürüm değişirken (güncelleme ya da eski sürüme geçiş) yapılandırma dosyaları ve `settings.json` önce
`config_backup/before_v<sürüm>_<tarih>/` klasörüne kopyalanır. Sürüm sırası:
`2.0-rc9 < 2.0-rc10 < 2.0 < 2.0.1`. Komut satırında paket kurulu sürümden eskiyse kurulum durur
(çıkış kodu 3); yine de kurmak için Linux'ta `--force`, Windows'ta `-Force` ekleyin.

**v1.x'ten v2.0'a:** İlk çalıştırmada (kurulum dahil) yapılandırma klasörü kendiliğinden dönüştürülür:
`config.toml` → `config_<Ad>.toml` (ad, `ortak.toml`'daki bilgisayar adından), `ortak.toml` →
`common_config.toml`, eski geçmiş klasörü → `config_backup`, bu bilgisayarın yapılandırması →
`settings.json`. Eski dosyalardaki damgalar da okunur.

Zip adındaki sürüm numarasını (`v27.01.1`) indirdiğiniz dosyaya göre değiştirin.

#### Uygulamadan ve otomatik güncelleme

**Sistem → Hakkında → Güncelle**: paketi elle indirip açmadan güncellersiniz. Yanındaki ⚙ düğmesi güncelleme ayarlarını açar.
Güncellemelerin alınacağı yer iki seçenektir:

- **İnternet:** hazır seçilidir, adres yazmanız gerekmez. Güncellemeler `https://kemalover.github.io/kovmate-releases/` adresinden gelir.
- **Özel kaynak:** internete çıkmayan bilgisayarlar için. Kendi sunucunuzun ya da ağdaki bir paylaşılan klasörün adresini
  yazarsınız (aşağıda [Kapalı ağda güncelleme](#kapali-ag)).

Uygulama sayfası her açıldığında (yenileme dahil) bu kaynağa bakılır; yeni sürüm varsa Ana sayfada **Güncelle** düğmesi çıkar.
Bildirimde sürümün üzerine gelince (ya da tıklayınca) yenilikler görünür.
Özel kaynak seçili olup adres yazılmamışsa bakılmaz.

Ne zaman kurulacağını siz seçersiniz:

- **Elle** (varsayılan): yalnız siz **Güncelle** deyince kurulur.
- **Otomatik (günde bir):** sayfa kapalıyken de çalışan servis günde bir bakar, yeni sürüm varsa kendiliğinden kurar. Kaynağa
  ulaşamazsa en geç bir saat sonra yeniden dener. **Gelişmiş** görünümde **Denetim aralığı** değiştirilebilir: bir sayı ve
  gün, saat ya da dakika (ör. 7 gün, 2 saat, 30 dakika).

Kaynak, denetim aralığı ve **Elle / Otomatik** seçimi bu bilgisayarın uygulama ayarıdır; hemen kaydedilir. Kaynağı ve aralığı diğer
bilgisayara **Sistem → Ayarlar → Uygulama ayarlarını aktar** ile taşıyabilirsiniz (**Otomatik** seçimi taşınmaz). Ağdaki bir klasörün adresi
(`\\SUNUCU\paylasim\kovmate` ya da `smb://sunucu/paylasim/kovmate`) Windows'ta da Linux'ta da çalışır.

Kurulum bitince açık olan sayfa aynı sekmede yeni sürümle açılır. Kaydedilmemiş değişikliğiniz varsa önce kaydetmeniz
beklenir.

**Başka bir sürüme geçmek:** **Belirli bir sürüm…** düğmesi kaynaktaki sürümleri listeler; birini seçip **Yükle** deyin.
Eski bir sürüm de olabilir; yapılandırma korunur ve önce yedeklenir. Son sürüm dışında bir sürüm seçerseniz otomatik güncelleme
**Elle**'ye alınır, yoksa sonraki denetimde son sürüm yeniden kurulurdu. **Güncelle** düğmesi her zaman son sürüme götürür.

<a id="kapali-ag"></a>

**Kapalı ağda güncelleme:** bilgisayarlar internete çıkmıyorsa kaynağı kendi ağınızda bir kez kurun:

1. İnternete çıkan bir bilgisayarda [indirme sayfasını](https://kemalover.github.io/kovmate-releases/#offline) açın, **Çevrimdışı güncelleme paketi hazırla** deyin; paket o anda hazırlanıp iner.
2. Zip'i açıp içindekileri bir sunucuya ya da ağda paylaşılan bir klasöre kopyalayın. Yeni sürümde aynısını yapıp eskisinin üzerine
   yazın; en son `update.json`'u kopyalayın, çünkü sürümler hep bu dosyadan okunur.
3. Her bilgisayarda **Özel kaynak**'ı seçip o yerin adresini yazın.

| Kaynak | Örnek |
|---|---|
| HTTP sunucusu (IP ya da ad) | `http://192.168.1.10:8000/kovmate/` |
| Dosya sunucusu ya da bir bilgisayarın paylaşılan klasörü | Windows: `\\SUNUCU\paylasim\kovmate` · Linux: `smb://sunucu/paylasim/kovmate` |
| Bu bilgisayardan görünen klasör | `Z:\kovmate`, `/mnt/paylasim/kovmate` |

Klasörün içindekiler:

| Dosya | İçeriği |
|---|---|
| `update.json` | Son sürüm ve geçmiş sürümlerin kayıtları |
| `archive/` | Son sürümün güncelleme zip'i |

Ağda bir klasörü HTTP ile sunmak için o klasörde `python3 -m http.server 8000` yeterlidir.

- Dosyalar `update.json`'daki SHA-256 özetleriyle karşılaştırılır; eksik kopyalanmış ya da bozuk paket kurulmaz.
- Yapılandırma korunur ve yedeklenir. Kurulum başarısız olursa ya da yeni sürümde servis açılmazsa eski sürüm geri konur; o sürüm
  kendiliğinden yeniden denenmez. Ayrıntı: `logs/update.log`.
- Kapatılmış servis ve “Açılışta başlatma” ayarı güncellemede değişmez.
- Linux'ta aygıt izinleri de değişen bir sürüm yönetici şifresi ister; böyle bir sürüm otomatik kurulmaz, uygulamada
  **Güncelle** düğmesini bekler.
- Paylaşım şifre istiyorsa önce bir kez Dosya Gezgini'nde (Linux: Dosyalar) açıp şifreyi kaydedin.
- **Güvenlik:** kovmate kaynaktan gelen programı çalıştırır. Kendi kaynağınıza yalnız siz yazabilmelisiniz; güvenmediğiniz ağlarda
  `http://` yerine `https://` ya da şifreli paylaşım kullanın.

**Kurulu sürüm** kovmate uygulamasında görünür: sol üstte logonun yanında ve **Sistem**
sayfasında. Kurulum sayfası da bilgisayardaki sürümü gösterir. (Komut satırında:
`kovmate --version`.)

<a id="kaldirma"></a>

### Kaldırma

Her iki platformda:

```
kovmate uninstall            # onay sorar, yapılandırmayı korur
kovmate uninstall --purge    # yapılandırmayı ve yapılandırma geçmişini de siler
kovmate uninstall -y         # onay sormaz
```

Windows'ta **Ayarlar → Uygulamalar → kovmate → Kaldır** de kullanılabilir. Kurulum ekranında
(başlatıcı) kurulu programın yanında **Kaldır…** düğmesi var: neyin silineceğini gösterir,
“Ayarları ve yapılandırma geçmişini de sil” kutusu `--purge` ile aynıdır. Paketten komut satırıyla:
`bash scripts/install-linux.sh --uninstall [--purge]` ya da
`powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -Uninstall [-Purge]`.

| | Linux | Windows |
|---|---|---|
| Servis | Durdurulur ve kaldırılır | Durdurulur |
| Hızlı Geçiş tuşları | Serbest bırakılır | Serbest bırakılır |
| Program dosyaları, komutlar | Silinir | Silinir |
| GNOME eklentisi | Silinir | — |
| udev kuralı | Silinir (sudo) | — |
| Açılışta başlatma, kısayol, PATH, Uygulamalar kaydı | — | Silinir |
| Yapılandırma dosyaları, `settings.json`, `config_backup`, işlem günlüğü | Yerinde kalır (`~/.config/kovmate`) | Yerinde kalır (`%LOCALAPPDATA%\kovmate`; yalnız program dosyaları silinir) |
| Paketle gelen Python | — | Silinir (bilgisayardaki başka Python kurulumlarına dokunulmaz) |

Yeniden kurduğunuzda korunan yapılandırma otomatik olarak kullanılır. İsterseniz klasörü elle silin;
`--purge` seçeneği yapılandırma klasörünü (yapılandırma geçmişi dahil) tamamen siler. Windows'ta Başlat menüsü →
kovmate → Uninstall kovmate, Linux'ta uygulama menüsünde “Uninstall kovmate”.

[↑ İçindekiler](#icindekiler)

---

<a id="kullanim"></a>

## 3. Kullanım

Her şey **kovmate** uygulamasından yapılabilir. Aynı işler komut satırından da yapılır:
`kovmate <komut>` (komutlar iki platformda aynıdır).

<a id="ayar-uygulamasi"></a>
### Uygulama (kovmate)

Açmak için:

- **Windows:** Başlat menüsü → **kovmate** (PowerShell / konsol penceresi açılmaz)
- **Linux:** uygulama menüsü → **kovmate**
- ya da komutla: `kovmate setup`

Uygulama tarayıcıda açılır (`setup_ui.html` dosyasını doğrudan açmayın; tek başına çalışmaz). Sayfa yalnız bu bilgisayardan açılabilir (`127.0.0.1`, her açılışta
yeni bir erişim anahtarı); ağa açılmaz, internet gerekmez. Ek paket gerekmez. Sayfa kapatılınca
uygulama kendiliğinden kapanır.

**Menü** görünüme göre değişir. **Basit** görünümde günlük kullanım için altı madde vardır: Ana sayfa, Masamı düzenle (ilk kurulumda Masamı kur), Uçan pano (ortak klasör ayarlanınca görünür),
Servis ve Tanılama, Ayarlar, Hakkında. **Gelişmiş** görünümde bunlara iki grup eklenir: **Masam** ve **Geçiş tetikleyicileri**.
Menünün altındaki **Gelişmiş görünüme geç** / **Basit görünüme dön** bağlantısı görünümü değiştirir. Grup başlıkları ▸/▾ ile
açılıp kapanır; menü, altındaki « düğmesiyle gizlenir.

| Menü | Sayfa | Ne yapılır |
|---|---|---|
| | Ana sayfa | **Başlarken** (Basit görünümde, ilk kullanımda adım adım: bu bilgisayarı seç, monitörleri algıla, ilk kenarı ekle, kaydet), uyarılar (servis çalışmıyor, yapılandırma hatası, kaydedilmemiş değişiklik), **Masam şu an** ve yanında **Sık kullanılanlar** (dar pencerede alt alta) (masa çizimi: yerleşim bu bilgisayarın ekran ayarlarındaki gibidir, orada görünmeyen monitör kenarda durur, çoğaltılan monitörler tek kutuda yan yana görünür; her monitör gösterdiği bilgisayarın rengiyle, adı ve kanal numarasıyla; monitöre tıklayınca diğer bilgisayara geçer, üç ve daha çok bilgisayarda hedef seçilir; klavye ve fare bağlantı gibi bağlı oldukları bilgisayarı gösterir, bu bilgisayardaysa tıklayınca birlikte geçer; ayrı ayrı yalnız Gelişmiş görünümde), **Sık kullanılanlar** (tek tıklık düğmeler: “Her şey → X”, “Klavye ve fare → X”, monitörler, hazır monitör ayarları; **+ Ekle** ile listeden eklenir, **Düzenle** ile sıralanır ve çıkarılır, **Varsayılan düzen** ilk hâline döndürür; şu anki durum ✓ ile; Gelişmiş görünümde ▾ ile bu seferlik yalnız klavye ya da yalnız fare), altta yan yana bu bilgisayardaki tetikleyicilerin özeti ve servis |
| | Masamı düzenle | Masanızın temel ayarları; ilk kurulumda adı **Masamı kur**'dur ve adım adım ilerler, sonra sekmeli ya da tek sayfadır: masanızın çizimi (bilgisayarlar, monitörler, aralarındaki kablolar), nasıl geçileceği (kenar/köşe, Hızlı Geçiş tuşları, fare takibi). Sekmelerin altındaki **Ayrıntılı ayarlar** bağlantıları ilgili sayfayı açar; bkz. [Yeni bilgisayar](#yeni-bilgisayar) |
| Masam (Gelişmiş) | Davranış, Dosyalar ve Aktarma | Aşağıdaki ayar sayfaları |
| Geçiş tetikleyicileri (Gelişmiş) | Kenar ve köşeler, Klavye ve Fare | Aşağıdaki ayar sayfaları |
| Sistem | Servis ve Tanılama › Servis | Durum; başlat, durdur, yeniden başlat; açılışta başlatmayı aç/kapat; **Canlı günlük** düğmesi Günlükler → Servis günlüğü sekmesini açar |
| Sistem | Servis ve Tanılama › Tanılama | Gruplar: **Rapor ve donanım**, **Klavye ve fare testleri**, Gelişmiş görünümde **Geliştirici araçları**. **Tam tanı** (her şeyi denetleyip raporu günlük klasörüne yazar) ve **Tanı paketini indir (zip)** / **Tek dosya olarak indir (.md)** / **Panoya kopyala (.md)**, dosya gönderilemiyorsa **Kısa tanı**, bkz. [Günlük klasörü ve tam tanı](#tani); bu bilgisayarın donanımı; Hızlı Geçiş testi ve klavye takibi testi (isteğe bağlı olarak servis test süresince durdurulup sonra başlatılır). Gelişmiş görünümde ayrıca: yapılandırma denetimi, cihazları ve monitörleri listele, bir monitörün girişini değiştir, monitör tanısı (Linux), canlı imleç konumu, tuşları serbest bırak, **Terminal** (kovmate komutlarını art arda yazıp çalıştırma, ↑/↓ önceki komutlar, Ctrl+C / Durdur; altında komut satırı karşılıkları) |
| Sistem | Ayarlar | **Görünüm** (dil, açık/koyu/sistem, görünüm Basit/Gelişmiş, renk teması, pencere ve panel boyutları: sürüklenerek değiştirilen genişlik ve yükseklikler sonraki açılışta da kalır; “Varsayılan boyutlara dön”), **Ortak klasör** (bkz. [Uçan pano](#ucan-pano)), **Uygulama ayarlarını aktar** (dil, güncelleme kaynağı ve aralığı, tema, görünüm, sayfa düzenleri, pencere boyutları ve Sık kullanılanlar başka bilgisayara dosyayla taşınır; masanızın yapılandırması **Dosyalar ve Aktarma** sayfasından) |
| Sistem | Servis ve Tanılama › Günlükler | **Servis günlüğü** (son N satır, canlı; **Temizle** yalnız pencereyi boşaltır, Windows'ta **Sil** geçmişi siler; Linux'ta günlüğü journald tutar) ve **İşlem günlüğü** (uygulamadan yapılan her işlem: komutlar, kaydetme, içe aktarma, indirme, elle düzenleme, geçmiş işlemleri; ayrıntı için satıra tıklanır) sekmeleri; sağda **Günlük ayarları**. İşlem tablosunun sütunları başlıktaki çizgiden sürüklenerek genişler. İkisi de açıkken kendiliğinden yenilenir; **Yenile** hemen yeniler; **Seçenekler ▾** menüsünde **↓ Yeni üstte / ↑ Yeni altta** sırayı değiştirir ve seçim hatırlanır. İşlem günlüğü son 10 işlemi gösterir, büyütülünce hepsini; **Seçenekler ▾ → Satır** ile sayı seçilir (10, 50, 100, 300, Tümü). Sorun bildirirken az satır seçip **Kopyala** deyin |
| Sistem | Hakkında | Sürüm, işletim sistemi (sürüm ve derleme numarasıyla), kovmate'in kullandığı Python sürümü, **Güncelle** (yeni sürüme bakar, varsa kurar), yanındaki ⚙ ile güncelleme ayarları (kaynak, elle / otomatik; bkz. [Güncelleme](#guncelleme)), sürüm sayfası ve GitHub adresi, kaldırma yolu; Gelişmiş görünümde ayrıca **Kurulum ayrıntıları** düğmesi (yanda açılır: klasörler ve dosyalar ağaç olarak; dosya adına tıklayınca dosya gezgini açılır) |

**Görünüm** (Sistem → Ayarlar ya da menünün altındaki bağlantı): **Basit / Gelişmiş**. Yalnız ne kadarının
gösterildiğini değiştirir; ayarlar ve dosyalar aynıdır. Basit görünümde açıklamalar başlığın
yanındaki ⓘ işaretindedir (üzerine gelince görünür). Bir sayfada görünmeyen ayarlar varsa sayfanın altında
“Gelişmiş görünümde N öğe daha var” satırı çıkar; bunlardan varsayılandan farklı olanlar sayılır ve
**Göster** onları yalnız o sayfada açar. Komut satırı karşılıkları (`kovmate …`), dosya yolları,
donanım ayarları, hazır monitör düzenleri ve **✎ Elle düzenle** yalnız Gelişmiş görünümündedir. Görünüm bu bilgisayara
özeldir (`settings.json` → `ui_level`); kaydı olmayan kurulum Gelişmiş, **Masamı kur** ile yeni
oluşturulan Basit açılır.

Komutlar düğmelerle çalışır; çıktı sayfadaki konsolda canlı akar. Kendiliğinden bitmeyen komutlar
(canlı günlük, imleç konumu) **Durdur** ile kesilir.

Monitör ve cihaz komutları **kaydedilmiş** yapılandırmayı kullanır; kaydedilmemiş ayar değişikliği
varsa sayfada uyarı çıkar. Aynı anda tek komut çalışır. Çıktı konsollarında satırlar düzeye göre
renklidir (bilgi normal, uyarı sarı, hata kırmızı, ayrıntı/debug soluk). Her günlük penceresinin üst satırı
aynıdır: solda başlık, **● Canlı** (yanında son yenileme saati) ve **Seçenekler ▾**; sağda pencereye
göre **Kopyala** (günlüklerde yalnız görünen satırlar), **Tümünü kopyala** (filtreye ve satır sayısına bakmadan bütün kayıtlar), **Yenile**, **Temizle** (yalnız pencereyi boşaltır, kayıt silinmez) ve **Sil** (kaydın geçmişini siler,
önce sorar). Seçenekler menüsünde filtre (metin kutusu ve renklerin açıklaması da olan **Bilgi / Uyarı / Hata / Ayrıntı**
düğmeleri; işlem günlüğünde Tümü / Başarılı / Hatalı), satır sayısı ve sıra bulunur; seçim yapılınca açık kalır. Filtre
etkinken düğme renklenir ve seçileni yazar, **Filtreyi temizle** hepsini geri açar. Sistem → Servis ve Tanılama → Günlükler → Günlük ayarları işlem
günlüğüne de uygulanır: “Günlük tutma” işlem kaydetmez, “Son N gün” eskileri siler; işlem günlüğünde en çok yaklaşık son 1000 işlem kalır. Terminal yalnız kovmate komutlarını çalıştırır (kabuk
değildir).

Sistem → Ayarlar'da **dil** (TR / EN), **tema** (Açık / Koyu / Sistem), **renk teması** ve **görünüm**
(Basit / Gelişmiş) seçilir. Bunlar yalnız bu bilgisayar içindir (`settings.json`), hemen kaydedilir ve yapılandırma dosyalarını
değiştirmez.

**Sayfa düzeni:** Ana sayfa dışındaki bölümlü sayfalarda sağ üstteki simgeli kayan düğme bölümleri sekmelerde (soldaki simge) ya da tek sayfada alt alta (sağdaki simge) gösterir; tıklanır ya da sürüklenir; seçim bütün sayfalar için geçerlidir ve bu bilgisayarda hatırlanır.

Ayar sayfaları:

| Sayfa | Ne yapılır |
|---|---|
| Masamı düzenle | Masanızın çizimi: monitörler, bilgisayarlar, klavye ve aralarındaki kablolar. Monitörlerin yeri bilgisayarın ekran ayarlarından gelir (**Ekran ayarlarını aç**), orada değişince burada da değişir; o an görünmeyen monitör son görüldüğü yerde kesik çizgiyle, hiç görülmemiş olan sağda durur. Bağlamak için **+** işaretinden kablo çekilir: monitörden bilgisayara ya da tersi; hangi girişe takılı olduğu sorulur. Kabloya tıklayınca girişi değişir ya da bağlantı kalkar. Monitöre ya da bilgisayara tıklayınca adı ve seçenekleri yanda açılır. Klavyedeki 1/2/3 tuşundan bir bilgisayara sürükleyince o tuş o bilgisayarı seçer (o kanaldaki bilgisayarla yer değiştirir; girişler, tetikleyiciler ve yerleşimler bilgisayarla gider; Ctrl+Z geri alır). Gelişmiş görünümde **Hazır monitör düzenleri** sekmesi: “sol Ubuntu, sağ Windows” gibi adlandırılmış düzenler; monitöre tıklayarak bilgisayar seçilir; bir kısayola, kenar/köşeye ya da Hızlı Geçiş tuşuna bağlanınca monitörler tek hareketle farklı bilgisayarlara dağıtılır. Düzen tüm monitörleri tek bir bilgisayara geçiriyorsa klavye ve fare de o bilgisayara geçer (kart üzerindeki kutuyla kapatılabilir). **Yeniden tara** bu bilgisayara bağlı monitörleri seri numaralarıyla bulur. Gelişmiş görünümde bilgisayarın panelinden o bilgisayarın `config_<Ad>.toml`'u **içe aktarılır**; dosyayı çizimde bilgisayarın üzerine **sürükleyip bırakmak** da olur. Dosya başka kanalın yapılandırmasıysa sorulur. Bilgisayar panelinde **Tür**: Masaüstü ya da Dizüstü (bkz. [Dizüstü](#dizustu)). |
| Kenar ve köşeler | Her bilgisayarın ekran düzeni ve bölgeleri. Ekranın köşesindeki, kenarındaki ya da ortasındaki + işaretine tıklayarak bölge eklenir; her bölge için hedef bilgisayar, geçecek cihazlar, monitörler ve bekleme süresi seçilir. İki monitörün birleştiği yerdeki bölgeler için uyarı gösterilir. |
| Klavye ve Fare | Üç bölüm: **Hızlı Geçiş tuşları** (1/2/3 tuşlarının her biri için başka bilgisayardayken basılınca ve o bilgisayardayken tekrar basılınca ne geçeceği; altında tuşları kimin yönettiği ve klavye takibi), **Kısayollar** (ipuçları açıklamanın hemen altında; tuş kombinasyonu basılarak kaydedilir; hedef bilgisayar ya da hazır monitör ayarı seçilir) ve **Fare** (kanal düğmesiyle geçince monitör ve klavyenin de gelmesi `follow_mouse`, başparmak düğmesiyle geçiş `mouse_switch_button`; bkz. [Fareyle geçiş](#fare-gecis)). |
| Davranış | Üç grup: **Geçiş davranışı** (monitörlerle klavye/fare birlikte geçsin mi, elle geçişte geçecek monitör, yalnız kovmate'in görüldüğü bilgisayarlara kendiliğinden geçiş), **Zamanlama** (Gelişmiş: bekleme ve iki geçiş arası süreler, kilit ekranı, bölgelerde varsayılan cihazlar), **Donanım** (Gelişmiş: monitör girişini önce okuma, imleç okuma aralığı ve kaynağı, alıcı/klavye/fare seçimi). Varsayılandan farklı değerin yanında ● çıkar; tıklayınca varsayılana döner. |
| Dosyalar ve Aktarma | Masanızın yapılandırması yalnız bu sayfadan aktarılır. Basit görünümde solda **Yapılandırma dosyaları** (kaydetme), sağda **İçe/dışa aktar**; yazılacak dosyalardan birine tıklayınca içeriği hemen altında açılır, yeniden tıklayınca ya da ✕ ile kapanır. Gelişmiş görünümde solda dosya sekmeleri: `common_config.toml` ve her bilgisayarın `config_<Ad>.toml`'u; önizleme, revizyon, denetim ve **✎ Elle düzenle** (dosya olduğu gibi, açıklamalarıyla yazılır; önce denetlenir). Durum işaretleri: yeşil ✓ kayıtlı hâliyle aynı, sarı ● değişti, gri ? belirsiz (o bilgisayarın yapılandırması henüz okunmadı; dosyası yazılmaz), kırmızı ✗ hata, – kullanılmıyor. Sağda **İçe/dışa aktar** (dosya içe aktarma, düzeni dışa aktarma, **Tüm yapılandırma dosyalarını indir (zip)**: `common_config.toml` ve tüm `config_<Ad>.toml` tek zip'te; diğer bilgisayarda İçe aktar ile zip seçilince içindeki tüm yapılandırmalar birlikte alınır, sonra Kaydet); **Diğer bilgisayarların dosyalarını tek tek indir** satırı dosyaları ayrı ayrı verir. Kaydet, dosyaların altındadır. |

Nasıl çalışır:

- Ayarlar yapılandırma klasöründedir (bkz. [Yapılandırma dosyaları](#config-dosyasi)): **`common_config.toml`**
  tüm bilgisayarlarda aynıdır; her bilgisayarın **`config_<Ad>.toml`** dosyası vardır.
- Uygulama **tüm düzeni** tek yerde tutar: bir bilgisayara tıklayıp onun ayarlarını
  yapabilirsiniz. “Kaydet” değişen dosyaları (ortak dosya ve bilinen tüm bilgisayarlarınki) bu
  klasöre yazar.
- Dağıtmak için klasördeki `common_config.toml` ve `config_*.toml` dosyalarını diğer bilgisayarların
  yapılandırma klasörüne kopyalayın; orada Servis → Yeniden başlat. Klasör açılışta okunur: başka
  bilgisayardan gelen ya da elle değiştirilen dosyalar uygulamaya kendiliğinden alınır.
- İnce ayarı bir bilgisayarın üzerinde de yapabilirsiniz (uygulamayı orada açıp). Sonra merkezden
  dağıtacaksanız önce o bilgisayarın güncel `config_<Ad>.toml`'unu bu klasöre kopyalayın (ya da
  bilgisayarın üzerine sürükleyin); yoksa o bilgisayardaki servis, kendi ince ayarlarının
  kaybolduğunu fark edip uyarır (bkz. [Yapılandırma geçmişi](#gecmis)).
- Hiç okunmamış bir bilgisayarın `config_<Ad>.toml`'u yazılmaz ve indirilmez: oradaki bölgeler
  bilinmediği için gerçek dosyanın yerine geçip onları silerdi.
- Dosyaların ilk satırında bir **damga** vardır: revizyon, tarih, hangi bilgisayarda yazıldığı.
  Revizyon yalnız içerik değişince artar; değişmeyen dosya bayt bayt aynı yazılır.
- **Kaydet** düğmesi ve “Kaydedilmemiş değişiklikler” uyarısı yalnız bir yapılandırma dosyasının
  ayarları gerçekten değişecekse görünür. Değiştirip eski değere döndürmek ya da geri almak
  kaydedilecek bir şey bırakmaz. Yalnız açıklama satırları farklı olan dosya (ör. eski sürümün
  ürettiği) değişmiş sayılmaz ve kaydedilirken olduğu gibi bırakılır.
- Kaydetmeden önce dosyalar servisin kendi denetiminden (`check`) geçirilir; geçmezse hiçbir
  dosya değişmez ve hata gösterilir. Üzerine yazılan hâller yerel geçmişte saklanır.
- Dosyalar baştan, açıklamalı olarak yazılır. **Elle eklenmiş yorumlar korunmaz** (önceki hâl
  geçmişte durur).
- Tek dosya düzeninden (v1.8 ve öncesi) geçiş: uygulama mevcut `config_<Ad>.toml`'u okur; ilk
  “Kaydet”te ayarlar `common_config.toml` + `config_<Ad>.toml` olarak ikiye ayrılır. Servis tek dosya
  düzeniyle de çalışmaya devam eder.
- Uygulama düzeni `setup.json`'da saklar (diğer bilgisayarların içe aktarılan ayarları dahil).
  Açılışta bu bilgisayarın dosyaları elle değişmişse onlar yeniden okunur.
- Ekran koordinatları için “Ekran düzenini bu bilgisayardan al” en doğru sonucu verir; diğer
  bilgisayarların ekranları içe aktarılan yapılandırmadan gelir ya da elle ayarlanır.
- Windows “Çoğalt” modunda iki monitörü tek ekran olarak bildirir. Bu moddayken ekran düzeni
  alınırsa, artık var olmayan ekrandaki bölgeler eski koordinatlarıyla serbest alan olarak
  bırakılır ve uyarı gösterilir; başka bir ekrana kaydırılmaz.
- **Dil:** Sistem → Ayarlar → **TR / EN**. Yalnız bu bilgisayar
  içindir; Kaydet gerekmez; arayüz hemen değişir, servis iletileri servis
  yeniden başlayınca.
- **Geri al / Yinele:** üst çubuktaki düğmeler ya da Ctrl+Z / Ctrl+Y (Ctrl+Shift+Z). Kaydettikten
  sonra da geri alınabilir; dosyaların revizyon damgaları geri alınmaz.
- Ekranı tanımlı olmayan bir bilgisayar için “Kenar ve köşeler”de “Monitörlerden oluştur”, o
  bilgisayara bağlı monitörlerin masadaki yerleşiminden tahmini bir ekran düzeni oluşturur.
- Sayfa kapatılınca uygulama kendiliğinden kapanır (ya da sağ üstteki “Kapat”).

<a id="ucan-pano"></a>

### Uçan pano

İki bilgisayar aynı ağda olmasa bile, ikisinin de erişebildiği bir klasör (ağ paylaşımı ya da eşitlenen bir klasör)
varsa kopyaladığınız metin o klasör üzerinden diğer bilgisayara taşınır. Önce her
bilgisayarda **Sistem → Ayarlar → Ortak klasör**'de klasörün o bilgisayardaki yolunu yazıp (`\\sunucu\pay\klasör`, `smb://sunucu/pay/klasör` ya da
`/mnt/pay/klasör`) ya da **Gözat…** ile seçip **Klasörü dene**'ye basın. Yol hemen kaydedilir, başka
bilgisayara taşınmaz. **Bu bilgisayarda ortak klasörü kullan** kutusunu kaldırınca yazılan yol silinmez. En az iki bilgisayar klasörü görünce sol menüde
**Uçan pano** çıkar; orada **Ayarlar** sekmesinde her bilgisayarı açın.

- **Kısayolla (varsayılan):** metni seçip **Ctrl+Alt+C** ile kopyalayıp gönderin, diğer bilgisayarda
  **Ctrl+Alt+V** ile yapıştırın. Ctrl+C / Ctrl+V her bilgisayarın kendi panosunda kalır; yapıştırma sırasında
  yerel pano değişmez. Yedek kısayollar Ctrl+Alt+Shift+C / V; dördü de değiştirilebilir ya da boş bırakılabilir.
- **Her kopyayı otomatik:** her Ctrl+C klasöre yazılır; diğer bilgisayara geçince (klavye ya da fare gelince) son 30
  dakika içinde kopyalanmışsa ve orada daha yeni bir kopya yoksa panoya alınır.
- **Geçmiş:** bütün bilgisayarlarda toplam son 20 kayıt (kim kopyaladı, kim ne zaman aldı ya da yapıştırdı); liste
  dolunca en eskisi silinir. Liste açıkken kendiliğinden yenilenir. Kayıttan yeniden kopyalanabilir, kayıtlar **Sil** ile tek tek silinir. **Geçmişi temizle** bu bilgisayarın kayıtlarını hemen,
  diğerlerininkini orada kovmate çalışırken siler.
- Yalnız metin taşınır, en çok 20.000 karakter. Parola yöneticisinin işaretlediği kopyalar gönderilmez.
- **Şifreleme** (Gelişmiş görünüm, varsayılan kapalı): klasöre başkaları da erişebiliyorsa açın, her bilgisayarda aynı
  parolayı girin. Parola bilgisayardan çıkmaz, yapılandırma dosyalarına ve tanı raporuna yazılmaz.

Kısayolların çalışmadığı yerler: yönetici olarak çalışan pencereler (Windows), uzak masaüstü / Citrix pencereleri,
Ctrl+Insert / Shift+Insert'i tanımayan birkaç program. Kopyalarken seçim alınamazsa yalnız son 30 saniyede Ctrl+C ile
kopyalanan metin gönderilir. Windows'ta AltGr = Ctrl+Alt olduğu için klavye düzeninizde AltGr+C / AltGr+V bir karakter
yazıyorsa uygulama uyarır; kısayolu değiştirebilirsiniz. GNOME'da eklenti henüz yüklenmediyse Uçan pano sayfası bir kez oturumu
kapatıp açmanızı söyler; GNOME dışındaki Linux masaüstlerinde yalnız otomatik seçenek çalışır (`wl-clipboard` ya da `xclip` gerekir).
Şirket bilgisayarlarında güvenlik yazılımı sanal tuş göndermeyi engelleyebilir.

<a id="ortak-profil"></a>

### Yapılandırmayı ortak klasörle taşıma

Bilgisayarlarda ortak klasör yazılıysa yapılandırmayı dosya kopyalamadan taşıyabilirsiniz: **Dosyalar ve Aktarma → İçe/dışa aktar → Ortak klasörle**.

- **Ortak klasöre gönder:** kaydedilmiş yapılandırmayı klasöre koyar. **Ortak klasöre de kaydet** seçilirse Kaydet'ten sonra kendisi gider.
- **Elle dışa aktarma** (yapılandırma yedeği, düzen, zip) dosyayı ortak klasörün `kovmate-export` alt klasörüne yazar; isterseniz bu bilgisayara da indirirsiniz.
  Klasöre ulaşılamıyorsa dosya indirilir.
- **Günlükler:** Sistem → Servis ve Tanılama → Günlükler'de **Aktar** günlüğün o anki hâlini aynı alt klasöre kopyalar (dosya adında bilgisayarın adı vardır).
- Ortak klasör ayarlı değilse aktarırken dosyanın yeri sorulur; tarayıcı soramıyorsa dosya indirme klasörüne iner. Aktarma düğmesinin üzerine gelince
  nereye aktarılacağı görünür.
  Tanılama'daki tanı dosyaları (zip, .md) da oraya gider. Bu dosyaları klasörü gören herkes okuyabilir.
- Diğer bilgisayarda kovmate açılınca **Yeni yapılandırma var** görünür. **Farkları gör ve al** nelerin değişeceğini gösterir; **Al**'a basmadan hiçbir şey
  değişmez. Önceki yapılandırma Yapılandırma geçmişinde kalır.
- İki bilgisayarda da değişiklik yapıldıysa hangisinin kalacağını siz seçersiniz.
- Uygulama ayarları (dil, güncelleme, ortak klasörün yolu) taşınmaz. Her bilgisayarın kendi dosyası (bölgeler, ince ayarlar) klasörde yedek olarak durur.
- **Diğer bilgisayarın dosyasını burada hazırladıysanız** (ör. Windows'ta Linux için), klasörde yoksa o da gönderilir; o bilgisayarın kendi gönderdiği dosyanın
  üstüne yazılmaz. Orada **Bu bilgisayar için hazırlanmış bir yapılandırma var** görünür: farklara bakıp alırsınız ya da **Buradaki kalsın** dersiniz. Hangi
  dosyaların gönderileceği **Dosyalar** listesinde yazar.
- **Diğer bilgisayar kendi dosyasını değiştirip gönderdiyse** burada **“… yapılandırmasının yeni hâli var”** görünür (Ana sayfada da). Alınca yalnız buradaki kopya
  yenilenir, bu bilgisayarın çalışması değişmez. Dosyalar listesinde ↓ işareti alınabilecek yeni hâli gösterir.
- **Yeni kurulan bilgisayarda** Masamı kur ekranındaki **Ortak klasörden al** klasördeki yapılandırmayı getirir.

<a id="servis"></a>

### Servisi yönetme

| Komut | Ne yapar |
|---|---|
| `kovmate status` | Servis çalışıyor mu, açılışta başlıyor mu, sürüm, son günlük satırları |
| `kovmate restart` | Yapılandırmayı kontrol eder, servisi yeniden başlatır, yeni günlük satırlarını gösterir |
| `kovmate stop` | Servisi durdurur (Hızlı Geçiş tuşları serbest bırakılır) |
| `kovmate start` | Servisi başlatır (önce yapılandırmayı kontrol eder) |
| `kovmate pause [dakika]` | Servisi duraklatır: çalışmaya devam eder ama hiçbir geçiş yapmaz, Hızlı Geçiş tuşları klavyeye bırakılır. Dakika verilmezse “Devam et”e kadar. Bkz. [Güvenlik ve duraklatma](#guvenlik) |
| `kovmate resume` | Duraklatmayı kaldırır |
| `kovmate cookies` | Klavye ve farenin kanal işaretlerini (CHANGE_HOST çerezleri) ve bu bilgisayarın kaydını yalnız okur |
| `kovmate disable` | Servisi durdurur ve açılışta başlatmayı kapatır; program kurulu kalır |
| `kovmate enable` | Açılışta başlatmayı açar ve servisi başlatır |
| `kovmate log` | Günlüğün son satırları (`-n 100` satır sayısı, `-f` canlı izleme) |
| `kovmate check` | Yapılandırmayı doğrular; hangi bölge ve kısayolların kullanılacağını listeler |
| `kovmate setup` | Uygulamayı tarayıcıda açar; bkz. [Uygulama](#ayar-uygulamasi) |
| `kovmate history` | Yapılandırma geçmişi; bkz. [Yapılandırma geçmişi](#gecmis) |
| `kovmate restore <no>` | Geçmişteki bir yapılandırmayı geri yükler |
| `kovmate update [--check] [-y]` | Yeni sürüme bakar ve sorarak kurar; `--check`: yalnız bakar, `-y`: sormaz. `--list`: kaynaktaki sürümler, `--to <sürüm>`: belirli bir sürümü kurar. `--source <adres ya da klasör>` kaynağı, `--mode manual\|auto` elle / otomatik ayarını yazar; bkz. [Güncelleme](#guncelleme) |
| `kovmate diagnose [--zip] [--md]` | Tam tanı: sürüm, sistem, yapılandırma, devreye alma, donanım, ekranlar, servis, son günlük ve işlem günlüğü tek raporda; `logs/diagnose-<tarih>.txt` olarak yazılır. `--zip`: günlük klasörü + yapılandırma tek zip (İndirilenler'e); `--md`: aynısı tek Markdown dosyası (`logs/`'a, zip gönderilemiyorsa); bkz. [Günlük klasörü ve tam tanı](#tani) |
| `kovmate diagnose --brief [dk]` | Kısa tanı: bulgular, durum ve son dakikaların günlüğü (varsayılan 30) ekrana yazılır; adlar gizlenir, dosya oluşmaz |
| `kovmate hardware` | Bu bilgisayardaki alıcı, Bluetooth cihazları, klavye, fare (rolüyle), monitörler (dahili ekran, DDC/CI) ve bilgisayar türü |
| `kovmate activate [--force]` | Yapılandırmanın bu bilgisayarın donanımına uyduğunu denetleyip devreye alır (`--force`: uymasa da); bkz. [Yeni bilgisayar](#yeni-bilgisayar) |
| `kovmate uninstall` | Kaldırır; bkz. [Kaldırma](#kaldirma) |
| `kovmate` | Seçenek verilmezse `status` gibi davranır |
| `kovmate --help` | Tüm komutlar |

**Ayar değişikliğinden sonra** `kovmate restart` çalıştırın. Yapılandırma hatalıysa hata
satır bilgisiyle gösterilir ve servise dokunulmaz; servis eski ayarlarla çalışmaya devam
eder. Uygulamada: Servis → Yeniden başlat.

**Geçici olarak devre dışı bırakmak** için `kovmate disable`, geri açmak için
`kovmate enable` yeterli; kaldırıp kurmak gerekmez. Yalnız bu oturum için durdurmak
isterseniz `stop` / `start` kullanın.

Aynı anda yalnızca bir servis çalışabilir. İkinci bir kopya başlatılırsa "servis zaten
çalışıyor" diyerek çıkar.

<a id="cihaz-komutlari"></a>

### Klavye/fare komutları

| Komut | Ne yapar |
|---|---|
| `kovmate --version` | Kurulu sürüm |
| `kovmate list` | Alıcı, eşli cihazlar ve bu bilgisayarın kanalı |
| `kovmate where` | Monitörler, bölgeler, kısayollar ve canlı imleç konumu |
| `kovmate switch 1` | Elle geçiş (`--only mouse` / `--only keyboard`; o bilgisayarda hiç monitör yoksa birincil monitörü de geçer, `--display AD\|none`) |
| `kovmate check-quick-switch` | Klavyenin Hızlı Geçiş tuşları yakalanabiliyor mu? (canlı test) |
| `kovmate check-follow` | Fare, klavye takibindeki yönlendirmeyi destekliyor mu? |
| `kovmate release-keys` | Yakalı kalan Hızlı Geçiş tuşlarını serbest bırakır |
| `kovmate -v run` | Servisi ayrıntılı günlükle ön planda çalıştırır (önce `stop`) |

`check-*` testlerinden önce servisi durdurun (`kovmate stop`) ya da `quick_switch_mode`
ayarını `"native"` yapın; aksi hâlde servis ile test aynı anda tepki verir.

<a id="monitor-komutlari"></a>

### Monitör komutları

| Komut | Ne yapar |
|---|---|
| `kovmate display list` | Monitörler, seri numaraları, şu anki ve desteklenen girişler |
| `kovmate display set <monitör> <giriş>` | Elle giriş değiştir, ör. `display set SERIAL-RIGHT hdmi1` (zaten o girişteyse göndermez; `-f` her durumda gönderir) |
| `kovmate display switch <kanal> [ekran ...]` | Yapılandırmadaki ekranları kanala geçirir (ekran verilmezse hepsi) |
| `kovmate display layout <ad>` | Yapılandırmadaki düzeni uygular |
| `kovmate display diag` | Linux: monitör bulunamazsa tanı bilgisi |

Monitör adı yerine seri numarası, model, bağlantı adı ya da `display list`'teki sıra numarası
verilebilir. `display switch` ve `display layout` yapılandırmadaki `[[display]]` / `[[layout]]`
tanımlarını kullanır.

[↑ İçindekiler](#icindekiler)

---

<a id="yapilandirma"></a>

## 4. Yapılandırma

**Yapılandırma ve uygulama ayarları ayrıdır:** _yapılandırma_ masanızdır (bilgisayarlar, monitörler, nasıl geçileceği;
`common_config.toml` ve `config_<Ad>.toml`), _uygulama ayarları_ kovmate'in bu bilgisayardaki tercihleridir (dil,
güncelleme, ortak klasörün yolu, tema, görünüm, sayfa düzenleri; `settings.json`). İkisi ayrı yedeklenir ve taşınır.

Dosyayı elle değiştirdikten sonra `kovmate check` ile doğrulayıp `kovmate restart`
çalıştırın.

<a id="config-dosyasi"></a>

### Yapılandırma dosyaları

**Örnek dosyalar:** paketteki `examples/` klasöründe iki bilgisayarlı (kanal 1 Windows, kanal 2 Ubuntu), iki monitörlü
bir masanın `common_config.toml`, `config_Windows.toml` ve `config_Ubuntu.toml` dosyaları var (İngilizcesi
`examples/en/`). Program bu klasörü okumaz; dosyalar yalnız nasıl yazıldığını göstermek içindir. Seri
numaraları (`SERIAL-LEFT`, `SERIAL-RIGHT`) yer tutucudur. Kendi yapılandırmanızı uygulamanın **Masamı kur** ekranıyla
oluşturmanız önerilir.

kovmate klasörü: Linux'ta `~/.config/kovmate/`, Windows'ta `%LOCALAPPDATA%\kovmate\` (Windows'ta
program dosyaları da burada). Dosyalar türlerine göre alt klasörlerde:

```
kovmate/
  config/          common_config.toml, config_<Ad>.toml   (yapılandırma klasörü)
  settings/        settings.json, setup.json  (Windows: python-path.txt, service.pid)
  config_backup/   yapılandırma geçmişi
  logs/            service.log, activity_log.jsonl, install-*.log, diagnose-*.txt
  scripts/         kovmate.py … (yalnız Windows; Linux'ta ~/.local/share/kovmate/scripts)
  data/            setup_ui.html, lang.tr_en.json, VERSION (Linux'ta ~/.local/share/kovmate/data)
  kovmate.cmd      kovmate komutu (yalnız Windows)
```

Eski tek klasör düzeni güncellemede ve ilk açılışta kendiliğinden taşınır; aynı
adlı dosya iki yerde varsa kökteki `config_backup/before_layout_<tarih>/` altına konur. Komut
satırında `--config` ile `config` adını taşımayan bir klasör verilirse (ör. elle kopyalanmış bir
klasör) eskisi gibi her şey o klasörde aranır.

| Dosya | İçerik | Bilgisayarlar arasında |
|---|---|---|
| `common_config.toml` | Bilgisayarlar ve kanalları, kullanılan kanallar, monitörler (seri numarası, port → bilgisayar), monitör yerleşimleri, Hızlı Geçiş tuşları ve modu, klavye takibi (açık/kapalı), kısayollar | **Hepsinde aynı** olmalı |
| `config_<Ad>.toml` | Bir bilgisayarın kanalı, bölgeleri, ekran düzeni, bekleme süreleri, kilit ekranı, imleç kaynağı, alıcı/cihaz seçimi, klavye takibinde hedef, yalnız o bilgisayarda geçerli kısayollar. Her bilgisayar için bir dosya (ör. `config_Ubuntu.toml`, `config_Windows.toml`); **hepsi her klasörde durabilir** | Bilgisayara özel |
| `settings/settings.json` | Bu bilgisayarın hangi `config_<Ad>.toml`'u kullandığı ve uygulama ayarları (dil, güncelleme kaynağı, ortak klasörün yolu, tema …). Bilgisayar adına (hostname) göre tutulur; klasör başka bilgisayara kopyalansa da her bilgisayar kendi kaydını bulur | Yerel |
| `config_backup/` | Yapılandırma geçmişi; bkz. [Yapılandırma geçmişi](#gecmis) | Yerel |
| `logs/` | Tüm günlükler: `service.log`, `activity_log.jsonl` (uygulamadan yapılan işlemler; Sistem → Servis ve Tanılama → Günlükler → İşlem günlüğü), `install-*.log`, `diagnose-*.txt`; bkz. [Günlük klasörü ve tam tanı](#tani) | Yerel |
| `settings/setup.json` | Uygulamanın çizim ve düzen bilgisi | Yerel |

Dağıtmak kolaydır: bir bilgisayarda uygulamadan kaydedin, klasördeki `common_config.toml` ve
`config_*.toml` dosyalarını diğer bilgisayarın yapılandırma klasörüne kopyalayın, orada Servis → Yeniden
başlat. Bilgisayarın adı değişirse dosyası da yeniden adlandırılır (`config_<Yeni ad>.toml`; eski
hâli geçmişte kalır); diğer bilgisayarlar kendi yapılandırmalarını kanal numarasından yeniden bulur.
Dosya adındaki Türkçe harfler sadeleşir (Masaüstü → `config_Masaustu.toml`).

Kurallar:

- `common_config.toml` yoksa her şey `config_<Ad>.toml`'dan okunur (tek dosya düzeni; v1.8 ve öncesi).
- Davranış ve Uçan pano seçenekleri bir bilgisayara özel olabilir: `config_<Ad>.toml`'da yazılan, o
  bilgisayarda ortak değerin yerine geçer (liste: [Genel ayarlar](#genel-ayarlar)).
- Diğer ortak ayarlar (kanallar, monitörler, Hızlı Geçiş tuşları, klavye takibi) `config_<Ad>.toml`'da da yazılıysa
  `common_config.toml`'daki geçerlidir; `check` hangi satırın yok sayıldığını söyler. Bilgisayara özel bir ayar `common_config.toml`'a yazılırsa yok sayılır.
- `config_<Ad>.toml`'daki kısayollar ortak kısayollara eklenir; aynı tuşlar `common_config.toml`'da da varsa
  ortak olan geçerlidir.
- `[[computer]]`, `[[screen]]`, `desk`, `model` uygulamanın çizim bilgileridir; servis kullanmaz.
  İstisna: `[[computer]]` içindeki `form_factor = "laptop"` `check` denetimlerini açar (aşağıda).

<a id="dizustu"></a>

**Dizüstü bilgisayar:** Bilgisayar panelinde Tür = Dizüstü seçilince `common_config.toml`'daki
`[[computer]]` kaydına `form_factor = "laptop"` yazılır. Servis ekran düzenini 2 saniyede bir okur;
harici monitör takılıp çıkarılınca bölgeler yeniden hesaplanır ve `leftmost` / `rightmost` /
`primary` / `desktop` bölgeleri dizüstünün kendi ekranına kayar. O düzende kurulamayan bölge
(ör. `monitor = 1` ama tek ekran kaldı) artık servisi durdurmaz, günlükte uyarıyla atlanır.
Dizüstünde ayrıca şunlar uyarı verir (uygulama önizlemesi ve `kovmate check`):
- `bluetooth = false`: alıcı takılı değilken klavye ve fare bulunamaz.
- Ekran düzeninde dizüstünün kendi ekranı yok: kendi ekranı, monitör seçilmemiş ekrandır.
- Monitör numarasıyla tanımlı bölge (`monitor = 1`): ekran sayısı değişince başka ekranı gösterir.
- Yalnız kendi ekranı kaldığında ekranın dışında kalan sabit koordinatlı bölge.

Kendi ekranında DDC/CI ile giriş değiştirme yoktur; harici monitör takılı değilken monitör içeren
tetikleyiciler günlüğe "bulunamadı" yazar, klavye ve fare yine geçer. Her kanal tek
eşleşme tuttuğu için dizüstünün kanalını Bluetooth ile eşlemek, alıcıyı unuttuğunuzda da çalışmasını
sağlar.
- Komut satırında `--config` bir klasör, bir `config_<Ad>.toml` ya da (v1.x) `config.toml` yolu olabilir;
  verilmezse yapılandırma klasörü ve `settings.json` kullanılır.

<a id="yeni-bilgisayar"></a>

**Yeni bilgisayar ve devreye alma:** Paket hazır yapılandırma getirmez (eskiden pakette
geliştiricinin kendi monitörleri ve bilgisayar adlarıyla yapılandırma vardı; başka bilgisayara kurulunca
uygulama o düzen varmış gibi çalışıyordu). Yapılandırma yoksa uygulama **Masamı kur** ekranıyla açılır:

- **Yeni yapılandırma oluştur:** uygulama bu bilgisayarı tarar (işletim sistemi, USB alıcısı ya da
  Bluetooth cihazı, monitörlerin seri numaraları ve şu anki girişleri, ekran düzeni). Bu bilgisayarın
  Hızlı Geçiş tuşunu, diğer bilgisayarların tuşlarını (bir ya da birkaç) ve bu bilgisayarın
  adını seçersiniz; monitörler, şu anki girişleri bu bilgisayarın girişi olarak ve ekran düzeni
  hazırlanır. Diğer bilgisayarların girişlerini seçip kaydedin.
- **Yapılandırmayı içe aktar:** diğer bilgisayarda **Dosyalar ve Aktarma → Yapılandırmayı yedekle**
  tek bir `kovmate-config-<tarih>.json` dosyası verir (`common_config.toml`
  ve tüm `config_<Ad>.toml`); Dosyalar ve Aktarma sayfasından indirilen yapılandırma zip'i de seçilebilir. Ekran dosyadaki her bilgisayarın bu bilgisayarın donanımına uyup
  uymadığını gösterir, uyanı önerir.

**Kurulum adımları ve Masamı düzenle:** yeni yapılandırma oluşturulunca kurulum üç adımla sürer:
1. Masam (bilgisayar ekle / sil, en fazla 3; monitörleri yeniden tara ya da elle ekle; + işaretinden kablo çekerek
her bilgisayarın girişini seç), 2. Nasıl geçilsin? (ekran kenarı, Hızlı Geçiş
tuşlarında ne geçsin, fare takibi), 3. Dene ve kaydet. İçe aktarınca doğrudan **Dene ve kaydet** bölümüne gelinir. Aynı
ayarlar sonradan **Masamı düzenle** sayfasında (menüde Ana sayfa'nın altında), sekmelerde ya da tek sayfada düzenlenir.

**Devreye alma:** bir yapılandırma bu bilgisayarda ilk kez kullanılırken (kurulum, servis başlangıcı,
uygulamada kaydetme ya da içe aktarma) donanım bir kez denetlenir; sonuç `settings.json`'da bu
bilgisayarın kaydında (`activation`) saklanır. Yalnız kesin uyuşmazlık engeller:

- yapılandırma başka işletim sisteminin bilgisayarı için;
- monitörler okunabildiği hâlde yapılandırmadaki monitörlerin (seri numarası) hiçbiri yok;
- USB alıcısı da Bluetooth'a bağlı uyumlu klavye/fare de yok;
- yapılandırma belirli bir alıcı türü istiyor (`receiver = "bolt"` ya da `"unifying"`), bu bilgisayardaki başka tür.

Monitörler okunamıyorsa (ör. o an diğer bilgisayarı gösteriyorlar) ya da bir kısmı eksikse yalnız
uyarılır. Engellenen yapılandırmada servis geçiş yapmaz (`kovmate start` başlatmaz, servis açılışta
geçiş yapmadan kapanır); uygulama her sayfada nedenini gösterir: **Masamı yeniden kur**, **Yeniden
denetle** (alıcıyı takınca) ya da **Yine de devreye al**. Komut satırında: `kovmate activate`
(yeniden denetle), `kovmate activate --force` (yine de devreye al); durum `kovmate status`'ta görünür.
Komut satırında `--config dosya.toml` ile verilen, `settings.json`'u olmayan klasörlerdeki yapılandırma
denetlenmez.

Bölümler:

| Bölüm | Dosya | Ne için | Ayrıntı |
|---|---|---|---|
| `[general]` | ikisi | Kanal, zamanlama (yerel); kanallar, Hızlı Geçiş modu, `display_force` (ortak) | [Genel ayarlar](#genel-ayarlar) |
| `[devices]` | yapılandırma | Birden çok klavye/fare eşliyse adla seçim | [Sorun giderme](#sorun-giderme) |
| `[[zone]]` | yapılandırma | Ekran kenarı / köşesi / alanı ile geçiş | [Bölgeler](#bolgeler) |
| `[[hotkey]]` | ortak (yerel ek) | Kısayol tuşu ile geçiş | [Kısayollar](#kisayollar) |
| `[quick_switch.N]` | ortak | Hızlı Geçiş N tuşunda geçecek monitörler | [Hızlı Geçiş tuşları](#switch-keys), [Monitörler](#monitorler) |
| `[[display]]` | ortak | Monitör tanımı: seri numarası, kanal → giriş, `force` | [Monitörler](#monitorler) |
| `[[layout]]` | ortak | Adlandırılmış monitör yerleşimi | [Monitörler](#monitorler) |

<a id="gecmis"></a>
### Yapılandırma geçmişi ve uyarılar

Her bilgisayar, kullandığı `common_config.toml` ve `config_<Ad>.toml` dosyalarının önceki hâllerini
yapılandırma klasöründeki **`config_backup/`** klasöründe tutar (dosya başına son 30 sürüm). Uygulamada
**Dosyalar ve Aktarma → Yapılandırma geçmişi** sekmesi her kaydı gösterir; her satırda Göster / Geri yükle / Sil, üstte
**Tümünü sil** vardır. **Göster**, kaydı o dosyanın bugünkü hâliyle yan yana açar: solda kayıt,
sağda mevcut dosya; yalnız kayıtta olan satırlar kırmızı, yalnız mevcutta olanlar yeşil, değişen
satırlar sarı çizgiyle işaretlenir (“Yalnız farklar” kutusuyla aynı satırlar gizlenir). Kaldırmada klasör yerinde kalır; isterseniz elle silin.

Servis başlarken yüklenen dosyaları geçmişle karşılaştırır. Şüpheli bir durumda **masaüstü
bildirimi** gösterir (Windows'ta uyarı penceresi), günlüğe yazar; `check` ve `restart` çıktısında
ve kovmate uygulamasının üstünde de görünür:

| Durum | Düzey |
|---|---|
| Gelen dosya bu bilgisayarda daha önce kullanılandan **eski** (revizyonu düşük) | Uyarı |
| Aynı revizyon farklı içerikle geldi: dosya iki bilgisayarda ayrı ayrı değiştirilmiş olabilir | Uyarı |
| `config_<Ad>.toml` başka bilgisayarda hazırlanmış ve bu bilgisayardaki son hâli **temel almıyor**; bu bilgisayara özel ayarlarda farklar var (burada yapılmış ince ayarlar kaybolmuş olabilir). Farklar listelenir. | Uyarı |
| Başka bilgisayarda, bu bilgisayarın son hâli temel alınarak hazırlanmış | Bilgi |
| Dosya elle değiştirilmiş (damga tutmuyor) | Bilgi |

Uyarı bir kez gösterilir; yeni dosya geçmişe eklenir. Servis hiçbir dosyayı kendiliğinden geri
almaz ve çalışmayı reddetmez. Geri almak için:

```
kovmate history              # kayıtlar: no, dosya, revizyon, yazan, tarih, uyarılar
kovmate history show 12      # 12 numaralı kaydın içeriği
kovmate restore 12           # geri yükle (mevcut hâl de geçmişe eklenir), sonra: restart
```

<a id="genel-ayarlar"></a>

### Genel ayarlar (`[general]`)

`channels`, `display_force`, `quick_switch_mode`, `quick_switch_devices`, `quick_switch_cids`,
`follow_keyboard`, `follow_mouse`, `mouse_switch_button` ve `safe_targets` **`common_config.toml`**'dadır (tüm
bilgisayarlar); diğerleri `config_<Ad>.toml`'da. Tek dosya düzeninde hepsi `config_<Ad>.toml`'dadır.

**Bir bilgisayara özel değer:** `display_force`, `follow_mouse`, `mouse_switch_button`, `safe_targets`
ve `devices_follow_displays` bir bilgisayarın `config_<Ad>.toml` dosyasına da yazılabilir; orada
yazılan yalnız o bilgisayarda geçerlidir. Uygulamada Davranış sayfasında o bilgisayarın sütununa tıklayın; ↺ ortak değere döner.

| Ayar | Varsayılan | Açıklama |
|---|---|---|
| `this_channel` | — | Bu bilgisayarın kanalı. Cihazların bildirdiğiyle uyuşmazsa günlükte uyarı çıkar. |
| `channels` | `[1, 2, 3]` | Kullanılan kanallar. Kapalı kanala giden bölge, kısayol, Hızlı Geçiş tuşu ve klavye takibi devre dışı kalır. |
| `dwell_ms` | 250 | İmleç bölgede bu kadar kalınca geçiş olur. |
| `cooldown_ms` | 1500 | İki geçiş arasındaki en kısa süre. |
| `switch_when_locked` | `true` | Linux: kilit ekranında kenar ve kısayol geçişi. `false` = kapalı. |
| `backend` | `auto` | İmleç kaynağı: `gnome`, `x11`, `hyprland`, `windows`. |
| `display_force` | `false` | Monitör girişi: `false` = önce okunur, zaten doğruysa komut gönderilmez; `true` = her seferinde gönderilir. Bkz. [Monitörler](#monitorler). |
| `quick_switch_mode` | `control` | Bkz. [Hızlı Geçiş tuşları](#switch-keys). |
| `follow_keyboard` | `false` | Bkz. [Hızlı Geçiş tuşları](#switch-keys). |
| `follow_mouse` | `true` | Fare kendi kanal düğmesiyle geçince monitör ve klavye de izler. Bkz. [Fareyle geçiş](#fare-gecis). |
| `mouse_switch_button` | `"none"` | `"gesture"` = farenin başparmak (hareket) düğmesi sıradaki bilgisayara geçirir; tuş kodu da verilebilir (ör. `"0x00C3"`). Bkz. [Fareyle geçiş](#fare-gecis). |
| `safe_targets` | `true` | Otomatik geçişler (kenar ve köşeler, “monitör kalmayınca”, fare takibi) klavye ve fareyi kovmate'in hiç görülmediği bilgisayara götürmez. Bkz. [Güvenlik ve duraklatma](#guvenlik). |

<a id="update"></a>

**Dil, güncelleme ve ortak klasör** yapılandırmada değil, her bilgisayarın uygulama ayarlarındadır (`settings.json`). Eski
yapılandırmalarda yazılı olanlar (`language`, `[update]`, `shared_folder`) ilk açılışta oraya taşınır, bir sonraki kaydetmede
dosyadan kalkar. Bütün bilgisayarları aynı sürüme güncelleyin; eski sürüm bu değerleri yapılandırmada arar.

**Bir bilgisayarı kaldırmak / geri eklemek:** Kalan her bilgisayarın yapılandırmasında
`channels` listesini değiştirin, ör. kanal 3'ü kaldırırken `channels = [1, 2]`. Ardından
`kovmate restart` çalıştırın. Kanal 3'e ait bölge ve kısayolları silmeniz gerekmez;
servis onları atlar. Bilgisayar geri gelince listeye tekrar ekleyin.

<a id="dil"></a>

**Dil:** Varsayılan Türkçedir. İngilizce için kovmate uygulamasında **Sistem → Ayarlar → English**'i seçin, sonra `kovmate restart`.
Seçim yalnız o bilgisayar içindir. Komutlar, günlük, bildirimler, kovmate uygulaması ve
uygulamanın ürettiği yapılandırma açıklamaları bu dille yazılır. Kurulum betikleri seçilmiş
dili kullanır; ilk kurulumda `--lang en` (Linux) / `-Lang en` (Windows) verilebilir, bu
seçenek kaydedilir. Tek bir komutu başka dilde görmek için
`KOVMATE_LANG=en kovmate check` (ortam değişkeni seçilen dilin önüne geçer).
Yapılandırma dosyalarındaki açıklamalar varsayılan olarak Türkçedir; kovmate uygulamasında kaydedince seçilen dille
yeniden yazılır. Kullanıcının verdiği adlar (bölge, monitör, düzen) çevrilmez.

**Kilit ekranı:**

- **Linux:** Ayara göre davranır.
- **Windows:** Kilit ekranında imleç konumu ve kısayollar uygulamalardan gizlendiği için
  kenar ve kısayol geçişi çalışmaz. Klavyedeki Hızlı Geçiş tuşu çalışır.
- **UAC izin pencereleri:** Açıkken bölgeler duraklatılır.

<a id="bolgeler"></a>

### Bölgeler (`[[zone]]`)

Yapılandırmadaki her `[[zone]]` bir tetik bölgesidir:

```toml
[[zone]]
name = "Sağ kenar orta"
type = "edge"            # edge | corner | area | rect
edge = "right"           # left | right | top | bottom
span = [0.25, 0.75]      # kenarın yalnızca %25–%75 arası
thickness = 2            # piksel
monitor = "desktop"      # desktop | monitör adı ([[display]] name) | rightmost | leftmost | topmost | bottommost | primary | 0 | 1 ...
target_channel = 1
dwell_ms = 300           # isteğe bağlı, bölgeye özel bekleme
devices = ["keyboard", "mouse"]   # isteğe bağlı: yalnız ["mouse"] da olabilir
no_screen = "display"    # monitör seçilmemişse, hedefte ekran yoksa: "display" o bilgisayarın birincil monitörünü de
                         # geçirir, "devices" yalnız klavye ve fare (yazılmamışsa "display"
                         # gibi çalışır ve Dosyalar ve Aktarma önizlemesi sorunun cevaplanmadığını söyler)

[[zone]]
name = "Sağ üst köşe"
type = "corner"
corner = "top-right"
monitor = "sol"          # bu monitörde kalır
size = 8
target_channel = 1

[[zone]]
name = "Sağ monitörü bu bilgisayara al"
type = "area"            # monitörün bütün alanı
monitor = "sag"
target_channel = 2       # bu bilgisayarın kendi kanalı: yalnız monitör geçer
displays = ["sag"]

[[zone]]
name = "Özel alan"
type = "rect"
x = 0
y = 1000
w = 3
h = 80
target_channel = 1
```

- Koordinatları bulmak için `where` komutunu çalıştırıp imleci istediğiniz yere götürün.
- `monitor = "desktop"` masaüstünün dış kenarıdır: o anda **bu bilgisayarı gösteren** monitörlere göre hesaplanır.
  Kenar, o yanında başka monitör olmayan her monitör kenarıdır (`span` her monitör için ayrı uygulanır): sol, orta, sağ ve
  ortanın altında bir monitör varsa alt kenar sol, sağ ve alttaki monitörün altıdır, ortanınki değildir. İmleç kenardan bu
  bilgisayarı göstermeyen bir monitöre geçip orada kalırsa da sayılır; o monitörü buraya alan bir `area` bölgesi varsa o çalışır.
  Monitörlerden biri başka bilgisayara geçince kenar ve köşe kalan monitöre taşınır, dönünce geri gider. Girişi
  okunamayan monitör bu bilgisayarı gösteriyor sayılır. Monitör kendi düğmesiyle değiştirilirse yeni durum, klavye ya da
  fare bu bilgisayara bir sonraki gelişinde ya da ekran düzeni değişince görülür.
- `monitor = "<ad>"` o monitöre bağlıdır: monitör başka bilgisayarı gösterse de, işletim sistemi onu masaüstünde
  tuttuğu sürece çalışır; masaüstünden çıkarsa bekler, dönünce kendiliğinden çalışır.
- İkisi aynı yere düşerse monitöre bağlı olan çalışır. Çoğalt modunda iki monitör tek ekrandır: ana ekranınki çalışır,
  `type = "area"` bekler.
- Uygulamada: Kenar ve köşeler → **Bağlı olduğu yer** (Masaüstü | Monitör). Çizimdeki + ile eklenen kenar ya da köşe
  masaüstüne bağlanır; tek monitör için **Monitör**'ü seçin. İki monitörün arasındaki + doğrudan o monitöre bağlar.
- Bir monitör yalnız bu bilgisayarda geçişlerin dışında kalsın isterseniz `config_<Ad>.toml`'un `[general]` bölümüne
  `unused_displays = ["sol"]` yazın (uygulamada: Masamı düzenle → monitöre tıklayın → **geçişlerde kullan**).
  Kenarlar, tuşlar ve düğmeler onu bu bilgisayardan geçirmez, masaüstünün kenarı onsuz hesaplanır, ona bağlı
  tetikleyiciler bekler. Diğer bilgisayarlar etkilenmez.
- Aynı bilgisayarda hem Windows hem Linux varsa (çift açılış): Masamı düzenle → bilgisayara tıklayın → İşletim sistemi →
  **Windows ve Linux (çift açılış)**. İkisi aynı tuşu, adı ve monitör girişlerini kullanır; ekranlar, kenar ve köşeler her
  sistemin kendi dosyasındadır (`config_<Ad>-Windows.toml`, `config_<Ad>-Linux.toml`). Servis o an çalışan sistemin
  dosyasını okur; ortak klasörde ve uçan panoda bilgisayar “Ad (Windows)” ya da “Ad (Linux)” olarak görünür.
- Birden çok monitörde numara (`0`, `1`) yerine `rightmost` / `leftmost` kullanın; GNOME
  monitör numaralarını oturumdan oturuma değiştirebilir.
- Bir kenar veya köşe iki monitörün birleştiği yere düşerse imleç orada durmaz. `where`
  çıktısı ve günlük bunu `!!` ile işaretler.

Bölgeye `displays = [...]` ya da `layout = "..."` eklenirse monitörler de geçer.
`target_channel` bu bilgisayarın kendi kanalıysa (ya da yalnız `layout` verilmişse) bölge
klavye/fareyi geçirmez, yalnız monitörleri değiştirir; bkz. [Monitörler](#monitorler).

<a id="kisayollar"></a>

### Kısayollar (`[[hotkey]]`)

Kısayollar `common_config.toml`'dadır (tüm bilgisayarlarda aynı). Yalnız bir bilgisayarda geçerli
kısayollar o bilgisayarın `config_<Ad>.toml`'una yazılır ve ortak olanlara eklenir.

Kısayollar servisin içindedir ve yapılandırma dosyasından tanımlanır. Yazım her platformda aynıdır:

```toml
[[hotkey]]
keys = "ctrl+alt+shift+1"     # değiştiriciler: ctrl, alt, shift, super (win)
target_channel = 1
# devices = ["mouse"]         # isteğe bağlı: yalnız fareyi geçir
# no_screen = "devices"       # monitör seçilmemişse, hedefte ekran yoksa: "display" | "devices" (bkz. Bölgeler)
```

- **Ana tuş:** harf, rakam, `f1`..`f24`, ok tuşları, `home`, `end`, `pageup`, `pagedown`,
  `insert`, `delete`, `space`, `tab`, `escape`, `pause`, `scrolllock`, `backspace`, `enter`.
  Harf ve rakam en az bir değiştiriciyle kullanılmalı.
- **Geçiş zamanı:** Tuşlar bırakıldıktan sonra yapılır; diğer bilgisayara dönünce takılı
  Ctrl/Alt kalmaz.
- **Windows:** `RegisterHotKey` ile kaydedilir. Türkçe Q klavyede AltGr = Ctrl+Alt olduğu
  için Ctrl+Alt+rakam AltGr karakterlerini (`@`, `#`, `$`) engeller; araya Shift ekleyin.
- **Ubuntu (GNOME):** Kısayolu yardımcı GNOME eklentisi kaydeder. GNOME'un kendi
  kısayollarıyla çakışan bir kombinasyon kaydedilemez; bu durum günlükte yazar.
- **Diğer Linux masaüstleri (X11/Hyprland):** Servis içi kısayol yok. Masaüstünün kısayol
  ayarına `switch` komutunu tam yolla ekleyin, ör.
  `/usr/bin/python3 /home/KULLANICI/.local/share/kovmate/scripts/kovmate.py switch 1`.
  `~` işareti kısayol komutlarında çalışmaz.

<a id="switch-keys"></a>

### Hızlı Geçiş tuşları

#### `quick_switch_mode = "control"` (varsayılan)

Klavyedeki 1/2/3 tuşlarına basıldığında klavye kendisi geçmez. Tuş HID++
`REPROG_CONTROLS_V4` (`0x1B04`) ile servise yönlendirilir; servis **klavye ile fareyi
birlikte** basılan kanala geçirir. Hedef kesin bilinir, geçiş anında olur ve klavyenin
uykuya geçmesi fareyi taşımaz. Tuş, kenar ve kısayol aynı kurala uyar:

- Tetikleyicide monitör yazılıysa (`[quick_switch.N]`, bölgenin ya da kısayolun `displays` /
  `layout`'u) o monitörler geçer.
- Monitör yazılı değilse ve hedef bilgisayarda o an hiç ekran yoksa o bilgisayarın birincil monitörü de geçer
  (`[[computer]]` `primary`; bilinmiyorsa ya da N'ye bağlı değilse N girişi tanımlı ilk monitör). Hedefte zaten bir ekran varsa
  yalnız klavye ve fare geçer. Dizüstünün kendi ekranı ekran sayılır.
- Klavye zaten N bilgisayarındayken N tuşuna yeniden basmak (ikinci aşama): `repeat_displays` /
  `repeat_layout` yazılı değilse bu bilgisayara girişi olan bütün monitörler buraya geçer.
  İki basış arasında süre sınırı yoktur.
- Kenar ve kısayolda monitör seçilmemişse ayar sayfası "X bilgisayarında ekran yoksa" diye sorar
  (`no_screen`): o bilgisayarın birincil monitörünü de geçir ya da yalnız klavye ve fare. Soru geçiş anında
  sorulmaz; cevaplanmamışsa birincil monitör de geçer ve Dosyalar ve Aktarma önizlemesi uyarır. Klavye tuş yakalamayı desteklemiyorsa tuşlar
klavyenin kendi işini görür (yalnız klavye geçer) ve günlüğe uyarı yazılır.

```toml
[general]
quick_switch_mode = "control"                  # "control" (varsayılan) | "native"
quick_switch_devices = ["keyboard", "mouse"]   # basılınca geçecek cihazlar
# quick_switch_cids = [0x00D1, 0x00D2, 0x00D3] # tuş kodları farklıysa
```

Denetlemek için:

1. Klavye bir bilgisayardayken orada `check-quick-switch` çalıştırın. Komut tuşların
   yakalanıp yakalanamadığını söyler ve 20 saniyelik canlı test yapar. Önce o bilgisayarın
   kendi kanal tuşuna basın; test sırasında klavye geçmemeli.
2. Test başarısızsa (klavye desteklemiyorsa) **tüm bilgisayarlarda** `quick_switch_mode = "native"`
   yapıp servisleri yeniden başlatabilirsiniz.

Bilmeniz gerekenler:

- Klavye ayrılmadan önce tuşlar serbest bırakılır; varılan bilgisayarın servisi tuşları
  yeniden yakalar. O bilgisayarda servis çalışmıyorsa tuşlar orada normal çalışır.
- `kovmate stop`, `disable`, `restart` ve `uninstall` servisi düzgün kapatır; tuşlar
  serbest bırakılır. Servis aniden durursa (Görev Yöneticisi, çökme) tuşlar o bilgisayarda
  çalışmayabilir. `kovmate release-keys`, servisi başlatmak veya klavyeyi kapatıp açmak
  normale döndürür.
- Tuşlar yakalanamazsa ve `follow_keyboard = true` ise klavye takibi yedek olarak çalışır.

#### `follow_keyboard = true` (klavye takibi)

Hızlı Geçiş tuşları normal çalışır; klavye ayrılınca fare de peşinden gider. Alıcı klavyenin
ayrıldığını görür ama **nereye** gittiğini göremez. Bu, ağ kullanmadan şöyle çözülür:

1. Klavye ayrılınca servis farenin hafızasına (HID++ `CHANGE_HOST` çerezleri) "kanal X'ten
   klavye takibiyle gönderildi" notunu yazar ve fareyi `follow_keyboard_target`'a gönderir.
2. Fare vardığı bilgisayarda klavye yoksa oradaki servis notu okur ve fareyi kalan tek
   bilgisayara aktarır. Yanlış tahminde fare bir durak fazla uğrar, geçiş biraz uzar.

Gerekenler: **Üç bilgisayarda da** `follow_keyboard = true` ve farenin `check-follow`
testini geçmesi. Fare testi geçemezse her zaman `follow_keyboard_target`'a gider.

Not: Bazı klavyeler uykuya geçerken de "bağlantı koptu" bildirebilir; bu durumda fare
kendiliğinden geçer. `control` modunda bu sorun yoktur.

<a id="guvenlik"></a>

#### Güvenlik ve duraklatma

Ayarlar yanlışsa (ör. henüz olmayan bir bilgisayara giden kenar) klavye ve fare geri getirilemeyecek
bir kanala gidebilir. Bunu önlemek için üç önlem var:

1. **Görülmemiş bilgisayara otomatik geçiş yok** (`safe_targets = true`, varsayılan; Davranış). Servis
   her cihaza “kovmate bu kanalda çalışıyor” işareti bırakır (CHANGE_HOST çerezi). Kenar ve köşeler,
   “monitör kalmayınca” kuralı ve fare takibi, işareti olmayan kanala klavye ve fareyi götürmez;
   bölgenin monitörleri de geçmez, günlüğe uyarı yazılır. Hızlı Geçiş tuşu, kısayol ve Ana sayfadaki düğmeler
   yine geçirir (bilerek basılan tuş). Yeni bilgisayar, orada kovmate çalışırken cihazlar bir kez
   (ör. Hızlı Geçiş tuşuyla) oraya gidince tanınır. Çerezi olmayan eski cihazlarda denetim yapılmaz.
   Her bilgisayar cihazda gördüğü işaretleri kendi kaydına da yazar
   (`settings/seen_channels.json`): cihaz kapanıp açılınca çerezler silinse bile daha önce görülmüş
   kanala geçiş engellenmez. İşaret cihaz ve kanal başına bir kez yazılır (önce okunur), kayıt da
   yalnız yeni kanal öğrenilince; cihazın hafızası yıpranmaz. Tanılama → **Cihaz hafızasını oku**
   (`kovmate cookies`) işaretleri yalnız okuyup gösterir.
2. **Servisi duraklat**: Ana sayfadaki Servis kartında “15 dk duraklat”, “1 saat”, “Devam ettirene
   kadar” ve “Devam et”; komut satırında `kovmate pause [dakika]` / `kovmate resume`. Servis yeniden
   başlayınca duraklatma kalkar.
3. **Fare kendi düğmesiyle dönünce bekleme**: fare klavyesiz geri gelince 30 sn boyunca klavye ve
   fareyi taşıyan kenar ve köşeler çalışmaz; böylece imleç ekran kenarına değince hemen geri
   gönderilmez.

<a id="fare-gecis"></a>

#### Fareyle geçiş

**Farenin alttaki kanal düğmesi** fareyi kendisi geçirir. Bazı modellerde servis bu düğmeyi yakalar ve Hızlı Geçiş tuşu
gibi klavye, fare ve monitörü birlikte sıradaki bilgisayara geçirir. Yakalanamayan modellerde monitör zinciri kullanılır
(`follow_mouse = true`, varsayılan; uygulamada Geçiş tetikleyicileri › Klavye ve Fare):

1. Fare kanal düğmesiyle B'ye geçer. B'deki servis fareyi görür, klavye gelmemişse kendi birincil monitörünü
   (ya da B'ye girişi olup başka bilgisayarı gösteren ilk monitörü) B'ye çeker.
2. A'daki servis fare ayrılınca birkaç saniye monitörleri izler. Bir monitörün girişi değişip
   başka bilgisayara geçtiyse klavyeyi de oraya gönderir. Fare uykuya geçtiyse monitör değişmediği
   için bir şey olmaz.

Klavye geçiş anında uykudaysa fare ve monitör geçer; klavye uyandığında (bir tuşa basınca) aynı bilgisayara gönderilir.
Fare bu arada geri dönerse klavye yerinde kalır.

Üç bilgisayar ve iki monitörde de çalışır: A yalnız kendini gösteren monitörlere değil, her monitör
değişikliğine bakar. İki bilgisayarda da servis çalışmalıdır.

**Başparmak (hareket) düğmesi** (`mouse_switch_button = "gesture"`, varsayılan kapalı): düğmeye basınca
klavye, fare ve monitör sıradaki bilgisayara geçer, Hızlı Geçiş tuşu gibi. Açıkken düğmenin kendi
işi (farenin kendi yazılımındaki atamalar) çalışmaz. Başka bir düğme için tuş kodu yazılabilir; farenin
yönlendirilebilir tuşları tam tanıda ve `kovmate check-quick-switch` çıktısında `*` ile görünür.
Yeni modellerde kanal düğmesi yönlendirilebilir olarak görünürse aynı yolla kullanılabilir.

<a id="monitorler"></a>

### Monitörler (`[[display]]`, `[[layout]]`)

Monitörlerin giriş kaynağı VESA DDC/CI (VCP `0x60`) ile değiştirilir: Windows'ta sistemdeki
`dxva2.dll`, Linux'ta ekran kartının I²C hatları kullanılır. Ek program (ControlMyMonitor,
ddcutil) gerekmez. Linux kurulumu gereken izni (`i2c-dev` ve udev kuralı) kendisi ayarlar.

#### 1. Monitörleri tanıyın

Her bilgisayarda `kovmate display list` çalıştırın. Seri
numaralarını ve her bilgisayarın hangi girişle bağlı olduğunu (ör. Ubuntu DisplayPort-1,
Windows HDMI-1) not edin. Aynı model monitörleri seri numarasıyla ayırın; sıra numarası ve
Windows'taki `DISPLAY1/2` adları ekran ayarları (Genişlet/Çoğalt) değişince değişebilir.

#### 2. Yapılandırmada tanımlayın

Bu bölüm her bilgisayarın yapılandırmasında aynı olabilir:

```toml
[[display]]
name = "sol"
match = "SERIAL-LEFT"                     # seri numarası (önerilen), model veya bağlantı adı
inputs = { 1 = "hdmi1", 2 = "dp1" }    # kanal -> bu monitörün o bilgisayardaki girişi (bir girişe tek bilgisayar)
# force = false                        # true: zaten o girişte olsa da komut gönder

[[display]]
name = "sag"
match = "SERIAL-RIGHT"
inputs = { 1 = "hdmi1", 2 = "dp1" }

[[layout]]                             # adlandırılmış düzen: hangi monitör hangi kanalı göstersin
name = "karma"
displays = { sol = 2, sag = 1 }

[[layout]]
name = "ikisi-windows"
displays = { sol = 1, sag = 1 }        # tüm monitörler kanal 1'e: klavye ve fare de geçer
# move_devices = false                 # geçmesin
```

Monitör ve bilgisayar sayısı sınırlı değildir (3 kanala kadar). Her monitöre yalnızca bağlı
olduğu kanallar yazılır.

#### 3. Tetikleyicilere bağlayın

| Nerede | Ayar | Etkisi |
|---|---|---|
| `[[hotkey]]`, `[[zone]]` | `displays = ["sag"]` | Klavye/fareyle birlikte bu monitörler de hedef kanala geçer |
| `[[hotkey]]`, `[[zone]]` | `layout = "karma"` | Düzen uygulanır |
| `[[hotkey]]`, `[[zone]]` | yalnız `layout` (`target_channel` yok) | Yalnız monitörler; klavye/fare yerinde kalır. Düzen **tüm monitörleri tek bir bilgisayara** geçiriyorsa klavye ve fare de oraya geçer (`move_devices = false` ile kapatılır). Uygulamadaki “Monitör yerleşimi uygula” ve `display layout` komutu da aynı şekilde davranır. |
| Genel kural | — | Bir tetikleyici (kısayol, bölge, Hızlı Geçiş, uygulama düğmesi, `display switch N`) **tanımlı tüm monitörleri bu bilgisayar dışında tek bir bilgisayara** geçiriyorsa klavye ve fare de oraya geçer; yoksa geri dönmek yalnız klavyedeki Hızlı Geçiş tuşuyla mümkün olurdu. Ayrıca her monitör geçişinden sonra (elle giriş değiştirme dahil) **bu bilgisayara bağlı monitörlerin girişleri okunur**; hepsi aynı başka bilgisayarı gösteriyorsa klavye ve fare de oraya geçer (bir monitörün girişi okunamazsa geçmez). Kapatmak için `devices_follow_displays = false` (`common_config.toml`; uygulamada Davranış). Düzende `move_devices = false` o düzen için ikisini de kapatır. |
| Yerlerini denetle | — | Ana sayfadaki masa çiziminin altında ve Masamı düzenle'de monitörlerin üstünde durur. Tıkladığınız monitör masada iki saniye kararır. Monitörler genişletilmişse ve masanızdaki sıra ekran ayarlarındakinden farklıysa kovmate ekran ayarlarını açmanızı önerir; orada düzeltince yeni yerleri kendiliğinden alır. |
| Çoğalt modu | — (kendiliğinden algılanır) | Bir bilgisayarda monitörler **çoğalt** modundaysa (Windows: "Bu ekranları çoğalt"; Linux: GNOME/X11'de aynı görüntü) o bilgisayar onları tek ekran sayar. Geçişlerde yine yalnız tetikleyicide yazan monitörler geçer; diğeri bu bilgisayarın görüntüsünü göstermeye devam eder. Başka bir ekran konumuna tanımlı bölgeler çoğalt modunda tetiklenmez; servis günlüğü ve uygulama (Kenar ve köşeler, Algıla) bunu uyarır. Bu modda hangi monitörün solda durduğunu işletim sistemi bildirmez: Masamı düzenle'de **Yerlerini denetle**'yi seçin, tıkladığınız monitör masada iki saniye kararır; çizimdeki sıra ters ise ⇄ ile değiştirin. Üç ve daha çok monitörde **Başla**'ya basın: monitörler sırayla kararır, her seferinde kararanın masadaki yerine tıklarsınız. Üst üste duran varsa **Üst üste duran monitör var**'ı işaretleyin (iki monitörde: **Üst üste duruyorlar**). |
| Elle geçiş | `primary = "sag"` (`common_config.toml` `[[computer]]`) | Ana sayfadaki “Klavye ve fare →” düğmesiyle ya da `switch N` ile elle geçişte, hedef bilgisayarda hiç monitör yoksa onun birincil monitörü de oraya geçer (klavye/fare ekransız bir bilgisayarda kalmasın). Elle yazılmaz: her bilgisayar Kaydet'te işletim sistemindeki birincil monitörünü yazar; birincili değiştirince o bilgisayarda yeniden kaydedip ortak dosyayı paylaşın. Bilinmiyorsa hedef kanala girişi tanımlı ilk monitör geçer. |
| `[[hotkey]]`, `[[zone]]` | `target_channel` = bu bilgisayar + `displays` | Monitörleri bu bilgisayara çeker; klavye/fare yerinde kalır |
| `[quick_switch.N]` | `displays`, `layout` | Hızlı Geçiş N'e basınca |
| `[quick_switch.N]` | `repeat_displays`, `repeat_layout` | Zaten kanal N'deyken N'e tekrar basınca |

`[quick_switch.N]` ayarları `quick_switch_mode = "control"` iken çalışır (tuşun hangi kanala
basıldığını ancak o zaman biliriz).

Örnek: Ubuntu iki monitörde, Windows yalnız sağda.

```toml
[quick_switch.1]              # 1: klavye/fare ve sağ monitör Windows'a; sol Ubuntu'da kalır
displays = ["sag"]

[quick_switch.2]              # 2: klavye/fare Ubuntu'ya; sağ monitör Windows'ta kalır
displays = []
repeat_displays = ["sag"]    # Ubuntu'dayken 2'ye tekrar basınca sağ monitör de Ubuntu'ya
```

Fare bölgesinde de aynı satır kullanılır. Örnek: Ubuntu'da sağ üst köşeden kanal 1'e geçerken
sağ monitör de Windows'a geçsin, sol monitör Ubuntu'da kalsın:

```toml
[[zone]]
name = "Sağ üst köşe"
type = "rect"
x = 1915
y = 0
w = 6
h = 6
monitor = "leftmost"
target_channel = 1
dwell_ms = 400
displays = ["sag"]           # yeni satır; yazılmazsa monitörlere dokunulmaz
```

`kovmate check` çıktısında bölgenin yanında `+ ekranlar sag -> kanal 1` görünür.

#### Yalnız fareyle monitörü bu bilgisayara almak

Örnek: Ubuntu'da (kanal 2) fare sol monitörün sağ kenarına gelince sağ monitör de Ubuntu'ya
geçsin; klavye/fare yerinde kalsın. Hızlı Geçiş 2'ye iki kez basmanın fareyle yapılanıdır.
Hedef kanal bu bilgisayarın kendi kanalıdır:

```toml
[[zone]]
name = "Sağ monitörü Ubuntu'ya al"
type = "edge"
edge = "right"
monitor = "leftmost"
span = [0.1, 0.9]            # köşelerdeki diğer bölgelerle çakışmasın
target_channel = 2           # bu bilgisayar: klavye/fare geçmez
displays = ["sag"]
dwell_ms = 400
```

Monitör zaten Ubuntu'nun girişindeyse komut gönderilmez (bkz. aşağıda). Bu bölgeler günlüğe
yalnız monitör gerçekten geçince yazar.

Bölgenin nereye konacağı, sağ monitör Windows'u gösterirken Ubuntu'nun onu görüp görmediğine
bağlıdır. Sağ monitör Windows'tayken Ubuntu'da `kovmate where` çalıştırın:

- **Tek monitör listeleniyorsa** (monitör HDMI'ye geçince DisplayPort bağlantısı düşüyor):
  yukarıdaki örnek doğrudur; sol monitörün sağ kenarı gerçek bir ekran kenarıdır.
- **İki monitör listeleniyorsa** (Ubuntu sağ monitörü hâlâ masaüstüne katıyor): imleç sol
  monitörün sağ kenarında durmaz, görünmeyen sağ monitöre geçer. O zaman bölgeyi sağ
  monitörün alanına koyun:

  ```toml
  [[zone]]
  name = "Sağ monitörü Ubuntu'ya al"
  type = "rect"
  x = 1920                   # sağ monitörün sol üst köşesi (where çıktısından)
  y = 0
  w = 1920
  h = 1080
  target_channel = 2
  displays = ["sag"]
  dwell_ms = 400
  ```

  İmleç görünmeyen sağ monitöre geçip 400 ms kalınca monitör Ubuntu'ya alınır. Sağ monitör
  zaten Ubuntu'dayken de imleç oraya her girişte monitörün girişi okunur, ama komut
  gönderilmez.

  Bölge bütün monitörü kaplasa da aynı monitördeki diğer bölgeler (ör. sağ kenardan başka
  bilgisayara geçiş) çalışmaya devam eder: klavye/fare geçiren bölgeler önceliklidir ve yalnız
  ekran bölgeleri diğerlerini kilitlemez. Yalnız ekran bölgesi, imleç ondan çıkıp yeniden
  girince tekrar tetiklenir.

  `dwell_ms` ayarı: kısa tutarsanız (ör. `100`) sınırı geçer geçmez alınır; ama imleç yanlışlıkla
  sağa kaçınca da Windows ekranı gider. `300`–`500` kasıtlı bir duraklama ister.

#### Bilmeniz gerekenler

- **Komut yalnız gerekince gönderilir.** Önce monitörün şu anki girişi okunur. Monitör zaten
  istenen girişteyse komut gönderilmez; günlüğe `Ekranlar zaten doğru girişte, komut
  gönderilmedi: ...` yazılır. Giriş okunamazsa komut yine gönderilir.
  - Her seferinde göndermek için: `[general]` içinde `display_force = true` (tüm monitörler)
    ya da `[[display]]` içinde `force = true` (yalnız o monitör). Varsayılan `false`.
    `[[display]]` içindeki `force`, genel ayarı o monitör için ezer.
  - Elle: `display set -f SERIAL-RIGHT hdmi1`.
  - `force = true`, girişi yanlış bildiren monitörler için düşünülmüştür.
- Monitöre komutu, tuşa basılan bilgisayar gönderir; o monitörün kablosu bu bilgisayara bağlı
  olmalı. Bağlı değilse o monitör atlanır ve günlüğe yazılır.
- Bazı monitörler komutu yalnızca o an gösterdikleri girişten kabul eder. Bu monitörleri başka
  bilgisayardan geri çağıramazsınız. `display set` ile bir kez deneyin.
- Windows'ta ekran "Genişlet" modundaysa, Ubuntu'yu gösteren monitör de Windows masaüstünün
  parçası sayılmaya devam eder; fare veya pencere o tarafa giderse görünmez olur.

[↑ İçindekiler](#icindekiler)

---

<a id="sorunlar"></a>

## 5. Sorunlar

<a id="hata-ayiklama"></a>

### Hata ayıklama

Bir geçiş beklendiği gibi olmadığında önce günlüğe bakın. Servis her olayı (bölge, kısayol,
Hızlı Geçiş, monitör, hata) zamanıyla birlikte günlüğe yazar.

#### 1. Hızlı bakış (Linux ve Windows'ta aynı)

| Komut | Ne gösterir |
|---|---|
| `kovmate status` | Servis çalışıyor mu, açılışta başlıyor mu, sürüm, son 10 günlük satırı |
| `kovmate log -n 100` | Günlüğün son 100 satırı |
| `kovmate log -f` | Günlüğü canlı izler (Ctrl+C ile çıkılır) |
| `kovmate check` | Yapılandırma hataları; hangi bölge, kısayol, ekran ve Hızlı Geçiş ayarının kullanılacağı |

En kullanışlı yöntem: bir pencerede `kovmate log -f` açın, sorunlu geçişi tekrarlayın ve
o anda düşen satırlara bakın.

#### 2. Linux: journalctl

Servis systemd **kullanıcı** servisidir (`--user`); günlük journald'dadır. `sudo` gerekmez.

```bash
journalctl --user -u kovmate -f                    # canlı izle
journalctl --user -u kovmate -b                    # bu açılıştan beri
journalctl --user -u kovmate --since "10 min ago"  # son 10 dakika
journalctl --user -u kovmate --since "08:30" --until "08:45"
journalctl --user -u kovmate -p warning            # yalnız uyarı ve hatalar
journalctl --user -u kovmate -b > kovmate-log.txt       # dosyaya kaydet (paylaşmak için)
systemctl --user status kovmate                    # servis durumu, çıkış kodu
```

Servis çökerse systemd 5 saniye sonra yeniden başlatır. `systemctl --user status` çıktısında
`Active:` satırı ve günlükteki `Traceback` satırları çökmenin nedenini gösterir.

#### 3. Windows: günlük dosyası

Günlük dosyası `%LOCALAPPDATA%\kovmate\logs\service.log` konumundadır (eski sürümlerdeki
`log.txt` ilk açılışta taşınır). Eski kayıtlar saklama süresine göre silinir (Sistem → Servis ve Tanılama → Günlükler → Günlük
ayarları). Servis beklenmedik bir hatayla durursa hatanın ayrıntısı (traceback) da bu dosyaya yazılır.

```powershell
Get-Content "$env:LOCALAPPDATA\kovmate\logs\service.log" -Wait -Tail 50       # canlı izle
Select-String "$env:LOCALAPPDATA\kovmate\logs\service.log" -Pattern "WARNING|ERROR"
notepad "$env:LOCALAPPDATA\kovmate\logs\service.log"
```

<a id="tani"></a>

#### Günlük klasörü ve tam tanı

Sorunu anlamak için gereken her şey tek klasörde: yapılandırma klasöründeki **`logs/`**
(Windows `%LOCALAPPDATA%\kovmate\logs`, Linux `~/.config/kovmate/logs`).

| Dosya | İçinde |
|---|---|
| `service.log` | Servis günlüğü (Linux'ta journald'a ek olarak) |
| `activity_log.jsonl` | Uygulamadan yapılan her işlem (komut, kaydetme, içe aktarma …) ve çıktısı |
| `install-<tarih>-<işlem>.log` | Tarayıcıdan yapılan kurulum/güncelleme/kaldırma çıktısı (Windows'ta `install-web-*.log`: kurulum sunucusunun tanı günlüğü) |
| `diagnose-<tarih>.txt` | **Tam tanı** raporu (son 10) |
| `kovmate-diagnostics-<bilgisayar>-<tarih>.md` | Tek dosyalık tanı: rapor + günlükler + yapılandırma, Markdown (son 5) |

**Tam tanı:** Uygulamada **Sistem → Servis ve Tanılama → Tanılama → Tam tanı → Tanıyı çalıştır** ya da `kovmate diagnose`. Sürüm,
sistem, yollar, settings.json, yapılandırma denetimi, devreye alma, alıcı/Bluetooth/klavye/fare/monitörler
(dahili ekran, DDC/CI okuması), ekran düzeni, servis durumu, son 300 günlük satırı, son işlemler ve
kurulum günlükleri tek rapora yazılır. Bir sorun bildirirken **Tanı paketini indir (zip)** düğmesiyle
(ya da `kovmate diagnose --zip`) oluşan tek dosyayı gönderin; içinde `logs/` klasörü ve yapılandırma
dosyaları vardır. `logs/` klasörünü elle sıkıştırıp göndermek de yeterlidir.

**Kısa tanı:** Dosya gönderemiyorsanız **Sistem → Servis ve Tanılama → Tanılama → Kısa tanı** sekmesi. Süreyi seçin (son 10 dakika, 30 dakika, 1 saat)
ve **Kısa tanıyı göster**'e basın: başta bulgular, sonra durum, ayarlar ve o sürenin günlüğü yaklaşık 60 satırda
açılır; yinelenen uyarı bir kez, sayısıyla yazılır. Metni okuyup **Kopyala** ile alırsınız. Bilgisayar ve kullanıcı adları,
monitör seri numaraları, ağ yolları ve adresler gizlenir; monitör, bölge ve hazır ayar adları kendi yazdığınız gibi kalır.
En iyi sonuç için sorunu yaşadıktan hemen sonra alın.

**Zip gönderilemiyorsa** (ör. şirket ağı dosya yüklemeyi engelliyorsa): **Tek dosya olarak indir (.md)**
ya da **Panoya kopyala (.md)** (ya da `kovmate diagnose --md`). Aynı bilgiler (tam tanı raporu, `logs/`
içindeki günlükler, yapılandırma dosyaları, settings.json) tek bir Markdown metninde toplanır ve `logs/` klasörüne
de yazılır; metni e-postaya ya da sohbete yapıştırabilirsiniz. Uzun günlüklerin yalnız son kısmı alınır
(dosya başına son 1500 satır / 200 KB; kısaltılan dosyada not düşülür).

#### 4. Ayrıntılı mod (debug)

Normal günlük yalnız önemli olayları yazar. Bağlantı bildirimleri, klavye takibi ve kısayol
sorguları gibi ayrıntılar için servisi durdurup ön planda `-v` ile çalıştırın:

```
kovmate stop
kovmate -v run
```

Günlük ekrana akar. Sorunu tekrarlayın, sonra Ctrl+C ile durdurun ve servisi geri başlatın:
`kovmate start`. Pencereyi Ctrl+C yerine kapatırsanız Hızlı Geçiş tuşları yakalı
kalabilir; o durumda `kovmate release-keys` çalıştırın.

Linux'ta ekrana akanı dosyaya da yazmak için: `kovmate -v run 2>&1 | tee kovmate-debug.txt`.

#### 5. Donanımı tek tek denemek

Servisi durdurup (`kovmate stop`) şu komutlarla parçaları ayrı ayrı deneyin:

| Komut | Neyi doğrular |
|---|---|
| `kovmate list` | Alıcı bulunuyor mu, klavye/fare görünüyor mu, bu bilgisayarın kanalı |
| `kovmate where` | Monitör koordinatları, bölgeler ve canlı imleç konumu |
| `kovmate switch 1` | Klavye/fare kanal değişimi (servisten bağımsız) |
| `kovmate check-quick-switch` | Hızlı Geçiş tuşları yakalanabiliyor mu |
| `kovmate check-follow` | Fare, klavye takibindeki yönlendirmeyi destekliyor mu |
| `kovmate display list` | Monitörler DDC/CI ile görünüyor mu, şu anki girişleri |
| `kovmate display set SERIAL-RIGHT hdmi1` | Tek monitörün girişi değişiyor mu |
| `kovmate display diag` | Linux: monitör bulunamazsa I²C tanı bilgisi |

#### 6. Günlükte neye bakılır

Servis başlarken şuna benzer satırlar yazar; eksik olan satır sorunun yerini gösterir:

```
kovmate v2.1
Yapılandırma: /home/<kullanıcı>/.config/kovmate/config/config_<Ad>.toml
Alıcı: /dev/hidraw3 (…)
İmleç arka ucu: gnome
Hızlı Geçiş modu: control (tuşlar yakalanır, klavye + fare birlikte geçer)
Etkin kanallar: 1, 2, 3
Kısayol: ctrl+alt+shift+1 -> kanal 1
Kısayol: ctrl+alt+shift+u -> düzen 'ikisi-ubuntu'
Klavye bağlandı, Hızlı Geçiş tuşları kullanıma hazır (<klavye>): kanal 1, 2, 3
Monitörler: ...  (birincil: 0)
```

Her olay için beklenen satırlar:

| Olay | Beklenen satırlar |
|---|---|
| Fare bölgeye girdi | `Bölge 'Sağ üst köşe' (1919,2) tetiklendi` → `-> kanal 1: <klavye>, <fare>` |
| Kısayol | `Kısayol ctrl+alt+shift+1 -> kanal 1` → `-> kanal 1: ...` |
| Hızlı Geçiş tuşu | `Hızlı Geçiş 1 basıldı -> kanal 1` → `-> kanal 1: ...` |
| Monitör geçişi | `Ekranlar: sag -> HDMI-1 (kanal 1)` ya da monitör zaten oradaysa `Ekranlar zaten doğru girişte, komut gönderilmedi: sag (HDMI-1)` |
| Ekran kilidi | `Ekran kilitlendi: bölgeler ve kısayollar duraklatıldı` |

Sık görülen uyarılar ve anlamları:

| Satır | Anlamı |
|---|---|
| `Alıcı bulunamadı` / `açılamadı: izin yok` | Alıcı takılı değil ya da udev izni yok (Linux'ta alıcıyı çıkarıp takın) |
| `Kısayol ... kaydedilemedi` | Kısayol başka bir uygulamada ya da GNOME'da kullanılıyor |
| `GNOME eklentisine ulaşılamadı` | Kurulumdan sonra oturum kapatılıp açılmamış |
| `... bu bilgisayarda bulunamadı, atlandı (slot N: çevrimdışı ...)` | Cihaz o an başka bilgisayarda ya da kapalı; geçiş komutu ona gönderilemedi. Parantez içinde nedeni yazar: `çevrimdışı` (başka bilgisayarda/kapalı), `yanıt gecikti` (bağlı ama meşgul; servis kendisi yeniden dener) |
| `Ekran 'sag' (...) bu bilgisayarda bulunamadı` | Monitörün kablosu bu bilgisayara bağlı değil ya da DDC/CI kapalı |
| `Ekran 'sag' geçirilemedi` | Monitör DDC komutunu reddetti; `display set` ile elle deneyin |
| `İmleç okunamıyor, bölgeler duraklatıldı` | Masaüstü oturumu kilitli/değişiyor; geçici olabilir |

#### 7. Hata bildirirken

Şunları birlikte gönderin:

- Ne yaptınız ve ne bekliyordunuz, yaklaşık saatiyle (ör. "08:40'ta sağ üst köşeye gittim,
  sağ monitör geçmedi").
- `kovmate check` çıktısı.
- **Tanı paketi** (Sistem → Servis ve Tanılama → Tanılama → Tanı paketini indir, ya da `kovmate diagnose --zip`): günlükler,
  işlem günlüğü, kurulum günlükleri ve yapılandırma tek zip'te. Ya da `logs/` klasörünü sıkıştırın.
- Mümkünse aynı olayın `kovmate -v run` ile alınmış ayrıntılı çıktısı.

<a id="sorun-giderme"></a>

### Sorun giderme

- **`Failed to connect to user scope bus` / `$DBUS_SESSION_BUS_ADDRESS and $XDG_RUNTIME_DIR not
  defined` (Linux):** Komut, masaüstü oturumunun servis yöneticisine (`systemd --user`)
  ulaşamayan bir terminalden çalıştırılmış. Nedenleri ve çözümleri:
  - **`sudo bash scripts/install-linux.sh` ya da `sudo kovmate ...`:** sudo'suz çalıştırın. Artık
    kurulum ve komutlar root ile çalıştırılınca durup bunu söyler.
  - **`su - kullanıcı` ya da SSH:** Masaüstü oturumu açıksa program oturumu kendisi bulur. Oturum
    açık değilse dosyalar kurulur ama servis başlatılamaz. Masaüstünde oturum açıp oradaki bir
    terminalde `kovmate enable` çalıştırın.
- **"Alıcı bulunamadı" / izin hatası (Linux):** udev kuralı kurulduktan sonra alıcıyı çıkarıp
  takın. `ls -l /dev/hidraw*` ve `getfacl /dev/hidrawN` ile erişimi kontrol edin.
- **`list` cihaz göstermiyor:** Cihaz yalnızca o an bu bilgisayara bağlıysa yanıt verir.
  Birden çok klavye veya fare eşliyse `[devices]` bölümünde `keyboard = "<ad>"` /
  `mouse = "<ad>"` ile adla seçin.
- **Windows'ta komut bulunamıyor:** Kurulumdan sonra **yeni** bir PowerShell / komut istemi
  penceresi açın; PATH değişikliği açık pencerelere yansımaz.
- **Komut "invalid literal" gibi eski hatalar veriyor:** Kurulu dosya eski. [Güncelleme](#guncelleme)
  bölümündeki gibi zip'i boş bir klasöre açıp kurulumu yeniden çalıştırın.
- **Klavye ve farenin kendi yazılımı (üreticinin ayar programı):**
  - Bölge ve kısayol geçişleriyle aynı anda çalışabilirler; bu araç farklı bir HID++ yazılım
    kimliği (`0x0D`) kullanır.
  - `control` modunda bu programlar da klavyenin tuş ayarlarını değiştirirse birbirini
    bozabilir. Sorun olursa önce onları kapatıp deneyin.
- **Ubuntu 20.04 ve yeni USB alıcıları:** 20.04'ün standart çekirdeği (5.4) yeni alıcıları tanıyan
  sürücüyü içermeyebilir. Klavye/fare yine çalışır ve bu araç alıcıyla doğrudan
  konuştuğu için etkilenmez; sorun yaşarsanız HWE çekirdeğini kurun
  (`sudo apt install linux-generic-hwe-20.04`).
- **Monitör bulunamıyor / giriş değişmiyor:**
  - Monitör menüsünde DDC/CI açık olmalı.
  - Linux'ta kurulumdan sonra oturumu bir kez kapatıp açın; sorun sürerse
    `kovmate display diag` çıktısına bakın.
  - NVIDIA'lı bazı Linux sistemlerinde sürücü ayarı gerekir:
    `/etc/modprobe.d/nvidia-i2c.conf` içine
    `options nvidia NVreg_RegistryDwords=RMUseSwI2c=0x01;RMI2cSpeed=100` yazıp yeniden başlatın.
- **Birden fazla alıcı:** Servis her bilgisayarda bulduğu ilk alıcıyı kullanır. Klavye ve fare
  farklı alıcılardaysa yalnız birini yönetir.

[↑ İçindekiler](#icindekiler)

---

<sub>kovmate · [Başa dön](#top)</sub>

<sub>Klavye, fare ve monitöre komut gönderir; kullanım sorumluluğu
size aittir.</sub>
