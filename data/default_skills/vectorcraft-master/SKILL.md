---
name: vectorcraft-master
description: VectorCraft MCP serveri orqali CMYK poligrafiya standartlarida professional vektorli dizayn yaratish, SVG asset joylashtirish, shrift tanlash, eksport qilish va majburiy vizual qayta tekshiruv (Visual Self-Critique) o'tkazish bo'yicha to'liq qo'llanma.
---

# VectorCraft MCP Master Skill (CMYK + Visual Self-Critique)

Ushbu skill **noldan** yoki **foto/eskiz namunasidan** VectorCraft MCP (`mcp__vectorcraft__*`) orqali professional, bosmaga tayyor vektorli dizaynlar yaratish va tekshirish qoidalarini belgilaydi.

> **Eslatma:** Agar kiruvchi fayl tayyor ko'p sahifali yoki aralash (vektor+rastr) `.pdf` bo'lib, uni asl o'lchamida 100% vektorga o'tkazish kerak bo'lsa, bu skill o'rniga **`pdf-vector-rebuilder`** skilli ishlatiladi.

---

## 1. Hujjat yaratish (DOIM CMYK!) va O'lchamlar
- Yangi poligrafiya hujjatini **doim `colorMode: "cmyk"`** va `rasterEffectsPpi: 300` bilan yarating:
  ```json
  {"command": "file.new", "params": {"width": "60 mm", "height": "40 mm", "units": "Millimeters", "colorMode": "cmyk", "rasterEffectsPpi": 300, "title": "cosmetic_label"}}
  ```
  - Koordinatalar **points (pt)** da yuqoridan pastga (`y` down) ishlaydi: `1 mm = 2.83464567 pt` (masalan: `60 mm = 170.0787 pt`, `40 mm = 113.3858 pt`, `50 mm = 141.7323 pt`, `90 mm = 255.1181 pt`).
  - Agar bleed (masalan, 2 mm yoki 3 mm) so'ralsa, fon va chetga teguvchi elementlarni kesish chizig'idan tashqariga cho'zing.
  - Ikki tomonlama dizaynlar (hang-tag oldi+orqa, buklama etiketka) uchun alohida artboard yoki alohida oldi/orqa fayllar yarating.
- Mavjud `.vectorcraft`, `.svg`, `.pdf`, `.ai` faylni ochish:
  `open_file` -> `{"path": "/to'liq/yo'l/fayl.vectorcraft"}`

---

## 2. Tayyor Vektor Assetlar va Shakllar
- **Murakkab ikonka, care symbol, mark (EAC, CE, recycling, bayroq) yoki o'simlik/ornamentlarni qo'lda `draw_path` bilan taxminan chizmang!** Avval `vector-asset-sourcing` skilli (`scripts/assets.py`) orqali haqiqiy SVG yuklab oling, so'ngra VectorCraft'ga joylashtiring:
  - Joylashtirish: `run_command` -> `{"command": "file.place", "params": {"path": "/yo'l/icon.svg", "rect": [x, y, w, h]}}`
  - **MUHIM:** Joylashtirilgan SVG RGB rangda keladi — uni darhol `set_paint` orqali CMYK rangga o'tkazing (qora ikonka/matn uchun sof K100: `{"c": 0, "m": 0, "y": 0, "k": 100}`).
  - Takrorlanadigan ikonkalarni `symbol.new` (`{"ids": [...], "name": "..."}`) bilan bitta master simbolga aylantiring.
- **Shtrix-kodlar (EAN-13):** Hech qachon qo'lda chizmang va rastrdan trace qilmang — `.claude/skills/pdf-vector-rebuilder/scripts/ean13_k100.py` orqali haqiqiy GS1 K100 vektor PDF yarating yoki `>= 29.8×20.7 mm` toza oq placeholder zona qoldiring.
- **Oddiy geometriya va kompozitsiya elementlari (`draw_shape` / `draw_path`):**
  - `draw_shape` (`rectangle`, `ellipse`, `polygon`, `star`, `line`) — fon qatlamlari, ichki ramkalar, badge'lar, separator chiziqlar, teshik belgisi (Ø 4–5 mm).
  - `draw_path` — silliq dekorativ to'lqinlar, lenta/ribbonlar, burchak bezaklari (`d: "M ... C ... Z"`).
  - Bir nechta chizish amallarini bitta `command_batch` chaqiruviga jamlab tezkor ishlang.

---

## 3. CMYK Rang Qoidalari (Rich Black taqiqlangan!)
- **Barcha ranglarni CMYK obyekti sifatida bering** (`0..100` shkalada):
  - Sof qora matn, chiziq va care-belgilar (K100): `{"c": 0, "m": 0, "y": 0, "k": 100}`
  - Oq: `{"c": 0, "m": 0, "y": 0, "k": 0}`
  - To'q zumrad / premium tungi fon: `{"c": 90, "m": 60, "y": 40, "k": 65}` (yoki `{"c": 85, "m": 40, "y": 55, "k": 55}`)
  - Oltin / issiq kahrabo aksent: `{"c": 5, "m": 32, "y": 90, "k": 5}`
  - Pichoq konturi (`Dieline` qatlami): `fill: "none"`, `stroke: {"c": 0, "m": 100, "y": 0, "k": 0}`, `strokeWidth: 0.75`
- Hex RGB (`#rrggbb`) ni faqat `file.place` oldidan SVG preview zarur bo'lganda ishlating; hujjat ichidagi barcha obyektlarni CMYK'da saqlang (`set_paint`).

---

## 4. Tipografika va Shriftlar (`add_text`)
- Ishni boshlashdan oldin ishchi papkadagi **`fonts_catalog.json`** (yoki tizim shriftlari) ro'yxatidan mos juftlikni tanlang:
  - **Premium / Kosmetika / Fashion (Serif + Sans):** `Cormorant Garamond` (O'zbek kirill `Ў Қ Ғ Ҳ` ✅) yoki `EB Garamond` / `PT Serif` sarlavha + `Montserrat` yoki `Inter` / `PT Sans` matn.
  - **Zamonaviy / Minimalist / Texnik (Sans + Condensed):** `Montserrat` yoki `Oswald` sarlavha + `Roboto` / `Open Sans` / `Inter` texnik blok.
  - **Tabiiy / Asal / Craft / Oziq-ovqat:** `Lobster` yoki `Caveat` aksent sarlavha + `PT Serif` / `Montserrat` asosiy matn.
  - **Kafolatlangan O'zbek Kirill (`Ў Қ Ғ Ҳ`) shriftlari:** `PT Sans`, `PT Serif`, `Montserrat`, `Cormorant Garamond`, `Oswald`, `Caveat`, `Roboto`, `Inter`, `Liberation Sans`, `DejaVu Sans`, `Arial`. (*Diqqat: `Playfair Display` da `Ҳ` harfi yo'q — O'zbek kirill uchun `Cormorant Garamond` yoki `PT Serif` ishlating!*)
- **Tahrirlanadigan matn:** `.vectorcraft` faylida matn doim **live text** (`add_text`) bo'lib qolsin (egri chiziqqa aylantirmang), shunda mijoz o'lcham/sanani tahrirlay oladi.
- **Minimal poligrafiya o'lchamlari:** Body matn ≥ `5.5–6 pt` (satin ≥ `5 pt`, to'qima ≥ `6.5 pt`), oq/teskari matn ≥ `6 pt`, chiziq qalinligi ≥ `0.25 pt` (to'qima ≥ `0.5 pt`).

---

## 5. MAJBURIY VIZUAL QAYTA TEKSHIRUV SIKLI (Visual Self-Critique Gate)

**Birinchi eksportdan so'ng darhol "tayyor" deb javob bermang!** Quyidagi QA siklini bajarishingiz SHART:

1. **Eksport qiling:**
   - `save_file` -> `{"path": "<target_vc_path>", "preview": true}`
   - `export` -> `{"path": "<target_pdf_path>", "format": "pdf"}`
2. **Deterministik QA + 240 DPI Grid Render ishga tushiring (`Bash`):**
   ```bash
   python ".claude/skills/vectorcraft-master/scripts/render_audit.py" "<target_pdf_path>" --out "<work_dir>/qa" --width-mm <W> --height-mm <H> --safe-mm 2.5
   ```
   *(Agar o'lcham erkin bo'lsa, `--width-mm` va `--height-mm` ni tushirib qoldiring.)*
3. **Ikkala PNG rasmni (`<work_dir>/qa/page_001_clean.png` VA `page_001_qa_grid.png`) `Read` tool orqali KO'Z BILAN TEKSHIRING!**
4. **6-bandli Dizayn & Poligrafiya Nazorat Ro'yxati:**
   - [ ] **O'lcham va Safe Zone:** Barcha matn va muhim belgilar ko'k (cyan) safe-margin chizig'idan ichkaridami? Qizil (`OVERFLOW`/`OVERLAP`) yoki to'q sariq (`MARGIN`) ramka bormi?
   - [ ] **Matn to'qnashuvi va sig'ishi:** Matnlar bir-biriga, ramkaga, teshik (hole) joyiga yoki shtrix-kod zonasiga tegmayaptimi?
   - [ ] **Kirill/Lotin gliflari:** `O'`, `G'`, `Ў`, `Қ`, `Ғ`, `Ҳ`, `•`, `°` belgilari kvadrat (`□□`) bo'lib tushib qolmaganmi?
   - [ ] **Vizual ierarxiya va balans:** Brend nomi darhol ko'zga tashlanadimi? Bo'sh joy (whitespace) muvozanatlimi? Elementlar markaziy chiziqqa nisbatan aniq tekislanganmi?
   - [ ] **Simvollar va kontrast:** Care belgilari, ikonka va ornamentlar tiniq, bir xil uslubda va fon bilan yetarli kontrastdami?
   - [ ] **CMYK tozaligi:** `qa_report.json` da keraksiz RGB yoki Rich Black ogohlantirishlari yo'qmi?
5. **Tuzatish va Qayta Eksport:** Agar bitta ham kamchilik topsangiz (yoki `qa_report.json` da `passed: false` / muhim ogohlantirish chiqsa), VectorCraft hujjatida tuzating, `.vectorcraft` va `.pdf` ni qayta saqlang, `render_audit.py` ni qayta yurgizing va yakuniy `page_001_clean.png` ni `Read` bilan tasdiqlang!
