# uipipe – öğrenilen dersler

Her ders gerçek bir başarısızlıktan çıktı. Kod tarafında karşılığı olanlar düzeltildi; olmayanlar ajanın uyacağı kural.
Yeni bir ekranda motor yanılırsa buraya bir satır ekle, sonra kodu düzelt.

## 2026-12-09 – Merge Fate Merchant ekranı (motorun hiç görmediği ilk gerçek ekran)

Başlangıç: SSIM 0.57, 19 satırdan 15'i okundu. Sonuç: SSIM 0.83, 17/19.
Önceki 4 ekranda skorlar yüksekti; çünkü motor o ekranlar üzerinde ayarlanmıştı ve UI'sız arka planları elle verilmişti.

| Ne oldu | Neden | Motorda ne değişti |
|---|---|---|
| Arka plan gri kaldı | `bg_clean` yoktu, motor sadece verileni kullanıyordu | `synth_background`: arka plan verilmezse UI kutuları referanstan LaMa ile silinir (`auto_bg`, varsayılan açık) |
| 3 karttan 1'i, 12 merge slotundan 1'i kuruldu | (1) panelin içindeki tekrarlar hiç aranmıyordu; (2) renk ile şablon eşleme, içerik farklıysa (balta / iksir) tutmuyordu | İç içe `repeat: find` artık ebeveyn panelin içinde aranıyor. `find_repeats` çerçeve halkasını kenar haritasında eşliyor ve eşiği skor düşüşüne göre seçiyor: kartlar 3/3, slotlar 12/12 |
| "RATIONS 18G" → "TIONS18G" | OCR boşluğu düşürdü; genişlik farkı harf aralığına yazıldı (spacing 10); ikon metnin üstüne bindi | `restore_spaces`: harf+rakam sınırına boşluk. Harf aralığı tavanı `0.08 × font boyutu`. Buton yazı alanı soldaki ikonun sağından başlıyor |
| "LOCK" → "QLOCK" / "OLOCK" | Kilit ikonu harf olarak okundu | `strip_icon_letter`: ilk harf atılınca gerçek kelime çıkıyorsa atılır, kutu ikonun sağına kayar |
| "TORCH 15G" → "TORCH 1 15G" | Tam ekran OCR boşluğa harf uydurdu | Butonlar tek başına ve büyütülerek yeniden okunuyor (`ocr_region`) |
| Referans harflerinden çıkarılan font bozuk yazabilir | Harf başına kontroller geçiyordu; bütün kelime hiç okunmuyordu | `glyphfont.self_test`: font, kesildiği metni yazıp OCR'dan geri okuyor. %85 altıysa TTF kullanılıyor (rapor: `glyph_fonts`) |
| Kartlardaki eşyalar koyu dikdörtgen içinde | İkon düz bir dikdörtgen olarak kesiliyordu | `icon_matte`: kenar halkasının rengine uzaklıkla yumuşak saydamlık (`"matte": false` ile kapanır). Kısmen çözüldü: parıltılı ikonlarda halka "meşgul" sayılıp atlanıyor |
| Canlı oyunda "RATIONS 18G" ile "MERGE GEAR" üst üste ve 16 px yazılar; denetim bir şey demedi | Denetim üst üste binen metni ve küçük yazıyı aramıyordu | `audit.gd`: `text_overlap` (çizilen metin kutuları kesişiyor mu) ve `tiny_text` (< 16 px; autofit'in küçülttükleri de dahil) |
| Asset'lerde Gemini ✦ filigranı vardı | Kimse bakmamıştı | `assets scan` uyarıyor (`watermark`); `assets clean` LaMa ile siliyor, aslını `*.orig.png` olarak saklıyor. Merge Fate'te 4 bayraktan 3'ü doğru, 1'i yanlış alarm; yarı saydam olanları kaçırabilir |

### Kural olarak kalanlar (koda dökülmedi)

1. **Ajan, motorun yapmadığı işi motorun yaptığı gibi sunmaz.** Elle düzeltilmiş ekran "elle yapıldı" diye söylenir. Motorun çıktısı ayrıca, düzeltmesiz gösterilir.
2. **Başarı, ayar yapılmamış bir ekranda ölçülür.** Motor değişince önce `runall` (eski 4 ekran: gerileme var mı), sonra en az bir yeni ekran.
3. **Oyundaki dinamik ekranlar** (kartları kodla oluşan Merchant gibi) için referans modu sadece görsel parçaları ve temayı verir. Sahne, mevcut script'in node yollarına ve sinyallerine bağlanmadan oyuna girmez. Bu bağlama (restyle) henüz otomatik değil.
4. **Oyunun kendi kuralları önce gelir.** Merge Fate'te arayüz metni %100 İngilizce olmalı; test ekranları da oyunun dilinde ve oyunun asset'leriyle yapılır.
5. **9-slice dokular küçük butonda bozulur.** StyleBoxTexture kenar paylarını ölçeklemez; 137 px yüksek bir dokuyu 44 px butona olduğu gibi vermek yerine ölçeklenmiş kopyası üretilir. Bu iş Merchant'ta elle yapıldı; `compose` için yapılacaklar listesinde.

### Hâlâ açık (Merchant'ta görüldü)

- Tam denetim (`audit.gd`) gerçek oyun sahnesinde takıldı. Buton hâllerini denerken basılan LEAVE sahne değiştiriyor; denetim bunu beklemiyor. Üst üste binme kontrolü ayrıca çalıştırıldı: orijinal Merchant'ta RationsBtn/TorchBtn ↔ MergeHeader çakışmasını ve 14 px slot yazısını buldu. Yapılacak: denetim butonlara basmasın; sinyalleri geçici olarak ayırsın.
- Tekrarlanan kartın içindeki alt parçalar (fiyat etiketi, LOCK butonu) 2. ve 3. kartta yanlış yerde ya da eksik dokuyla çıkıyor.
- Parıltılı ikonlarda saydamlık çıkmıyor.
- Ayar dosyasında `display` fontu sabitlenmiş (PirataOne); Merchant butonlarındaki kalın serife uymuyor. Font sabitleme bütün oyun yerine ekran ailesine göre olmalı.

## 2026-12-09 (gece) – Merchant 2. tur ve oyuna bağlama (restyle)

| Ne oldu | Neden | Motorda ne değişti |
|---|---|---|
| 2. ve 3. karttaki fiyat etiketi yanlış yerde, eksik dokuyla çıkıyordu | Süslü plaka kutusunu sadece örnek kart için genişletiyordu | Aynı plakanın diğer kopyaları aynı kutuyu ve süsleri kaydırılmış olarak alıyor |
| Kilit ikonu yazıyla birlikte siliniyordu | OCR'ın harf sandığı ikon, metin maskesine giriyordu | `icon_left` bulunursa butona otomatik bir ikon çocuğu ekleniyor; ikon resim olarak korunuyor |
| İksir/kristal koyu kutu içinde kalıyordu | Parıltı ikon kutusunun kenarına değince kenar "meşgul" sayılıyordu | `icon_matte_ctx`: arka plan rengi ikon kutusunun DIŞINDAKİ halkadan alınıyor. İksir düzeldi, kristal kısmen |
| Fiyat etiketindeki koyu yazı Godot'ta siyah kutu oluyordu | Harf kesimi altın plakayı da alıyordu; Godot onu koyu yazı rengiyle çarpıyordu | Koyu yazı (parlaklık < 0.3) her zaman TTF. `self_test` tamamen dolu hücreleri de reddediyor |
| Tam denetim gerçek sahnede takılıyordu | LEAVE'e basılınca sahne değişiyordu | Denetim buton sinyallerini ayırıp test ediyor, sonra geri bağlıyor. Orijinal Merchant'ta tamamlandı; çakışmaları buldu |
| Motorun sahnesi oyuna giremiyordu (kartlar kodla oluşuyor) | Yeni sahne, oyunun node yollarını ve sinyallerini bilmiyor | **`uipipe.restyle`** eklendi. `suggest`: iki sahneyi render edip oyun node'larını motorun stilleriyle eşliyor (Merchant'ta 12 node otomatik). `apply`: temayı ve dokuları `res://ui/<ad>/` altına koyuyor, node'lara variation veriyor, eski override'ları siliyor, yedek alıyor. Oyun mantığına dokunmuyor |
| Varyasyon verilen yazılar lekeli görünüyordu | Varyasyon kontur belirtmeyince oyunun kendi temasındaki siyah kontur geliyordu | restyle her `Role_`/`Btn_` varyasyonuna konturu (0) ve gölgeyi açıkça yazıyor |
| Referans kutularına taşımak oyun içeriğine sığmadı | Oyunun içeriği referanstan farklı: 24 merge slotu (referansta 12); kartlarda isim ve stat var | `restyle apply --layout`: yerleştiriyor, en küçük boyutlara göre aşağı itiyor, boşluklardan alıyor. Yine sığmazsa **oyunun düzenini koruyor** ve çakışmayı raporluyor (Merchant: 36 px fazla) |

### Kural olarak kalanlar

6. **Kodla oluşan node'lar** (Merchant kartları gibi) .tscn'den stillenemez. restyle bunları `code_built` olarak listeler; ajan script'te `node.theme_type_variation = &"Style_card"` yazar, StyleBox kodunu siler.
7. **Düzen çakışması bir karar sorusudur.** İçerik referansa sığmıyorsa üç yol var: oyunun içeriğini küçültmek (merge 4 satır → 2), referansı değiştirmek ya da düzeni elle kurmak. Motor bu kararı vermez, raporlar.
8. Motor değişince eski ekranlar küçük de olsa oynayabilir (bu tur: blessing 0.791→0.788, campfire 0.874→0.868). Kabul edilebilir ama her seferinde yazılır.

## 2026-12-09 (gece, 3. tur) – Merchant v2: referansa yaklaştırma

| Ne oldu | Neden | Motorda ne değişti |
|---|---|---|
| Oyundaki eşyalar koyu kare çerçeveliydi, referanstakiler çıplak | Oyunun 64 eşya görselinin her biri kendi çerçevesiyle çizilmişti | **`uipipe.unframe`**: rembg IS-Net (CPU, ağırlıklar GitHub'dan) ile eşyayı ayırıyor, kenar bandını siliyor, eşyayı kareyi dolduracak şekilde büyütüyor (`refit`). Denenip bırakılanlar: medyan çerçeve modeli (Gemini her ikonun çerçevesini farklı çizmiş) ve GrabCut (koyu eşyaları yiyordu) |
| Işıklı arka planlı ikonlar (meşale, zar) ayrılmadı | Parlak arka planı model "nesne" sayıyor | Kural: kendi çerçevesiyle tasarlanmış ikonlar (referansta RATIONS/TORCH da çerçeveli) çerçeveli kalır, sadece referansta çıplak olanlar çıplak yapılır |
| "TORCH" yazısında T-O-R referans fontundan, C-H yedek fonttan çıktı | Referans harflerinden yapılan font sadece referansta geçen harfleri içeriyor | Kural: referans harf fontu yalnızca değişmeyen ve bütün harfleri kapsanan metinlerde kullanılır (MERCHANT, SHOP, MERGE, LEAVE). Değişen metinler (fiyatlar, REROLL 8G/4G) her zaman TTF |
| Projeye toplu yazma onaysız reddedildi | 64 eşya görseli bütün oyunu etkiliyor (merge, savaş) | Kural: birden fazla ekranı etkileyen asset değişikliği kullanıcı onayıyla yazılır, asılları yedeklenir |
- Yazı ince ayarı (Merchant v3.1): Godot'da Grenze, PIL ölçümünden ~%15 geniş çıkar -> genişliği her zaman Godot
  render'ında referansla karşılaştır. Buton yazılarında kontur 4 px (8 çok kalın). "İSİM FİYAT" butonlarında referans
  düzeni: isim solda, fiyat sağa yaslı ve altın renkte -> iki ayrı label. Konuşma balonu metni sola yaslı, gölgesiz.
- Kullanıcı TTF buton yazılarını beğenmedi, referanstan kesilen MERGE'yi beğendi -> sabit buton yazıları için de glyph
  (referans harfleri) kullan. Aynı boyuttaki satırları tek fontta topla (RATIONS+TORCH, REROLL+LEAVE). Referans fontu
  TTF'ten dar olunca TTF yerleşimi harfleri yanlış yerden kesiyor: glyphfont.build artık bileşen sayısı = harf sayısı
  ise 1:1 eşlemeye düşüyor. Eksik karakter (REROLL 4G'deki 4) TTF fallback; nadir durum, raporda söyle.
- Glyph kutusuna Gemini yıldızı girerse (LEAVE) ink kutusu bozulur: metin kutusunu yıldızdan uzak tut.
- LOCK de glyph oldu. "LOCKED" yerine aynı LOCK kelimesi altın renkte (referansta E/D harfi yok -> karışık font
  yerine durum rengiyle anlatılır). glyphfont: tek bir geniş komşu boşluğu harfin xadvance'ı olmasın (O->C), klemp.
- Kart fiyatları (dinamik, 0-9 rakam lazım) Grenze'de kaldı: referansta sadece 1,2,3,4,5,8 var.
- Dinamik sayılar (fiyat) için "glyph bankası": aynı ekranın/aynı Gemini stilinin başka yazılarından rakam ödünç al
  (Merchant: 2,3,4,8,G fiyat sekmesinden; 1,5 RATIONS/TORCH butonundan), hepsini gri tona normalize et (renk
  font_color'dan gelir), aynı büyük harf yüksekliğine ölçekle. Referansta hiç olmayan rakamlar (0,6,7,9) şekilce en
  yakın TTF'den (Eczar-w700, yatay %86) aynı kontur ile üretilir. Koyu zemin üstü koyu yazı (kurdele) için aynı
  şekillerin sadece dolgu kısmı alfa olur -> plaka kutusu sorunu yok. Araç: tools/glyphbank_util.py.
- Label'larda proje temasının gölgesi yazıyı kalın/bulanık gösterir: font_shadow_color şeffaf yap.

## Ashen Hamlet (2026-12-09) — "tam ekran temiz referans" yöntemi
- Ekranın neredeyse tamamı statikse en sadık yol: referansın kendisi (720x1280'e) arka plan; sadece değişen
  parçalar (sayılar, seviye, bar dolgusu, maliyet, durum değiştiren madalyonlar) harmonik dolgu ile silinip Godot'ta
  çizilir. Sabit yazılar (başlıklar, bina/yetenek adları, EMBARK) dokuya gömülü kalır -> font farkı sıfır.
- Bar izi: dolgu yerine referansın boş kısmının sütun profilini tekrarla (döşemek dikiş bırakır).
- Durumlu sprite (madalyon): parşömenden Lab uzaklığı + koyu halka ile maske; parlaklığı "normal" olanına eşitle;
  kilit/parıltı ayrı sprite; kilidin kapattığı kenarı aynı çerçeveli komşu madalyondan kopyala.
- Silinen dairelerin dolgusu halka ortalamasıyla koyu leke bırakır: parşömen medyanına %65 karıştır.
- Ref'te karşılığı olmayan oyun bilgisi (bina etkisi, kahraman sınıfı) -> dokun-bilgi şeridi (referansın başlık
  plakasından 9-slice), ikinci dokunuş işlem. Kullanıcı onayıyla.
- glyphbank: kaynakları büyükten küçüğe sırala (başlık/EMBARK harfleri küçük satırlardan temiz); her büyük harf/rakam
  aynı yüksekliğe zorlanır. Küçük metinden (<15 px) kesilen glyph'ler bozuk çıkar, kaynak yapma.
- Araçlar: uipipe/glyphbank.py, tools/hamlet/build_bg.py, tools/hamlet/medals.py (henüz genel modül değil).
- (v0.13) Elle ekran yapmak token ve hata yiyordu. refscreen modülü: spec -> temiz arka plan, sprite, slot fontları,
  sahne iskeleti, öz-puanlama. Öğrenilenler: BMFont'a Godot kontur çizmez (konturu glyph'e göm); glyph kesimi
  konturu panel rengi sanıp atar (ink kutusunu kümeleme ile kontur dahil ölç); küçük yazıda glyph maskesi konturu
  seçer, renk için k-means kümeleri kullan; Label'ı üstten hizala, caps tepesi fnt'de 2 px aşağıda.
  Puan notları (Hamlet): sayılar 0.67-0.81, LV 0.59-0.64 (glyph'ler referanstan biraz ince). Tam ekran 0.918.
- (v0.13.1) refscreen öğrendikleri: `overlays` (bir sprite'a gömülü ek parça = aynı çerçeveli donör sprite'tan farkı;
  metal için düşük doygunluk kapısı; delik doldururken maskeyi 1 px pad'le yoksa floodFill her şeyi doldurur),
  `icons` (düz zemindeki küçük ikonu parlaklık+doygunluk farkıyla alfa), `dim` (yanan zincir gibi durum gösteren
  sanatın sönük hali), maliyet satırı gibi alt panellerde PANELİ değil sadece İÇERİĞİ sil (elle Hamlet'te tüm satırı
  silmek ahşap paneli yok etmişti). Otomatik "bold" denemesi LV'yi kötüleştirdi -> sadece puan artarsa tutuluyor.
- Elle Hamlet'te üst sayılar + LV motor fontlarına geçti (puan 0.68->0.83, 0.74->0.84).

## Barracks (2026-12-09) — motorla yapılan ilk yeni ekran
- Spec ~20 satır; motor 38 sn. Elle müdahale: oyun scripti (Barracks.gd), balon metni Label'ı, fang ikonu konumu.
- Yeni motor parçaları: `select_frames` (seçili kart = örnek kartın altın halkası+parıltısı overlay, seçilmemiş
  görünüm = donör kartın gri halkası örneğe nakledilir; kartlar arka plandan silinir, z-sırası: kartlar bar/yazının
  altında), `find_bar` (bar yerini sıcak dolgu + koyu iz ile kendisi bulur; spec'te sadece kaba kutu), tap `art`
  (basınca kararan buton görseli + wire_press_feedback), `sparkle` un-blend (yarı saydam beyaz yıldız: piksel =
  (1-a)*orijinal + a*beyaz; altındaki çerçeve korunur — harmonik dolgu çerçeveyi bulardı), glyphbank'te alt uzantı
  (y,g,p — önce "MasterY" gibi büyük harf görünüyordu), karışık harfte font boyu = ink/1.24.
- Gemini yıldız dedektörü kırmızı buton üstündeki yarı saydam yıldızı kaçırdı -> spec'te `{"sparkle":[cx,cy,r]}`.
- OCR "1/2"yi "LI.2", tek "8"i hiç okumadı -> `rects`/`sample`.
- Balon yazısı "çok kalın" şikâyeti: asıl sebep projenin temasındaki yazı konturuydu (outline_size verilmemişti).
  KURAL: koddan/sahneden eklenen her Label'da outline_size=0 ve shadow şeffaf AÇIKÇA yazılır. Sonra ağırlık
  referansla piksel kapsamı karşılaştırılarak seçildi (Fira SemiBold 29). Cümle slotları için motorda otomatik TTF
  eşleme henüz yok — sıradaki iş.

## Map (2026-12-09) — agy'nin yapamadığı ekran, motorla
- Oyun mantığı (DungeonGenerator, yerleşim, pan/zoom) aynen kaldı; görsel katman referanstan: çerçeve/başlık/stat
  barı/butonlar = temizlenmiş referans; parşömen içi = projedeki temiz plaka (`patch` op, yumuşak kenar);
  düğümler = referansın madalyonları (12 madalyon `find_circles` ile bulundu, `clean_text` ile isimleri silinip
  kesildi); yollar = referansın halat dokusu (`strips`, desen periyodu otokorelasyonla, Line2D tile);
  etiketler = başlığın harfleri (`learn_from: title`, `only_learned`, eksikler GrenzeGotisch'ten).
- Glyph eşleme: uzun satırda TTF düzeni kayıyordu -> kelime kelime eşleme (en geniş boşluklar = kelime araları).
  Ayrıca başarısız satır başka TTF'lerle ve 2 px dar kutuyla yeniden denenir.
- glyphbank kapısı: kesilmiş harf TTF'teki oranından çok genişse (ikonu yutmuş "5", iki rakam "58") ya da kendi
  satırının büyük harf boyundan çok uzunsa kullanılmaz.
- Başlık dinamik ("(10 ROOMS)" atıldı, uzun adlar plakaya sığana kadar küçülür).
- Map başlık/stat yazımı "ref ile aynı değil" -> motor öğrendi:
  * aralık uydurma: slotun referans metninin font ile tahmini genişliği vs referanstaki mürekkep genişliği ->
    harf aralığı (track); kelime boşluğu referansın gerçek boşluk sütunlarından (space). "74 / 90" fazla havadardı.
  * yazı rengi = en çok pikselli açık küme (en parlak vurgu değil); bir satır iki tonda olabilir, kutu tüm açık
    kümeleri kapsar ("58 / 100"da sadece "100" bulunuyordu).
  * öz-düzeltme turu: puanlamada her slotun en iyi eşleşme kayması ve dolgu renk oranı ölçülür, Label kaydırılır,
    renk çarpılır, sahne yeniden yazılıp bir kez daha puanlanır (`grade.before_fix`).
  * oyunun kendi küçültme kuralı referans metni küçültmemeli (başlık sınırı = referans başlığın genişliği).
- tools/refscreen_to_game.py: motor sahnesini oyun sahnesine çevirir (script yolu, puanlama düğümlerini at, ek
  düğüm ekle). Elle tscn düzenlemek yerine bu.

## v0.16 — cümle alanları (diyalog / alıntı) için otomatik font seçimi
- Sorun: Barracks konuşma balonu elle Fira SemiBold seçilmişti; motor tema outline'ı yüzünden kalın basıyordu.
  Cümleler referans harflerinden glyph font yapılamaz (her harf yok), doğru TTF'yi bulmak gerekiyor.
- `uipipe/fontmatch.py`: aday havuzu (~520 TTF; değişken fontlar 400-800 ağırlıklarıyla) her satır için render
  edilir, kelime kelime referans mürekkebine gerilir. Puan = bulanık örtüşme (NCC) x yön histogramı (HOG,
  kelime başına ~2 hücre/yükseklik) ^2 x genişlik oranı cezası x çizgi kalınlığı cezası. Kazanan değişken fontsa
  ağırlığı ±75 aralığında 25'lik adımlarla incelenir.
- Ders: sadece bulanık örtüşme GrenzeGotisch'i (gotik) humanist sans'ın önüne koyuyordu; HOG eklenince ayrıldı.
  64x32 tek HOG çok kabaydı (Merchant'ta Saira 'y'si Roboto Condensed'i geçiyordu); hücre sayısı kelime
  en/boy oranına göre artınca doğru çıktı. Havuzda dar humanist sans yoksa doğru cevap da yoktur: havuz önemli.
- Sonuç: Barracks balonu -> Rosario 700 (0.81 / 0.84 SSIM), Merchant -> Roboto Condensed 600.
- refscreen `sentences` op: alanı OCR'lar, satırları siler, fontu seçer, değişken fontu statik örneğe çevirip
  font_dir'e kopyalar, tek çok satırlı Label yazar (boyut, satır aralığı = referans satır adımı - doğal yükseklik,
  ilk büyük harf üstünden top, outline 0, gölge şeffaf), puanlar ve kaydırmayı öz-düzeltir.
- "+/30": kesilen "/" kaynağındaki sıkı aralığı taşıyordu (genişlik 18, ilerleme 8). glyphbank artık ilerlemeyi
  genişliğin %72sinin altına indirmez. Barracks wskill 0.37->0.51, wrank 0.48->0.63, wcost 0.48->0.58.

## v0.17 — hız + altın test seti
- tools/golden.py: Barracks/Hamlet/Map yeniden kurulur, her slot donmuş puanla karşılaştırılır (tolerans 0.01).
  Motora dokunan her değişiklikten sonra çalıştır; `--update` yalnız bilinçli iyileşmeden sonra.
  İlk gün kazancı: "+/30" düzeltmesi (genel %72 taban) Map başlığını 0.65 -> 0.32 düşürüyordu; test yakaladı.
- Glyph ilerleme tabanı artık slot başına seçiliyor: none / squeeze / post üç varyant kurulur, her biri Python'da
  dizilir (glyphbank.render_text, Godot'suz) ve referans mürekkebine en benzeyen kalır. Kural tahmini yerine ölçüm.
- Hız: Barracks 97 s -> 21-24 s.
  * öz-düzeltme render'ı Godot import'unu atlıyor ve dosyaları yeniden kopyalamıyor (kopyalarsan import bozulur,
    yazılar render'da kaybolur - puanlar 0.1-0.2'ye düşer).
  * fontmatch: süreç havuzu + aynı girdi için bellek (auto-bold turu ikinci kez aramıyor). 14.6 s -> 5.4 s.

## v0.18 — kalite ölçütü, taslak spec, doğrulayıcı, toplu çalıştırma
- grade.quality: her slot için harf kenarı F1 (1 px tolerans) + şüpheliyse (F1 < 0.9) OCR geri okuma
  (render'ı referansla aynı OCR ile okur, %85 benzerlik). look_at artık buna bakar (q < 0.7), SSIM'e değil:
  "Mastery Lv." SSIM 0.52 ama kenar 0.95 -> doğru olarak "bakmaya gerek yok".
- 5x5 genleşmeyle kenar F1 hep ~1 çıkıyordu (ayırt etmiyor); 3x3 doğru.
- auto-bold kararı: SSIM karar verir (kenar kalınlığı göremez), kenar F1 veto eder. Kalın deneme yan klasörde
  kurulur; kaybederse ilk sonuç yerinde kalır (eskiden yeniden kuruluyordu = +30 s).
- uipipe/draft.py: referanstan taslak spec + numaralı kontrol görseli. Rakam içeren satır = slot (aynı kalıp birkaç
  yerde = tek slot), 2+ kelimelik noktalı/küçük harfli satırlar = sentences bloğu, BÜYÜK harf etiketler = statik.
  Barracks taslağı hiç düzeltmeden kuruldu: ekran 0.880 (elle yazılan spec 0.867), look_at boş.
  Eksikleri: tek haneli küçük sayılar ("8"), barlar, madalyonlar, tap'ler, dinamik başlık -> elle.
- sentences: OCR bir satırı parçalara bölerse aynı satırdakiler birleştirilir; alan kenarı yazıya çok yakınsa
  OCR harf keser -> taslak 14 px pay bırakır.
- refscreen.validate(): bilinmeyen anahtar, bozuk regex, ters dikdörtgen, ekran dışı, tekrar eden id -> düz
  cümleyle hata; build başında çalışır. "_" ile başlayan anahtarlar not, yok sayılır.
- tools/batch.py REF_DIR OUT_DIR: klasördeki her referans için spec yoksa taslak yazar, kurar, tek tablo + en
  kötü 3 slot.

## v0.19 — ortak kit (roadmap 7-8)
- tools/kit_export.py OUT...: bitmiş ekranların glyph fontları + ikonları -> kits/merge_fate/refkit (kit.json:
  cap, size, renk, karakterler, aralık). Şu an 17 font, 2 ikon (Barracks/Hamlet/Map).
- spec "kit": kit yolu.
  * font: slot `"kit_font": "map_title"` ile zorlanır; ya da ekran kendi metninin harflerini sentezlemek zorunda
    kaldıysa kit fontları denenir ve Python dizilimi belirgin iyiyse (+0.02) alınır. Ders: dizilim benzerliği
    küçük yazıda stili ayırt edemiyor - ilk denemede Barracks relic/wrank'e Map sanity fontu takıldı ve puan
    0.73 -> 0.51 düştü. Kendi referansından kesilmiş tam fontu kit asla otomatik ezmez.
  * ikon: `{"id": "fang", "rect": [...], "kit": "barracks_fang"}` -> referanstaki çizim silinir, kit çizimi arka
    plana basılır ve oyun ikonu olarak yazılır (kanonik varlık: Gemini aynı ikonu her ekranda farklı çiziyor).
- draft: kit ikonlarını şablon eşlemeyle arar (maskeli CCOEFF, %85-115 ölçek, eşik 0.8). Gerçek: Gemini aynı
  dişi Hamlet'te farklı çizdiği için skor 0.67 - yalnız birebir aynı çizimi yakalar; farklı çizim için ikonu
  spec'te `kit` ile elle bağla. Maskeli CCORR yanlış pozitif veriyordu (0.9 boş yerde), kullanma.

## v0.20 — tap durumları (roadmap 9)
- tap'e `"states": true` -> referansta olmayan durumlar kuralla: locked (doygunluk %15, %50 karanlık, hafif
  soğuk), selected (ince sıcak altın çerçeve + yumuşak dış ışık, ayrı katman, 10 px taşar), pressed canlı
  (%22 karartma + %3 küçülme, pivot ortada). Script: `set_tap_state(id, i, "normal"|"locked"|"selected")`;
  locked butonu da devre dışı bırakır. Barracks TRAIN/LEAVE ile Godot'da denendi.
- Eksik: seçili çerçeve dikdörtgen; pahlı köşeli butonda köşeyi takip etmiyor. Kilit ikonu (padlock) kitte
  olunca üstüne basılabilir.

## v0.21 — OCR
- PP-OCRv6 (onnxocr 4.0.0 wheel'inde modeller hazır: pip'ten gelir; modelscope/HF kabukta engelli).
  Bilinen 30 satırda (Barracks + Map): v3 26/30, v5 23/30, v6-tiny 28/30 (1.0 s), v6-small 29/30 (2.5 s).
- detect.fix_numeric: sayı içeren ve iki harf yan yana olmayan kelimede L/I/l->1, O->0, S->5, B->8, Z->2, "/."->"/".
  "L/.2" -> "1/2". "LV. 2" dokunulmaz. CJK sonuçlar atılır (oyun İngilizce; haritadaki süs "十" okunuyordu).
- hybrid = v3 kutuları + v3 emin değilse (<0.8) v6 okuması + yalnız v6'nın gördüğü satırlar: 30/30.
- AMA build varsayılanı v3 kaldı: glyph kesme / aralık oturtma v3 kutularına ayarlı. v6 (kutular ~%10 geniş) ya da
  hybrid ile Map başlığı 0.60 -> 0.32-0.43 düştü (başlık fontunun cap yüksekliği 35 -> 33 oldu; kök nedeni
  tam bulamadım). Hybrid şuralarda: draft, kalite geri okuma, ve v3'ün hiç bulamadığı slotlarda yedek.
- Denenip bırakılanlar (golden yakaladı):
  * analiz-sentez ile OCR düzeltme (benzer harf adayları TTF ile çizilip karşılaştırma): oyun fontu TTF'lere
    benzemediği için yanlış seçiyor ("15" -> "IS", "2" -> "Z"). Gerçek stil olmadan işe yaramıyor.
  * yarım piksel kaydırma: Godot'da gui/common/snap_controls_to_pixels açıkken kesirler yuvarlanıyor; spec
    "subpixel": true + oyunda bu ayar kapalıysa devreye girer (oyun ayarı değişeceği için varsayılan kapalı).
  * harf aralığını Python dizilim benzerliğiyle ±2 px aramak: Barracks/Hamlet/Map'te 10+ slot düştü.
    _layout_sim küçük yazıda güvenilir hedef değil; aralık için Godot render'ı gerek.

## v0.22 — hız + uzun telefonlar (roadmap 10)
- Hız: OCR sonucu görüntü içeriğine göre önbellekte (auto-bold turu ve puanlama aynı pikselleri yeniden
  okuyordu), glyphbank sentez harfleri önbellekte (2538 çağrı -> tekrar yok). Barracks 94 -> 58-60 s,
  Map 124 -> 96-106 s. Kalan büyük kalem: Godot import+render (~20 s) ve auto-bold yan kurulumu.
- Uzun ekranlar (9:19.5, 9:20, 9:21; canvas_items + aspect "expand"): sahne 720x1280 ortada kalır, üst/alt
  boşluğa bg_<ad>_top/bottom.png (220 px) gelir: kenarın son 12 satırının ortalaması yana yayılır ve dolgu
  rengine kararır. Ayna kullanma: başlık ve EMBARK ters görünüyordu. Hamlet 720x1560 ve 720x1600 render'da temiz.
- Not: test projesine (/tmp/rsproj) aspect="expand" eklendi; puanlama yine 720x1280'de.

## v0.23 — taslak bar/buton bulur, compare.png, taslak test setinde
- draft: sıcak renkli ince yatay dolgular -> bars (Barracks kbar, Hamlet 3/4, Map 1); çerçeve içindeki kısa
  BÜYÜK harf etiket -> tap (en küçük saran kontur; TRAIN HERO, LEAVE, EMBARK, CENTER doğru). Kart başlıkları da
  tap olarak gelir (kartın tamamı değil): ajan düzeltir.
- Her build `compare.png` yazar: referans | render, look_at slotları kırmızı kutulu, yarı boy. Ajan ve telefon
  için tek bakılacak resim. İlk kullanımda gerçek hata yakaladı: taslaktaki "1/2" render'da boştu (v3 "LI.2"
  okuyor, regex tutmuyordu).
- find_slot: near alanında v3 okuyamazsa hybrid (v6) dener; v6 kutusu yerine alanın mürekkebi kullanılır
  (v6 kutusuyla Barracks fang 0.77 -> 0.72 düşmüştü). Hiç okunamazsa taslağın _ref_text'i örnek metin olur.
- golden'a barracks_draft eklendi (taslak çıktısı, elle dokunulmamış): taslak yolunu da korur. 0.880.

## v0.24 — hız + taslak barlar
- Puanlama Godot'ya yalnız baytı değişen dosyaları kopyalar (aynı dosya = yeniden import yok).
- Kalite geri okuma PP-OCRv6 tiny ile (small yerine): Map 96 -> 60 s, Barracks 52 -> 42 s. Tiny küçük harita
  etiketlerinde biraz daha sık "okunamadı" der (nlabel q min 0.42 -> 0.38); golden buna göre güncellendi.
- draft barlar: kısa dolgu (düşük ilerleme) da bar sayılır (en >= 30, en/boy >= 3); kutu, dolgunun sağındaki koyu
  boş izi takip ederek genişler (parlaklık < 70 ve ilk izden sapma < 14). Aynı satır + aynı boy = tek bar id,
  çok örnek. Barracks: 3 ustalık barı + kennel barı elle yazılan spec ile 1-4 px içinde aynı; Hamlet 4/4.
- seçili çerçeve butonun dış hattını (köşe rengiyle ayrılan konveks kabuk) izler; hat bulunamazsa dikdörtgen.
- tools/deploy_stage.py OUT STAGE [--scene ...] [--game PATH]: oyuna aktarımı hazırlar (roadmap 11'in PC'siz
  kısmı): dosyalar res:// yollarıyla STAGE'e dizilir + manifest.json (yedeklenecekler). Oyuna yazmaz; PC
  bağlanınca ajan önce yedekler, sonra STAGE'i olduğu gibi commit eder.

## v0.25 — aşamalı talimat + tek komut (token)
- Ölçüm: bir oturumda tokenların %64'ü her adımda yeniden okunan bağlam, %31'i komut/dosya. Maliyeti adım
  sayısı ve sohbet uzunluğu belirliyor -> adımı azalt, ekran başına yeni sohbet, durumu dosyada tut.
- `python -m uipipe.run REF --name X`: taslak (yoksa) + build + compare.png + X.state.json, ~6 satır özet;
  tüm log OUT/build.log'da. `--status` tüm ekranlar tek satır.
- SKILL.md 27 satırlık yönlendirici: aşamaya göre yalnız stages/1_build|2_fix|3_deploy|4_trouble.md okunur
  (her biri 9-17 satır). Eski 173 satırlık SKILL -> reference/FULL.md (grep ile). LESSONS.md okunmaz, aranır.
- Kural: bir sorun 3 denemede çözülmezse state.json "notes"a yaz, kullanıcıya söyle, geç.
- Slot düzeltmeleri için ajan anahtarları: "track" (harf aralığı), "dx"/"dy" (elle kaydırma).
- OCR model logları özetin dışında (draft/build çıktısı yakalanıyor).

## v0.26 — taşınabilirlik (PC'ye geçiş)
- uipipe/config.py: makineye özel her şey tek yerde. Godot: UIPIPE_GODOT / PATH / bilinen klasörler (Windows,
  macOS, Linux). Puanlama projesi yoksa kendisi yazılır (720x1280, canvas_items+expand). xvfb-run yalnız ekransız
  Linux'ta. Fontlar: paketteki fonts/ (lib, extra, sys) + ~/.uipipe/fonts/gf (tools/get_fonts.py).
- python -m uipipe.doctor: paketler, sürümler, Godot, fontlar, OCR, sonra Hamlet'i kurup golden ile karşılaştırır.
- Temiz kurulum testi (yeni venv, ev klasörü boş, bulut font klasörleri kapalı) iki gerçek hata buldu:
  * wordninja requirements'ta yoktu -> OCR "ACT I:THE" (boşluksuz) -> Map başlık fontu hiç kesilemedi,
    sahnede tanımsız ExtResource -> Godot sahneyi açamadı ve render 180 s asılı kaldı.
  * onnxocr/rapidocr opencv-python-headless 5.1 çekiyordu, 5.0'ı gölgeliyordu -> Barracks fang 0.77 -> 0.72.
  Çözüm: requirements.txt tam sürüm kilitli (referans makine), doctor sürüm farkını uyarır.
- Sahne güvenliği: tanımsız kaynak kullanan satır düşürülür + uyarı (Godot asılmaz); kaynağı kesilemeyen slot
  için uyarı ("default font"). Bayat render.png ile puanlama yapılmaz (render öncesi silinir); Godot render
  edemezse çıktısı OUT/godot_error.log'a yazılır.
- Specs'te makineye özel yol yok: glyph_extra -> kits/merge_fate/glyphs (göreli), synth_ttf yalnız dosya adı
  (font klasörlerinde aranır). Tüm metin dosyaları utf-8 ile yazılır/okunur (Windows cp1252 tuzağı).
- Sonuç: temiz kurulumda 4 golden ekran referansla aynı puan (Map 0.901, Barracks 0.867, Hamlet 0.927,
  taslak 0.879). get_fonts olmadan yalnız diyalog fontu zayıflar (Barracks balonu 0.81 -> 0.68), doctor uyarır.
- Windows'ta denenmedi (burada Windows yok): Godot'nun pencere açarak render'ı ve yol çözümü PC'de ilk
  doctor çalıştırmasında doğrulanacak.

## v0.27 — ilk toplu üretim: 9 yeni ekran (taslak + tek komut)
- Gemini referansları 768x1376: run artık 720 genişliğe ölçekleyip 1280'e ortadan kırpar (normalize_ref).
- Bulunan motor hataları (hepsi düzeltildi):
  * canlı yazısı olmayan ekran (Victory/Defeat/Title) grade'de 'quality' KeyError -> boş sözlük.
  * taslakta aynı tap id iki kez (blessing "choose") -> choose2, choose3.
  * içinde küçük harf olan sayılı satır ("+35 HP, +20 Sanity", "while below 50% Health") glyph slotu
    yapılıyordu -> glyph fontu yalnız büyük harf/rakam: küçük harfler boş kutu. Artık sentences (TTF).
  * fontmatch referans maskesi sıkı satır aralığında üst/alt satırın harflerini de alıyordu (Blacksmith skor
    0.35, Oswald seçildi) -> yalnız merkezi kutunun ortasındaki bileşenler: skor 0.69, doğru aile.
  * sentences alanı payı başlığı da yakalıyordu (Campfire "EAT RATION & REST") -> taslağın _ref_text
    satırlarına benzemeyen satırlar atılır.
  * Gemini filigran silme sahnede parıltıları siliyordu (Defeat meşalesi, Battle iksirleri, Title) -> yalnız
    sağ-alt köşe (x > %70, y > %80).
  * taslak bar bulma yeni ekranlarda parıltı/levha yakalıyordu -> barlar artık "_bars_suggested" (öneri);
    ajan gerçek olanları "bars"a taşır. Sahneye yanlış canlı bar girmez.
- tools/look.py OUT...: yalnız işaretli yazıların referans|render kırpıntıları tek resimde (5 ekran = 1 küçük
  resim). Toplu kontrolün en ucuz yolu.
- Sonuç: 9 ekran ~7 dk toplu. Battle 0.953, Victory 0.950, Tarot 0.948, Blessing 0.943, Title 0.937,
  Defeat 0.937, Tavern 0.912, Campfire 0.893, Blacksmith 0.850. Açık: Campfire "42%" bar yazısı kırık,
  "RATIONS" başlığı x4 Rations bloğuna karışıyor; iki renkli satırlar (+35 HP yeşil, Sanity altın) tek renk.
  Tarot kart yazıları kart sanatının parçası (eğik): slot yapılmadı, arka planda kalıyor.

## v0.28 — nihai: profil, oyun sözlüğü, iki renkli satır, bar üstü yazı
- Oyun profili: kits/<oyun>/profile.json (boyut, kit, glyph_extra, sözlük, dil). Spec "profile": "merge_fate";
  spec'in kendi anahtarları kazanır. Tek profil varsa draft/run onu kendiliğinden kullanır (UIPIPE_PROFILE ile
  değişir). Yeni oyun = yeni klasör + profile.json; çekirdek kod aynı.
- Oyun sözlüğü (kits/merge_fate/lexicon.txt): oyunun .gd dosyalarındaki 309 İngilizce metin. OCR okuması en
  yakın gerçek metne oturur ("APOTHECARV"->"APOTHECARY", "ACT I:THE"->"ACT I: THE"). Güvenlik: benzerlik >= 0.85,
  uzunluk farkı <= 2 (Gemini ekranı "IRON RESOLVE" yazıyor, oyun verisi "IRONCLAD RESOLVE": dokunma), sayılar
  aynı değilse dokunma ("+20 Sanity" -> "+10 SANITY" olmuştu: sayılar canlı değer).
- İki renkli satır (Campfire "+35 HP" yeşil + "Sanity" altın): harf dolgusu piksellerinin sütun renkleri k=2;
  tek değişim noktası, en yakın kelime sınırına bölünür -> RichTextLabel [color] parçaları. Koyu kenar çizgisi
  dahil edilirse sol renk siyah çıkıyordu: yalnız zeminden 45 daha parlak pikseller.
- Bar üstündeki açık yazı ("84/120", "42%"): text_style en büyük parlak kümeyi = bar dolgusunu alıyordu
  (kırmızı/turuncu yazı). Glyph kesimi eski renkle kalır (değiştirince glyph'ler bozuldu), yalnız Label rengi
  en parlak kümeyle gösterilir; o da yalnız stil rengi belirgin doygunsa.
- find_bar: her renk tonunda dolgu (HP kırmızı, akıl mor); üstündeki rakamların böldüğü aynı tonlu parçalar
  birleşir. Taslak: 18 px ve altı canlı yazı, ya da 24 px altı ve 2+ kelimeli ("+20% DMG BONUS") -> TTF cümle.
- sentences: OCR parçaları üst üste binerse ("+15 5 Sanity") uzunu kalır; taslağın satırı aynıysa (>= 0.8)
  taslağın okuması kullanılır; başlık filtresi büyük/küçük harfe duyarlı ("RATIONS" != "x4 Rations").
- PC'de komut çalıştırılamadı (bağlantı yalnız dosya okuma/yazma): doctor ve Windows doğrulaması kullanıcı/agy
  tarafından yapılacak.

## v0.29 — tek yol
- Paket içinde iki yol vardı: ilk "asset kit" yolu (pipeline, install, compose, LaMa inpaint, sheet) ve bugünkü
  referanstan ekran yolu (refscreen/draft/run). Yeni oturumdaki ajan eski yolu görüp "LaMa + torch indireyim"
  dedi. Eski yolun yalnız ona ait 11 modülü uipipe/legacy/ altına taşındı (çalışır, okunabilir); SKILL.md
  "ekran yalnız uipipe.run ile" diyor; `python -m uipipe` artık doğru komutları yazar.
- Kural: oyun mantığı, animasyon, ses motorun ürettiği <ekran>_ref.tscn/.gd dosyalarında değil, oyunun kendi
  scriptinde (o dosyadan türeyen) durur; ekran yeniden üretilince hiçbir şey kaybolmaz.

## v0.30 — kırpıntı teşhis, bağlama denetimi, güvenli kutu ve autofit
- Windows + `fontmatch`: `multiprocessing.get_context("fork")` Windows'ta yok (`doctor` yalnız cümlesiz Hamlet'i
  kurduğu için yakalamamıştı; ilk cümleli ekranda `ValueError` verdi). `fork` yoksa `ThreadPoolExecutor` kullanılır
  (PIL/cv2/numpy GIL bıraktığı için 563 font ~2.8 s, `spawn` yükü yok). Python 3.14 + Godot 4.7.2 Windows'ta 4
  golden ekran referans makineyle birebir aynı puanı verdi.
- Kırpıntı (`look.png`) + ölçüm sebebi (`why`): `run` artık `look_at` doluysa `OUT/look.png` yazar, özete ve
  `state.json -> why` alanına ölçüm sebebini düşer (`edge < 0.38` = eksik/boş -> `sample`, `cov < 0.72` = ince ->
  `bold`, `read=False` ama `edge >= 0.80` = küçük yazıda OCR yanılması, sentez harf = `learn_from`). Çok örnekli
  slotta (`map.nlabel` 12 etiket) ilk iki örnek yerine en düşük `q` puanlı örnekler kırpılır; ilk ikisi sağlam
  olduğu için bozuk etiket gizleniyordu.
- Bağlama denetimi (`tools/deploy_stage.py`): `--game` / `--scene` / `--script` verildiğinde oyun `.gd` dosyasındaki
  `slot`/`set_slot`/`set_bar`/`tap`/`set_selected`/`set_sentence` çağrıları (`for id in [...]` döngüleri dahil) ve
  `$Stage/...` düğümleri (`Quote` vs `quote` büyük/küçük harf farkı dahil) spec ve `_ref.tscn` ile karşılaştırılır;
  uyuşmayanlar `manifest.json -> binding_warnings` ve konsola yazılır.
- Güvenli kutu (`_measure_safe_boxes`) + senkron autofit (`set_slot`, `set_sentence`):
  * Sabit `±24 px` pay dar plakalarda (`[🔥 120]`) ikona biniyor, geniş plakalarda (`LV.1`, konuşma balonu) erken
    kırpıyordu. Duvar taraması `hfill` sonrası temizlenmiş `bg_<ad>.png` üzerinde CIE Lab ile yapılır: silinmemiş
    ikonlar, plaka çerçeveleri ve komşu slotlar doğal duvar olur; hafif vinyet gradyanı (`map.title`) için adım ve
    toplam sapma birlikte kontrol edilir.
  * Hizalama çapası korunur: `left` yalnız sağa, `right` yalnız sola, `center` ise `half = min(sol, sağ)` ile
    simetrik açılır (`bx0 + bx1 == ink0 + ink1` tam sayı paritesi korunur -> referans metninde 0 px kayma).
  * Godot 4 tuzakları: (1) `_ready()` içinde ilk yerleşim karesinden önce `Control.size` `(0,0)` ve `Label.get_line_count()`
    `1` döner -> kutu boyutu `offset_right - offset_left` üzerinden, sarılmış yükseklik `Font.get_multiline_string_size`
    ile senkron ölçülür; `RichTextLabel` düz metni `get_parsed_text()` ile verir. (2) Referans metninin kendi
    `get_string_size * 1.02` genişliği alt sınır tutulur (son harf `xadvance` payı referans metnini küçültmesin);
    küçülen slot yazısı üst kenarda asılı kalmasın diye `offset_top` `roundf((base_fs - fs) * 0.42)` kaydırılır.
    (3) GDScript'te `var x := round(...)` `Variant` çıkarımı hatası (`Parse Error`) verir ve `GRADE_GD` `load()`
    başarısız olunca `quit()` öncesi çöküp Godot'yu 180 s asılı bırakıyordu -> `roundf` + açık tipler, `GRADE_GD`
    içinde `if not sc: quit(1); return`.
- Dinamik kart şablonu kuralları (Blessing & Tarot ekranlarından):
  * Arka planda çift kart bırakma: dinamik kartlar (`BlessingDB`/`TarotDB`) çizilecekse `bg_<ad>.png` üzerindeki
    statik kart bölgesi mutlaka temiz arka planla (`*_bg_clean.png` / `patch`) silinmeli; yoksa üst/altta ikinci
    çerçeve sırıtarak çıkar.
  * Kart şablonu RGBA alfa kesimli olmalı: dikdörtgen RGB kesim köşe arkasındaki duvar/mum piksellerini diğer
    kartların üstüne yama gibi taşır. Dış perimetreden koyu çerçeve hattına kadar flood-fill + en büyük bileşen
    ile dış pikseller şeffaf yapılır.
  * Seçili karttan seçilmemiş şablon kesme: seçili karttaki (`tarot_ref` merkez kartı) parlak altın dış hale ve
    üst kenardaki arka plan kırpıntısı (katedral penceresi) yan kartlara bulaşır. Çerçeve dış kenarı içten
    kırpılıp mat kemik/parşömen tonuna çekilmeli + 2 px koyu kontur eklenmeli; altın glow ayrı `*_sel.png`
    katmanı olmalı.
  * Kıvrımlı kurdelede dikdörtgen `hfill` yapma: dikdörtgen maske kurdelenin üst/alt siyah konturunu bulandırır.
    Yalnız kurdele içindeki koyu harf mürekkebi maskelenerek (`ink-only`) `hfill` uygulanmalı.
  * İllüstrasyon çerçevenin ARKASINDA durmalı: orta sanat penceresi `alpha = 0` oyulup (kurdele kuyrukları opak
    bırakılarak) dinamik illüstrasyon `FrameTex` düğümünün altına konmalı ki kurdele kıvrımları resmin üstüne
    binsin.
  * Yan kart taşması & vurgu: eğik kartlarda alt açıklama kutusu iç bevel'den en az 8–10 px içeride tutulmalı,
    negatif etkiler (`LOSE ...`, `-...`) `RichTextLabel` BBCode ile kırmızı vurgulanmalı; BMFont butonlarda
    kelime arası boşluklar (`REROLL (50 GOLD)`) unutulmamalı.
  * Yuvarlatılmış köşe + tam oturan glow + kıvrımlı kurdele başlığı + kart sanatında Gemini yıldızı (`uipipe/card_template.py`):
    90° dik köşe yerine `rounded_rect_mask(h, w, r=12)` ve aynı maskeden `make_rounded_sel_glow` üretilir (`FrameTex`
    üstüne konup iç bölge saydam bırakılınca altın hale yuvarlak kenara birebir oturur); kıvrımlı kurdele başlıkları
    için düz `Label` yerine her harfi parabolik yay üstünde döndüren `RibbonTitle` (`card_template.RIBBON_TITLE_GD`)
    kullanılır; kart illüstrasyon klasöründeki Gemini 4-köşeli yıldızları `clean_art_sparkles` / `unsparkle` ile
    temizlenir (büyük/yumuşak yıldızlar görsel QA ile yakalanıp `(cx, cy, R)` verilerek silinir).
