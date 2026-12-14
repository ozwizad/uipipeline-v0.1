# Full reference (old SKILL.md). Do NOT read whole: grep for the topic you need.


# uipipe ile Godot arayüzü

uipipe bir komut satırı aracıdır (Python). Arayüzü elle .tscn/.tres yazarak kurma; bu aracı çağır. Araç ekranı kurar,
Godot'ta render alır ve denetler. Sen raporu okuyup spec'i düzeltirsin.

Kurulum (bir kez): `pip install -r <uipipe>/requirements.txt`. Godot yolu `--godot` ile verilir (ör. `C:\Godot\Godot_v4.7.2.exe`).
Komutları `<uipipe>` klasöründen çalıştır: `python -m uipipe...`

## 1. Oyunun başında: asset klasörünü katalogla (bir kez, sonra her yeni dosyada tekrar)

```
python -m uipipe.assets scan <asset_klasörü>
```

- Asset'leri tek tek açma. Önce `<asset_klasörü>/.uipipe/catalog.md` dosyasını oku. Orada her asset'in türü (buton, panel, çubuk, ikon, arka plan, sprite, tileset, font), buton hâlleri, çubuk parçaları ve uyarılar var.
- Görmen gerekiyorsa sadece ilgili türün `contact_<tür>_<n>.png` sayfasına bak. Numaralar `contact_index.json` ile id'ye çevrilir.
- Tarama artımlıdır: değişmeyen dosyalar önbellekten gelir. ~900 dosya ilk seferde 10-20 sn sürer, sonrakiler daha kısa.
- İsim aramak için: `python -m uipipe.assets find <catalog.json> "altın ikonu"`. Türkçe/İngilizce gevşek eşleşir.

## 2. İhtiyaç listesini yaz (bir kez, oyun tasarımından)

`<asset_klasörü>/.uipipe/needs.json` dosyasını oluştur:

```json
{"art_style": "oyunun sanat stili tek cümle (GDD'den)",
 "panels": ["dialog", "card"], "buttons": ["play", "shop"],
 "bars": [{"name": "hp", "color": "red"}, {"name": "mana", "color": "blue"}],
 "icons": ["gold", "gem", "sword"], "backgrounds": ["main_menu", "battle"], "alphabet": false}
```

Ekran kurdukça spec'lerde geçen asset'ler bu listeye kendiliğinden eklenir.

## 3. Her ekran: layout spec yaz ve kur

Spec'i `<oyun>/ui_specs/<ekran>.json` olarak yaz. Yapı container'larla kurulur, böylece her telefon boyutunda ve uzun metinde düzgün çalışır:

```json
{"screen": "MainMenu", "background": "main_menu", "pad": 36,
 "layout": {"type": "vbox", "gap": 22, "children": [
   {"type": "hbox", "children": [{"type": "icon", "asset": "gold", "size": 44},
                                 {"type": "label", "id": "gold", "text": "0", "style": "heading"}]},
   {"type": "label", "text": "OYUN ADI", "style": "title"},
   {"type": "panel", "asset": "card", "pad": 20, "children": [
      {"type": "bar", "id": "hp", "asset": "hp", "value": 70, "expand": true}]},
   {"type": "spacer", "expand_v": true},
   {"type": "button", "id": "play", "text": "OYNA", "size": [420, 96], "align": "center"}]}}
```

- Türler: vbox, hbox, grid (columns), margin, panel, scroll, label (style: title|heading|body|small), button (icon, disabled), icon, image, bar (value, max, color), spacer.
- Ortak anahtarlar: id (script erişimi ve buton aksiyonu), size [w,h] (en küçük boyut), expand, expand_v, align (start|center|end|fill).
- Liste veya grid içindeki tekrar eden butonlara aynı id'yi ver. Hangisinin basıldığını `index` söyler.
- Çözünürlük 720x1280 (dikey). Dokunma hedefleri en az 44 px olmalı.

Kurmak için:

```
python -m uipipe.compose <oyun>/ui_specs/main_menu.json --catalog <asset_klasörü>/.uipipe/catalog.json --game <oyun> --godot <godot>
```

Çıktılar:
- `res://ui/kit/`: tema, dokular, fontlar. Bütün ekranlar bunu paylaşır. Elle düzenleme, her kurulumda yeniden yazılır.
- `res://ui/screens/<Ekran>.tscn` ve `.gd`

Raporu oku:
- `errors` boş olmalı.
- `audit.layout_overflow` boş olmalı. Doluysa adı geçen düğümün içeriğini küçült (size, columns, pad).
- `audit.long_text_overflow` boş olmalı.
- `audit.small_touch_targets` boş olmalı.
- `fallbacks`: geçici parçayla kurulanlar.
- Render'a (`<Ekran>_render.png`) bir kez bak.

Oyun kodundan bağlamak için:

```gdscript
var s = preload("res://ui/screens/MainMenu.tscn").instantiate()
add_child(s)
s.action.connect(func(id, index): if id == "play": start_game())
s.set_text("gold", str(gold)); s.set_value("hp", hp); s.set_icon("slot", tex); s.node("gold")
```

Oyun mantığını ayrı scriptlerde tut; üretilen .tscn/.gd dosyaları yeniden kurulumda ezilir.

## 4. Eksik asset'ler

Oyun beklemez: eksik ikon için harfli rozet, eksik çubuk için yeniden renklendirilmiş çubuk, eksik buton hâlleri için türetilmiş hâller, eksik arka plan için gradyan kullanılır.

1. `<asset_klasörü>/.uipipe/missing.md` dosyasını oku. Her eksik için dosya adı ve stili gömülü bir Gemini promptu var.
2. Kullanıcıya promptları **sohbette doğrudan** ver: her parça için bir prompt, kendi başına yeterli olsun. Dosya olarak verme, Canva önerme.
3. Kullanıcı Gemini çıktılarını belirtilen adlarla asset klasörüne atar (alt klasör fark etmez).
4. `scan` komutunu, ardından etkilenen ekranlar için `compose` komutunu yeniden çalıştır. Gerçek dosya geçicinin yerini kendiliğinden alır. Çoklu parçalı çıktılar (4 hâlli buton satırı, boş+dolu çubuk, alfabe) `requests.json` sayesinde kendiliğinden bölünür ve adlandırılır.

"Gerekli" bölümünü kullanıcıya hemen ilet. "İsteğe bağlı" bölümü için sor, dayatma.

## 5. Tasarım görseli (mockup) varsa: referans modu

Gemini'nin çizdiği bir ekran görseli birebir uygulanacaksa:

```
python -m uipipe <spec.json> --game <oyun_ayarı.json> --pack <klasör> --out <çıktı> --godot <godot> --assets <catalog.json> [--models remote]
python -m uipipe.install <çıktı> --game <oyun> --name <ekran> --patch-project
```

- Spec, öğe kutularını içerir. Taslağını EVREN ile çıkarmak için: `python -m uipipe.llm ref.png ...`
- Elemanlara `"asset": "<ad>"` ya da spec'e `"assets": "auto"` verirsen çizilmiş parça kesilmez; katalogdaki temiz asset kullanılır.
- `--models remote` seçeneği Colab servisini (not defterinin 8. hücresi; `UIPIPE_REMOTE` ve `UIPIPE_REMOTE_KEY` ortam değişkenleri) kendisi çağırır. Servis açık değilse bu seçeneği kullanma; araç onsuz da çalışır.

## 6. Var olan bir oyun ekranını referansa benzetmek (restyle)

Oyunun mantığı, node yolları ve sinyalleri korunur; sadece görünüm değişir.

```
python -m uipipe <spec> ... --out <çıktı>                         # referanstan stiller (5. adım)
python -m uipipe.restyle suggest <çıktı> <oyun> res://scenes/X.tscn --setup res://uipipe_setup.gd > bind.json
python -m uipipe.restyle apply <çıktı> <oyun> res://scenes/X.tscn bind.json --name x [--layout --setup ...]
```

- `uipipe_setup.gd` (`static func setup(root)`): ekranın açılması için gereken oyun durumunu kurar. Örnek: `GameManager.current_room_type = "merchant"`.
- `bind.json`'u kontrol et: puanı düşük eşleşmeleri sil.
- `code_built` listesindeki node'lar kodla oluşur; script'te `theme_type_variation` atanarak stillenir.
- `--layout` çakışma raporlarsa (`conflicts`) oyunun düzeni korunur. Kullanıcıya hangi yolu istediğini sor: içeriği küçültmek, referansı değiştirmek ya da düzeni elle kurmak.
- Önce projenin bir kopyasında dene; `apply` değiştirdiği dosyaların eskisini `_backup/` klasörüne koyar.

## Dürüstlük ve öğrenme (zorunlu)

- `LESSONS.md` dosyasını işe başlamadan oku.
- Bir ekranı elle düzelttiysen kullanıcıya "elle yaptım" de. Motorun düzeltmesiz çıktısını ayrıca göster.
- Motor yeni bir ekranda yanılırsa kodda düzelt ve `LESSONS.md`'ye bir satır ekle: ne oldu, neden, ne değişti.
- Motoru değiştirdikten sonra eski ekranlarda gerileme var mı kontrol et (`runall`), ardından en az bir yeni ekranda dene. Skoru, motorun ayar yapıldığı ekranlardan verme.
- Asset taramasında Gemini ✦ filigranı uyarısı çıkarsa kullanıcıya bildir. `python -m uipipe.assets clean <katalog>` filigranı siler; asıl dosya `*.orig.png` olarak saklanır.
- Denetimde `text_overlap` ve `tiny_text` boş olmalı.
- Oyunun kendi kurallarına uy (dil, stil). Merge Fate'te arayüz metni İngilizce.

## Yapma

- Yüzlerce görseli tek tek açma; katalog ve contact sheet'leri kullan.
- Tema ve StyleBox'ları elle yazma.
- `ui/kit` ve `ui/screens` altındaki üretilen dosyaları elle düzeltme; spec'i düzeltip yeniden kur.
- Ekran yapmadan önce oyun mantığını kullanıcıyla konuşmadıysan önce onu konuş.

## Referans kanundur (gerçek oyun ekranı)
Oyun ekranı referansla aynı çözünürlükteyse: her düğümü referans rect'ine koy, `assets/ui/full/*` tam boy kırpımları
kullan (9-slice değil), statik süsleri dokuya göm, sadece değişen metin/ikonları canlı bırak. Sığmayan içerik için UX
değişikliğini kullanıcıya önce sor. Ayrıntı: LESSONS.md "Merchant v3".

## Gerçek oyun ekranı: önce refscreen
Ekran referansla aynı çözünürlükteyse elle ölçme/kesme YAPMA. `specs/refscreen/hamlet.json` örneğinden bir spec yaz
(sadece değişen şeyler: slots/bars/sprites/erase/taps), `python -m uipipe.refscreen` çalıştır, `report.json`
içindeki `grade.look_at` listesine bak; sadece oradaki slotlar için render'a göz at. Oyun scripti üretilen sahnenin
`set_slot/set_bar/tap` yardımcılarını kullanır. Okunamayan küçük yazı için `near` ya da `rects` ver.

## Cümle / diyalog yazıları: `sentences`
Diyalog, alıntı, açıklama gibi uzun yazıları slot yapma (glyph font her harfi bulamaz). Spec'e
`"sentences": [{"id": "quote", "area": [x0,y0,x1,y1], "align": "left"}]` ekle; motor fontu, ağırlığı, boyutu ve
satır aralığını referanstan seçer (`report.json -> sentences.<id>.ttf/score`). Skor < 0.6 ise havuzda uygun font
yok demektir: `"ttf": "/yol/font.ttf"` ile zorla ya da havuza (`fontmatch.DIRS`) font ekle. Bu Label'a kodla
yeni metin verirken outline_size = 0 ve şeffaf gölgeyi koru.

## Yeni ekran: taslakla başla (token tasarrufu)
1. `python -m uipipe.draft ref.png --name tavern --out specs/refscreen` -> `tavern.json` + `tavern_draft.png`.
2. Sadece `tavern_draft.png`'ye bak (yeşil slot, mavi cümle, gri statik). Yanlışları sil; bar/sprite/tap ekle.
3. `python -m uipipe.refscreen tavern.json ...`; spec hatalıysa motor hangi satırın neden yanlış olduğunu söyler.
4. `report.json -> grade.look_at` boşsa render'a bakma. Doluysa yalnız o slotlara bak.
Birden çok ekran: `python tools/batch.py REF_DIR OUT_DIR`. Motor koduna dokunduysan: `python tools/golden.py`
(WORSE satırı varsa değişikliği geri al ya da düzelt; bilinçli iyileşmede `--update`).

## Buton durumları
Basılı/kilitli/seçili hali referansta yoksa Gemini'ye çizdirme: tap'e `"states": true` ekle, oyunda
`set_tap_state("train", 0, "locked")` çağır. Ekranlar arası aynı ikon için spec'e `"kit"` ve ikona `"kit": "<anahtar>"`.
