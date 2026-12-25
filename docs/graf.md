# Graf lijekova

Graf povezuje lijekove sa supstancama koje sadrže, supstance s farmakološkim grupama, a supstance i grupe sa stanjima i međusobnim interakcijama. Podaci se nalaze u CSV fajlovima u folderu `data`, a u Neo4j bazu ih učitava skripta `src/import_data.py`.

Graf ima **89 čvorova** i **192 veze**.

![Prikaz grafa](../images/graf.png)

Boje na slici:

| Boja | Vrsta čvora |
|---|---|
| zelena | `Lijek` |
| plava | `Supstanca` |
| narandžasta | `Grupa` |
| ljubičasta | `Stanje` |

## Čvorovi

| Oznaka | Broj | Šta predstavlja | Svojstva | Primjer |
|---|---:|---|---|---|
| `Lijek` | 20 | lijek pod zaštićenim nazivom | `naziv`, `oblik`, `smpc`, `uputstvo` | BRUFEN |
| `Supstanca` | 20 | aktivna supstanca | `naziv` | ibuprofen |
| `Grupa` | 13 | farmakološka grupa | `naziv` | NSAIL |
| `Stanje` | 36 | bolest, stanje ili simptom | `naziv` | peptički ulkus |

Svojstva `smpc` i `uputstvo` sadrže linkove na sažetak karakteristika lijeka i uputstvo za pacijenta.

Svojstvo `naziv` je jedinstveno unutar svake vrste čvora. To garantuju ograničenja (constraints) koja skripta postavlja prije uvoza.

Isto stanje može biti i kontraindikacija i nuspojava. Od 36 stanja, 11 ima obje uloge, na primjer krvarenje i angioedem. Ulogu ne određuje čvor, nego vrsta veze koja vodi do njega.

## Veze

| Veza | Broj | Od | Do | Svojstva |
|---|---:|---|---|---|
| `SADRŽI_SUPSTANCU` | 24 | `Lijek` | `Supstanca` | nema |
| `PRIPADA` | 20 | `Supstanca` | `Grupa` | nema |
| `KONTRAINDIKOVANO_SA` | 82 | `Supstanca` ili `Grupa` | `Supstanca`, `Grupa` ili `Stanje` | `opis`, `izvor`, a kod interakcija i `ozbiljnost` |
| `MOŽE_IZAZVATI` | 66 | `Supstanca` ili `Grupa` | `Stanje` | `izvor` |

```mermaid
graph LR
    L[Lijek] -->|SADRŽI_SUPSTANCU| S[Supstanca]
    S -->|PRIPADA| G[Grupa]
    S ---|KONTRAINDIKOVANO_SA| S
    S ---|KONTRAINDIKOVANO_SA| G
    G ---|KONTRAINDIKOVANO_SA| G
    S -->|KONTRAINDIKOVANO_SA| T[Stanje]
    G -->|KONTRAINDIKOVANO_SA| T
    S -->|MOŽE_IZAZVATI| T
    G -->|MOŽE_IZAZVATI| T
```

### SADRŽI_SUPSTANCU

Povezuje lijek s njegovim aktivnim supstancama. Većina lijekova ima jednu supstancu. Izuzeci su CAFFETIN s četiri i ENAP-H s dvije, pa 20 lijekova ima ukupno 24 veze.

### PRIPADA

Povezuje supstancu s njenom grupom. Svaka supstanca pripada tačno jednoj grupi.

### KONTRAINDIKOVANO_SA

Ova veza ima dva značenja, zavisno od toga šta povezuje:

- **Interakcija** (36 veza) povezuje dvije supstance, dvije grupe ili supstancu i grupu. Svojstvo `ozbiljnost` ima vrijednost `oprez`, `ozbiljno` ili `kontraindikovano`.
- **Kontraindikacija** (46 veza) povezuje supstancu ili grupu sa stanjem kod kojeg se ne smije primjenjivati. Ona nema svojstvo `ozbiljnost`.

Interakcija važi u oba smjera. Neo4j svaku vezu čuva s jednim smjerom, pa interakcije u upitima treba tražiti bez strelice: `(a)-[:KONTRAINDIKOVANO_SA]-(b)`.

Grupe NSAIL i opioidi imaju i vezu same sa sobom. Ona znači da istovremena primjena dva lijeka iz iste grupe nosi ozbiljan rizik.

### MOŽE_IZAZVATI

Povezuje supstancu ili grupu s mogućom nuspojavom.

### Veze preko grupe

Podatak zapisan na nivou grupe odnosi se na sve njene supstance, ali se ne kopira na svaku od njih. Zato se do njega dolazi preko veze `PRIPADA`:

```text
(BRUFEN)-[:SADRŽI_SUPSTANCU]->(ibuprofen)-[:PRIPADA]->(NSAIL)-[:KONTRAINDIKOVANO_SA]->(peptički ulkus)
```

Iz ove putanje slijedi da je BRUFEN kontraindikovan kod peptičkog ulkusa, iako ta veza nije upisana direktno na supstancu ibuprofen.

## Od CSV fajlova do grafa

Svaki red u CSV fajlu postaje jedan ili više čvorova i veza. U primjerima je prvi red zaglavlje, a drugi stvarni podatak iz fajla.

| Fajl | Čvorovi koje stvara | Veze koje stvara |
|---|---|---|
| `supstance.csv` | `Supstanca`, `Grupa` | `PRIPADA` |
| `lijekovi.csv` | `Lijek` | `SADRŽI_SUPSTANCU` |
| `interakcije.csv` | nema | `KONTRAINDIKOVANO_SA` |
| `kontraindikacije.csv` | `Stanje` | `KONTRAINDIKOVANO_SA` |
| `nuspojave.csv` | `Stanje` | `MOŽE_IZAZVATI` |

Fajlovi se učitavaju ovim redoslijedom jer se lijekovi, interakcije, kontraindikacije i nuspojave oslanjaju na već uvezene supstance i grupe.

### 1. supstance.csv

```csv
supstanca,grupa
ibuprofen,NSAIL
```

```text
(:Supstanca {naziv: "ibuprofen"})-[:PRIPADA]->(:Grupa {naziv: "NSAIL"})
```

Vrijednost u koloni `grupa` uvijek se čita kao jedan naziv. Zato je `analgetici|antipiretici`, kojoj pripada paracetamol, jedna grupa, a ne dvije.

### 2. lijekovi.csv

```csv
naziv,supstance,oblik,smpc,uputstvo
CAFFETIN,kodein|kofein|paracetamol|propifenazon,tableta,https://lijekovi.almbih.gov.ba/FileDownload.ashx?attachID=1008352,https://lijekovi.almbih.gov.ba/FileDownload.ashx?attachID=1008353
```

```text
(:Lijek {naziv: "CAFFETIN", oblik: "tableta", smpc: "...", uputstvo: "..."})
(CAFFETIN)-[:SADRŽI_SUPSTANCU]->(kodein)
(CAFFETIN)-[:SADRŽI_SUPSTANCU]->(kofein)
(CAFFETIN)-[:SADRŽI_SUPSTANCU]->(paracetamol)
(CAFFETIN)-[:SADRŽI_SUPSTANCU]->(propifenazon)
```

Supstance su razdvojene znakom `|`, a svaka postaje posebna veza.

### 3. interakcije.csv

```csv
strana_a,strana_b,ozbiljnost,opis,izvor
paracetamol,NSAIL,oprez,istovremena primjena paracetamola i nesteroidnih protuupalnih lijekova povećava oštećenje funkcije bubrega,https://lijekovi.almbih.gov.ba/FileDownload.ashx?attachID=1183582
```

```text
(paracetamol)-[:KONTRAINDIKOVANO_SA {ozbiljnost: "oprez", opis: "...", izvor: "..."}]-(NSAIL)
```

Svaka strana može biti supstanca ili grupa. Redovi A–B i B–A smatraju se istom interakcijom.

### 4. kontraindikacije.csv

```csv
supstanca_ili_grupa,stanje,opis,izvor
paracetamol,virusni hepatitis,ne primjenjivati kod bolesnika s virusnim hepatitisom,https://lijekovi.almbih.gov.ba/FileDownload.ashx?attachID=1183582
```

```text
(paracetamol)-[:KONTRAINDIKOVANO_SA {opis: "...", izvor: "..."}]->(:Stanje {naziv: "virusni hepatitis"})
```

Čvor `Stanje` nastaje pri prvom pojavljivanju, a kasnije se ponovo koristi.

### 5. nuspojave.csv

```csv
supstanca_ili_grupa,stanje,izvor
paracetamol,mučnina,https://lijekovi.almbih.gov.ba/FileDownload.ashx?attachID=1183582
```

```text
(paracetamol)-[:MOŽE_IZAZVATI {izvor: "..."}]->(:Stanje {naziv: "mučnina"})
```
