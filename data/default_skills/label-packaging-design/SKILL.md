---
name: label-packaging-design
description: Poligrafiya etiketkalari, stikerlar, kiyim birkalari (hang-tag), qadoqlash va reklama mahsulotlarini bosma standartlar hamda zamonaviy grafik dizayn qoidalari asosida tayyorlash.
---

# Poligrafiya Etiketka va Qadoqlash Dizayni

Har qanday etiketka, kiyim birkasi (hang-tag), stiker yoki qadoq dizaynini yaratishda quyidagi **kompozitsiya, tipografika va bosma standartlar**ga qat'iy amal qiling.

---

## 1. Bosma Chegaralar va Texnik Zonalar
- **Safe Margin (Xavfsiz hudud):** Kesish chizig'idan (Trim edge) kamida **2.5–3 mm (`7–8.5 pt`)** ichkarida barcha matn, logotip va piktogrammalarni joylashtiring (hang-tag va qutilarda **3–4 mm**).
- **Bleed (Kesish zaxirasi):** Fon ranglari va chetga teguvchi shakllar trim chetidan tashqariga (stikerlarda 2 mm, hang-tag/flayerda 3 mm) chiqishi yoki artboardni to'liq qoplashi kerak.
- **Tikish joyi (Sewn-in satin/woven labels):** Agar tikiladigan kiyim etiketkasi bo'lsa, yuqori (yoki buklama bo'lsa yuqori+pastki) chetda **5–8 mm** bo'sh tikish zonasi qoldiring.
- **Teshik (Hang-Tag Hole):** Odatda yuqori markazda, chetdan `6–8 mm` pastda, diametri **4–5 mm** aylana (`Dieline` qatlamida). Teshik atrofida `3 mm` radiusda matn bo'lmasin.
- **Pichoq konturi (`Dieline` / `CutContour`):** Alohida `Dieline` nomli qatlam/obyekt sifatida `fill: "none"`, CMYK Magenta `{"c": 0, "m": 100, "y": 0, "k": 0}`, `strokeWidth: 0.75` bilan chizing (hech qachon RGB `#ec008c` emas!).

---

## 2. Vizual Ierarxiya va Kompozitsiya Qoidalari
Dizayn "shablon" yoki "bo'sh quti"ga o'xshamasligi uchun 3 pog'onali ierarxiya quring:
1. **Fokus nuqtasi (Hero — 40–50% vizual vazn):** Brend nomi + asosiy dekorativ motiv/emblema/ornament. Eng yuqori kontrast, aniq tracking (harf oralig'i), kuchli sarlavha shrifti.
2. **Ikkinchi darajali blok (25–30%):** Mahsulot turi, hajmi/vazni, o'lcham (`L / XL`), badge yoki ingichka dekorativ separator chiziqlar bilan ajratilgan.
3. **Texnik / Huquqiy blok (20–30%):** Tarkib, care-belgilar qatori (barchasi bir xil `ginetex` uslubida), EAC/recycling belgilari, ishlab chiqaruvchi, `Made in Uzbekistan`, shtrix-kod zonasi (`≥ 29.8 × 20.7 mm` oq fon ustida).

### Kompozitsiya intizomi
- **Bir xil grid va tekislash:** Markaziy simmetrik (kosmetika, asal, hang-tag oldi) yoki chapga tekislangan zamonaviy grid (care label, hang-tag orqasi) — ikkalasini tartibsiz aralashtirmang.
- **Havo (Whitespace):** Artboard maydonining kamida **20–30%** bo'sh nafas oladigan joy qolsin; matnlarni chetlarga tiqib qo'ymang.
- **Maksimal 2 ta shrift oilasi:** 1 ta xarakterli sarlavha shrifti + 1 ta tiniq o'qiladigan yordamchi shrift (`fonts_catalog.json` dan tanlang).
- **Maksimal 2–3 ta asosiy CMYK rang:** 1 ta asosiy fon + 1 ta kontrast matn (K100 yoki oq) + 1 ta aksent rang (oltin, zumrad, bordo, kahrabo).

---

## 3. Mahsulot Turiga Qarab Uslub Yo'nalishlari

| Mahsulot | Tavsiya etilgan shrift juftligi | Vizual elementlar |
|---|---|---|
| **Premium kosmetika / parfyum** | `Cormorant Garamond` + `Montserrat` | Ingichka ikki qatlamli oltin ramka, botanik barg/gul SVG (`vector-asset-sourcing`), keng tracking, to'q CMYK fon |
| **Kiyim birkasi (Hang-Tag)** | `Montserrat` / `Oswald` + `Inter` / `PT Sans` | Oldi: minimalist brend + geometrik/botanik aksent + Ø4 mm teshik; Orqasi: o'lcham bloki, tarkib, care-belgilar, shtrix-kod oq zonasi |
| **Oziq-ovqat / Asal / Tabiiy** | `Lobster` / `Caveat` + `PT Serif` / `Montserrat` | Issiq kahrabo/kraft palitra, geksagon/gul ornamenti, muhr/badge shakli, tidyman/recycling SVG |
| **Tekstil Satin / Care Label** | `PT Sans` / `Roboto` / `Arial` | 1 rang sof **K100** (`0,0,0,100`), tikish joyi 6–8 mm, `ginetex` care belgilar (≥ 4 mm), EAC (≥ 5 mm), min matn 5 pt |
| **Aksiya / Promo Stiker** | `Oswald` + `Montserrat` | Yuqori kontrastli rozetka/yulduz/aylana badge, qalin chiziqli ramka, aniq dieline |

---

## 4. Yakuniy Tekshiruv (O'tkazib yuborish taqiqlangan!)
- Har bir yaratilgan dizaynni **`vectorcraft-master/scripts/render_audit.py`** orqali 240 DPI ga render qilib, `Read` bilan ko'zdan kechiring.
- Agar har qanday matn safe-margin'ga kirib qolgan bo'lsa, shriftlar to'qnashsa, kontrast past bo'lsa yoki kompozitsiya bo'sh/notekis ko'rinsa — darhol tuzatib qayta eksport qiling.
