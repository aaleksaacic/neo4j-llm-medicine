# Inteligentni sistem za analizu interakcija lijekova

Aplikacija provjerava da li je bezbjedno uzimati više lijekova zajedno. Korisnik izabere lijekove, a sistem u Neo4j grafu pronalazi direktne interakcije, iste aktivne supstance u različitim lijekovima i skrivene konflikte do kojih se dolazi preko više povezanih čvorova. Jezički model Gemini zatim pronađene rizike objašnjava jednostavnim jezikom.

Sistem koristi Graph RAG pristup: graf određuje koji konflikti postoje i koliko su ozbiljni, a jezički model ih samo objašnjava.


## Sadržaj

1. [Struktura projekta](#struktura-projekta)
2. [Instalacija i pokretanje](#instalacija-i-pokretanje)
3. [Graf i podaci](#graf-i-podaci)
4. [Kako sistem radi](#kako-sistem-radi)
5. [Primjeri za isprobavanje](#primjeri-za-isprobavanje)
6. [Ograničenja](#ograničenja)

## Struktura projekta

```text
neo4j-llm/
├── main.py                  pokreće aplikaciju
├── requirements.txt         potrebne biblioteke
├── requirements-lock.txt    zaključane verzije biblioteka
├── .streamlit/config.toml   boje i font aplikacije
├── data/                    CSV fajlovi iz kojih nastaje graf
├── docs/graf.md             detaljan opis grafa
├── images/graf.png          prikaz grafa
└── src/
    ├── database/
    │   ├── db.py            konekcija s Neo4j bazom
    │   ├── import_data.py   uvoz CSV fajlova u bazu
    │   └── queries.py       Cypher upiti za pronalaženje konflikata
    ├── assistant/
    │   └── assistant.py     grupisanje nalaza i objašnjenja modela Gemini
    └── app/
        ├── app.py           Streamlit interfejs
        └── style.css        izgled interfejsa
```

## Instalacija i pokretanje

### Šta je potrebno

- Python (projekat je razvijan na verziji 3.13)
- Neo4j baza, npr. besplatna instanca na [Neo4j Aura](https://neo4j.com/product/auradb/)
- Gemini API ključ iz [Google AI Studio](https://aistudio.google.com/apikey)

Sve komande se pokreću iz korijenskog foldera projekta.

### 1. Virtuelno okruženje i biblioteke

Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Linux i macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Glavne biblioteke su `neo4j` za rad s bazom, `google-genai` za Gemini, `streamlit` za interfejs i `python-dotenv` za čitanje podešavanja. Za čitanje CSV fajlova koristi se `pandas`, koji se instalira zajedno sa Streamlitom.

### 2. Podešavanja

U korijenskom folderu treba napraviti fajl `.env`:

```env
NEO4J_URI=neo4j+s://<adresa-baze>
NEO4J_USERNAME=<korisnicko-ime>
NEO4J_PASSWORD=<lozinka>
NEO4J_DATABASE=<naziv-baze>

GEMINI_API_KEY=<api-kljuc>
GEMINI_MODEL=gemini-3.5-flash-lite
```

### 3. Uvoz podataka

```bash
python -m src.database.import_data
```

Skripta postavlja ograničenja u bazi, učitava CSV fajlove i na kraju ispisuje broj čvorova i veza. Može se pokrenuti više puta jer ne pravi duplikate. Neispravne redove preskače i za svaki ispisuje razlog.

Ponovni uvoz ne uklanja iz baze ono što je u međuvremenu obrisano iz CSV fajlova. Za potpuno novi uvoz koristi se:

```bash
python -m src.database.import_data --reset
```

**Pažnja:** opcija `--reset` prije uvoza briše sve čvorove i veze u bazi.

### 4. Pokretanje aplikacije

```bash
python -m main
```

Aplikacija se otvara na adresi `http://localhost:8501`. Ako je port zauzet, može se zadati drugi:

```bash
python -m main --server.port 8502
```

## Graf i podaci

Graf ima 89 čvorova i 192 veze. Interakcije, kontraindikacije i nuspojave uz sebe imaju link na izvor, odnosno dokument Agencije za lijekove i medicinska sredstva BiH (ALMBiH).

### Čvorovi

| Čvor | Broj | Šta predstavlja | Svojstva | Primjer |
|---|---:|---|---|---|
| `Lijek` | 20 | lijek pod zaštićenim nazivom | `naziv`, `oblik`, `smpc`, `uputstvo` | BRUFEN |
| `Supstanca` | 20 | aktivna supstanca | `naziv` | ibuprofen |
| `Grupa` | 13 | farmakološka grupa | `naziv` | NSAIL |
| `Stanje` | 36 | bolest, stanje ili simptom | `naziv` | krvarenje |

Svojstvo `smpc` je link na sažetak karakteristika lijeka, a `uputstvo` link na uputstvo za pacijenta.

### Relacije

| Relacija | Broj | Od | Do | Svojstva |
|---|---:|---|---|---|
| `SADRŽI_SUPSTANCU` | 24 | `Lijek` | `Supstanca` | nema |
| `PRIPADA` | 20 | `Supstanca` | `Grupa` | nema |
| `KONTRAINDIKOVANO_SA` | 82 | `Supstanca` ili `Grupa` | `Supstanca`, `Grupa` ili `Stanje` | `opis`, `izvor`, `ozbiljnost` |
| `MOŽE_IZAZVATI` | 66 | `Supstanca` ili `Grupa` | `Stanje` | `izvor` |

Relacija `KONTRAINDIKOVANO_SA` ima dva značenja:

- **Interakcija** (36 veza) povezuje supstance i grupe međusobno. Samo ona ima svojstvo `ozbiljnost`, s vrijednostima `oprez`, `ozbiljno` ili `kontraindikovano`. Važi za obje strane, iako Neo4j svaku vezu čuva u jednom smjeru.
- **Kontraindikacija** (46 veza) povezuje supstancu ili grupu sa stanjem kod kojeg se ne smije koristiti.

Pravilo zapisano na grupi važi za sve njene supstance. Na primjer, interakcija između grupe NSAIL i varfarina odnosi se i na ibuprofen i na diklofenak, pa se ne upisuje posebno za svaku supstancu.

### CSV fajlovi

| Fajl | Kolone | Šta nastaje u grafu |
|---|---|---|
| `supstance.csv` | `supstanca`, `grupa` | čvorovi `Supstanca` i `Grupa`, relacija `PRIPADA` |
| `lijekovi.csv` | `naziv`, `supstance`, `oblik`, `smpc`, `uputstvo` | čvorovi `Lijek`, relacija `SADRŽI_SUPSTANCU` |
| `interakcije.csv` | `strana_a`, `strana_b`, `ozbiljnost`, `opis`, `izvor` | relacija `KONTRAINDIKOVANO_SA` između supstanci i grupa |
| `kontraindikacije.csv` | `supstanca_ili_grupa`, `stanje`, `opis`, `izvor` | čvorovi `Stanje`, relacija `KONTRAINDIKOVANO_SA` prema stanju |
| `nuspojave.csv` | `supstanca_ili_grupa`, `stanje`, `izvor` | čvorovi `Stanje`, relacija `MOŽE_IZAZVATI` |

Fajlovi se uvoze ovim redoslijedom, jer se ostali oslanjaju na već uvezene supstance i grupe. Ako lijek ima više supstanci, one se u koloni `supstance` razdvajaju znakom `|`, npr. `kodein|kofein|paracetamol|propifenazon` za CAFFETIN.

Detaljniji opis s primjerima redova nalazi se u [docs/graf.md](docs/graf.md).

## Kako sistem radi

Svaka provjera prolazi kroz četiri koraka: pretragu grafa, grupisanje nalaza, objašnjenje i prikaz.

### 1. Pretraga grafa

Upiti u `queries.py` traže tri vrste konflikata:

| Vrsta | Šta se traži | Primjer putanje |
|---|---|---|
| Interakcija | supstance ili grupe dva lijeka koje su direktno povezane | `BRUFEN → ibuprofen → NSAIL → varfarin ← FARIN` |
| Isti sastojak | ista supstanca u više lijekova | `CAFFETIN → paracetamol ← DALERON` |
| Skriveni lanac | jedan lijek može izazvati stanje kod kojeg se drugi ne smije uzimati | `BRUFEN → ibuprofen → NSAIL → krvarenje ← varfarin ← FARIN` |

Ovo je višeslojno (multi-hop) pretraživanje: lijekovi nisu direktno povezani, nego se veza otkriva preko supstanci, grupa i stanja. Dio upita `[:PRIPADA*0..1]` omogućava da se jednim upitom obuhvate pravila zapisana na supstanci i pravila zapisana na njenoj grupi.

Skriveni lanac se može provjeriti i direktno u Neo4j konzoli:

```cypher
MATCH (l1:Lijek)-[:SADRŽI_SUPSTANCU]->(:Supstanca)-[:PRIPADA*0..1]->()
      -[:MOŽE_IZAZVATI]->(st:Stanje)
MATCH (st)<-[:KONTRAINDIKOVANO_SA]-()<-[:PRIPADA*0..1]-(:Supstanca)
      <-[:SADRŽI_SUPSTANCU]-(l2:Lijek)
WHERE l1.naziv = 'BRUFEN' AND l2.naziv = 'FARIN'
RETURN DISTINCT l1.naziv, st.naziv, l2.naziv
```

### 2. Grupisanje nalaza

Upiti vraćaju parove lijekova, pa bi se isto objašnjenje ponavljalo za svaki par. Zato se rezultati spajaju:

- **Interakcije** se spajaju kada imaju istu početnu supstancu ili grupu, ozbiljnost, opis i izvor. Tako parovi BRUFEN + FARIN i VOLTAREN + FARIN postaju jedan nalaz: `BRUFEN, VOLTAREN + FARIN`.
- **Isti sastojak** daje jedan nalaz po supstanci, sa svim lijekovima koji je sadrže.
- **Skriveni lanci** se spajaju po stanju. Svi lijekovi koji mogu izazvati krvarenje ili se kod njega ne smiju uzimati nalaze se u jednom nalazu.

Nalazi se zatim ređaju po ozbiljnosti: kontraindikovano, ozbiljan rizik, oprez, moguć rizik. Za interakcije ozbiljnost dolazi iz baze. Isti sastojak se uvijek označava kao ozbiljan rizik, a skriveni lanac kao moguć rizik, jer konflikt postoji tek ako se stanje pojavi.

### 3. Objašnjenje

Grupisani nalazi se šalju modelu Gemini u jednom zahtjevu. Model vraća kratak pregled cijele kombinacije, a za svaki nalaz:

- šta se pacijentu može desiti
- zašto se to dešava
- na koje simptome treba paziti
- šta treba uraditi

| Iz grafa | Od jezičkog modela |
|---|---|
| koji konflikti postoje | mehanizam djelovanja |
| ozbiljnost i opis | simptomi |
| izvor (ALMBiH) | praktičan savjet |

Modelu je u uputstvu zabranjeno da dodaje nove interakcije, mijenja ozbiljnost, navodi doze ili savjetuje prekid terapije. Nazive lijekova mora pisati tačno kao u bazi, a kod dodatno ispravlja nazive kojima je model dodao padežni nastavak.

Ako je Gemini preopterećen, zahtjev se ponavlja do četiri puta. Ako ni tada ne uspije, aplikacija prikazuje nalaze iz baze bez dodatnog objašnjenja.

### 4. Prikaz

Na vrhu je kratak pregled, a ispod lista nalaza koja se može filtrirati po vrsti. Otvaranjem nalaza prikazuju se putanja kroz graf, objašnjenje i link na izvor. Strelice u putanji prate smjer relacija u bazi, pa se kod skrivenog lanca obje strane sastaju u stanju.

## Primjeri za isprobavanje

| Kombinacija | Šta pokazuje |
|---|---|
| CAFFETIN + DALERON | dva lijeka sadrže istu supstancu, paracetamol |
| BRUFEN + VOLTAREN | dva lijeka iz iste grupe, NSAIL |
| BRUFEN + FARIN | interakcija preko grupe i skriveni lanac preko krvarenja |
| KLACID + VASILIP | kombinacija koja je kontraindikovana |
| BRUFEN + VOLTAREN + DALERON + CAFFETIN + FARIN | grupisanje više lijekova u zajedničke nalaze |

## Ograničenja

- Baza sadrži samo 20 lijekova. Ako konflikt nije pronađen, to ne znači da je kombinacija bezbjedna.
- Doza, trajanje terapije, godine i bolesti pacijenta ne uzimaju se u obzir.
- Objašnjenja piše jezički model iz opšteg znanja, pa mogu sadržati greške. Izvor ALMBiH odnosi se na nalaz, a ne na objašnjenje.
- Provjera većeg broja lijekova traje duže, jer model objašnjava svaki nalaz.
