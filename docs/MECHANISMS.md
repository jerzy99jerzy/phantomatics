# Phantomatics - Mechanizmy, warstwa opisowa

Opis inżynierski mechanizmów faktycznie zaimplementowanych w kodzie (nie z
pamięci - każdy zweryfikowany względem źródła). Prowadzi od surowego eventu do
meta-klastra, z matematyką tam, gdzie jest load-bearing, i etykietami provenance
[zmierzone]/[wniosek]/[projekt] przy twierdzeniach empirycznych.

Konwencja stałych (potwierdzone w kodzie): wagi kanałów
`shared_source=4.0, infra_domain=2.5, content_phash=2.0, content_neardup=2.0,
temporal_coretweet=1.0`; `MASS_KNEE=20.0`; Leiden `ModularityVertexPartition,
n_iterations=-1`.

---

## 1. Model danych: dlaczego jeden płaski schemat eventu

Cały system stoi na jednym znormalizowanym rekordzie (`EVENT_SCHEMA`): post_id,
author, created_at, text, is_retweet, retweeted_post_id, retweeted_author_id,
domains[], media_phashes[], lang, source. To nie jest wygoda - to granica
architektoniczna. Warstwa akwizycji (vendor danych, scraper, partner badawczy)
zmienia się co kilka miesięcy niezależnie od reszty; jeśli detekcja zależałaby od
kształtu konkretnego API, każda zmiana vendora przepisywałaby rdzeń. Adapter
tłumaczy dowolne źródło na ten schemat, a wszystko powyżej jest ślepe na
pochodzenie danych. Fixture syntetyczny i realny eksport są WYMIENNE na tej
granicy - to samo wejście, ten sam kod.

Dwa pola robią pracę, której nie widać na pierwszy rzut oka. `retweeted_author_id`
(nie tylko `retweeted_post_id`) niesie KIERUNEK - kto wzmacnia czyje źródło - co
jest fundamentem warstwy ról (§7). `media_phashes[]` i `domains[]` to listy, bo
jeden post może nieść wiele artefaktów; to zamienia post w zbiór tokenów, co jest
wejściem do całej mechaniki bipartytowej (§4).

---

## 2. Cztery konstrukty, nie jeden - dekompozycja problemu

Zanim mechanizm: system celowo rozdziela cztery zadania o różnej trudności i
różnym statusie epistemicznym, bo ich zlepienie to najczęstszy błąd tej klasy
narzędzi.

- **Koordynacja** (który zbiór kont działa jak jeden organizm) - tractable,
  tania, pewna.
- **Atrybucja** (do kogo ten organizm należy) - epistemicznie najsłabsza,
  najdroższa przy pomyłce. Nigdy w pełni automatyczna.
- **Ekstrakcja narracji** (jaki frame pcha klaster) - tractable, ale definicyjnie
  nieostra.
- **Wczesne ostrzeganie** (co wejdzie następnie) - nie prognoza, tylko nowcasting
  trajektorii.

Kod materializuje to rozdzielenie: detekcja koordynacji produkuje "skoordynowany
klaster o sile X", NIE "botnet wroga". Skok do nazwanego aktora jest zawsze
oznaczony jako spekulacja i oddany człowiekowi. To nie jest ostrożność
kosmetyczna - fałszywie dodatnia atrybucja realnej osoby jako "agenta wroga" to
realna szkoda i (w UE) realna odpowiedzialność prawna.

---

## 3. Pięć kanałów koordynacji - po co wiele i jak się degradują

Koordynacja jest mierzona pięcioma niezależnymi kanałami, bo pojedynczy sygnał
kłamie i każdy da się osobno sfałszować. Kluczowe: kanały NIE są równorzędne -
różnią się odpornością na adaptację przeciwnika, i to steruje wagami.

| kanał | co łączy konta | odporność na adaptację |
|---|---|---|
| `shared_source` | wzmacnianie tego samego źródła | **najwyższa** - porzucić = porzucić operację |
| `infra_domain` | współdzielone domeny | wysoka gdy WSPÓLNA, ale rotacja domen tania |
| `content_phash` | reużyte obrazki/media (perceptual hash) | średnia - perturbacja assetu ją łamie |
| `content_neardup` | niemal-identyczne teksty | średnia - unikatowa treść LLM ją łamie |
| `temporal_coretweet` | podbicie tego samego wpisu w oknie | **najniższa** - jitter czasowy ją łamie |

[zmierzone] Na adwersarialnym fixture (rotacja domen + jitter + unikatowa treść +
perturbacja phash) zabite zostają cztery z pięciu kanałów; `shared_source`
przeżywa i sam odzyskuje klaster na rank-0. To empirycznie odwróciło pierwotne
założenie "infra trzyma najdłużej": *współdzielona* infra trzyma, ale rotacja
domen to tania kontrmiara. Narracji nie da się rotować - jest payloadem, nie
kanałem dostawy. Stąd waga `shared_source` (4.0) > `infra` (2.5).

### Perceptual hashing (phash) - dlaczego nie zwykły hash

Kryptograficzny hash (SHA) zmienia się kompletnie przy zmianie jednego piksela -
bezużyteczny do wykrycia reużytego mema po rekompresji/przeskalowaniu. Perceptual
hash koduje STRUKTURĘ obrazu (rozkład jasności w niskich częstotliwościach), więc
dwie wersje tego samego mema mają bliskie phashe mimo różnych bajtów. To czyni
`content_phash` odpornym na trywialne warianty assetu, ale wciąż łamliwym pod
celową perturbacją (przeciwnik generuje unikatowy obraz per konto).

---

## 4. Rdzeń: bipartyt konto↔token i projekcja B·Bᵀ

To jest centralny mechanizm i największa zmiana efektywnościowa projektu.

### Problem, który rozwiązuje

Naiwna metoda (stary silnik `channels.py`): dla każdego tokenu współdzielonego
przez k kont zbuduj wszystkie pary. Token w k kontach = k(k-1)/2 krawędzi. Token
w 500 kontach = 125 000 krawędzi z JEDNEGO tokenu. Koszt całości O(Σ_t k_t²) -
kwadratowy w popularności tokenu. To jest wektor DoS na własny detektor:
przeciwnik znający pipeline wpuszcza jedną popularną domenę do tysiąca kont i
wysadza pamięć, zanim cokolwiek zostanie wykryte. Twardy cap popularności (stary
cap=25) to tłumił, ale za cenę wycinania legalnej koordynacji średniej wielkości
(kampania 40 kont przekraczała cap i ZNIKAŁA).

### Metoda

Zamiast materializować pary, reprezentuj każdy kanał jako rzadką macierz
incydencji **B** o wymiarach (konta × tokeny). Wpis B[i,j] > 0 znaczy "konto i
użyło tokenu j", ważony przez IDF tokenu (§5). Graf koordynacji to WAŻONA
PROJEKCJA bipartytu na oś kont:

```
A = B · Bᵀ            (konta × konta)
A[u,v] = Σ_j B[u,j] · B[v,j]
```

Interpretacja A[u,v]: suma po wszystkich tokenach, które konta u i v współdzielą,
każdy ważony swoim IDF². Dwa konta dzielące jeden rzadki token dostają wysoką
wagę; dzielące jeden popularny - niską; niedzielące nic - zero (rzadkość
zachowana). Diagonala zerowana (konto nie koordynuje samo ze sobą).

### Dlaczego to jest szybsze

`B · Bᵀ` to rzadki matmul: koszt skaluje się z liczbą niezerowych wpisów (nnz),
nie z Σ_t k_t² materializowanych par. Popularny token wciąż wnosi koszt, ale IDF
tłumi jego wagę PRZED projekcją, a rzadka reprezentacja nie tworzy fizycznie
125k krawędzi w pamięci pośredniej. [zmierzone] Na fixture recovery jest
identyczny jak w silniku parowym (F1=0.963, ten sam FP), przy niższym koszcie.

### Bonus, którego płaski graf nie miał: zachowana struktura

Macierz B pozostaje dostępna po projekcji. Dla dowolnego wykrytego klastra można
zapytać "które konkretnie tokeny łączą te konta" (`top_tokens` w wyniku) -
która domena, które źródło, który kubełek tekstu. To jest dowód dla warstwy
atrybucji i dla red-teamu (odróżnienie jednego dużego klastra od dwóch
nakładających się). Płaski graf par tę informację gubił w sumowaniu wag.

### Jeden mechanizm dla pięciu kanałów

Każdy kanał to tylko inna definicja tokenu (`TOKENIZERS`):
domena→token, phash→token, źródło→`src:{id}`, co-retweet→`ct:{post}:{okno}`,
near-dup→`nd:{pasmo}:{kubełek}`. Dodanie kanału = zdefiniowanie tokenizacji, nie
napisanie kolejnej pętli O(k²). Meta-klaster (§8) to ta sama projekcja o poziom
wyżej.

---

## 5. Ważenie IDF - dlaczego współdzielenie rzadkiego tokenu znaczy więcej

Waga tokenu współdzielonego przez k kont to `1 / log₂(1 + k)`. To jest wariant
IDF (inverse document frequency) z wyszukiwania informacji, przeniesiony na
koordynację.

Intuicja: współdzielenie domeny używanej przez 3 konta to mocny sygnał (mało kto
jej używa, zbieżność podejrzana); współdzielenie domeny używanej przez 300 kont
(np. youtube.com) to prawie żaden sygnał (wszyscy jej używają). IDF koduje to
ciągle:

```
k=2   -> waga 0.63     (rzadki, mocny sygnał)
k=10  -> waga 0.29
k=100 -> waga 0.15
k=500 -> waga 0.11     (popularny, słaby, ale NIEZEROWY)
```

Krytyczna różnica względem starego twardego capa: IDF nie ZERUJE popularnych
tokenów, tylko je tłumi. Kampania 40 kont dzielących źródło nie znika - dostaje
niższą wagę per token, ale wciąż wnosi sygnał, a jeśli dzieli WIELE tokenów, sumują
się one w projekcji. Token w pojedynczym koncie (k=1) jest odrzucany - nie niesie
żadnej informacji o koordynacji (nie ma z kim koordynować).

[projekt] Red-team nota w kodzie: sam IDF nie broni w pełni przed adwersarzem,
który rozprasza token na tyle kont, by go rozcieńczyć. Dlatego tłumienie żyje w
IDF (ciągłe), a nie w capie (skokowym) - ale przy realnym feedzie z k >> n warto
dodać próg sanity na skrajną popularność PRZED projekcją (ochrona pamięci).

---

## 6. Wykrywanie niemal-duplikatów: SimHash + LSH banding

Kanał `content_neardup` musi wykryć teksty "niemal identyczne" (parafrazy,
drobne warianty), nie tylko dokładne kopie. Mechanizm dwustopniowy.

### SimHash - odcisk odporny na drobne zmiany

Zwykły hash tekstu zmienia się kompletnie przy jednym słowie. SimHash produkuje
64-bitowy odcisk, który zmienia się PROPORCJONALNIE do zmiany treści:

1. tekst → 3-gramy słowne (przesuwne okna po 3 słowa)
2. każdy 3-gram → 64-bitowy hash (blake2b)
3. dla każdej z 64 pozycji bitowych: sumuj +1 jeśli bit ustawiony, -1 jeśli nie,
   po wszystkich 3-gramach
4. bit wyniku = 1 jeśli suma dodatnia, inaczej 0

Efekt: dwa teksty różniące się o jedno słowo dzielą większość 3-gramów, więc ich
odciski różnią się o mało bitów. Podobieństwo tekstu = bliskość odcisków w
dystansie Hamminga (liczba różniących się bitów).

### LSH banding - jak znaleźć bliskie odciski bez porównywania wszystkich par

Porównanie każdej pary odcisków to znów O(n²). LSH (locality-sensitive hashing)
banding to obchodzi: podziel 64 bity na 4 pasma po 16 bitów. Dwa konta są
KANDYDATAMI na parę near-dup, jeśli dzielą pełne 16-bitowe pasmo (identyczny
wycinek). Logika: jeśli odciski są bliskie w Hammingu, z wysokim
prawdopodobieństwem zgadzają się na całym którymś paśmie; jeśli dalekie, prawie
na pewno nie.

### Dwie realizacje - i tu leży różnica silników

- **Silnik parowy** używa pasm tylko do znalezienia kandydatów, potem
  WERYFIKUJE dystans Hamminga (≤6) na pełnych 64 bitach. Krawędź = udowodniona
  bliskość.
- **Silnik bipartytowy** traktuje kubełek pasma jako TOKEN (`nd:pasmo:kubełek`).
  Współdzielenie kubełka = krawędź, BEZ weryfikacji Hamminga. Aproksymacja:
  szybsza, ale dopuszcza pary fałszywie bliskie w obrębie pasma.

[zmierzone] Ta różnica objawia się WYŁĄCZNIE na kontach, dla których near-dup
jest jedynym łączącym sygnałem (organiczny szum, konta bez retweetów i wspólnych
źródeł), nigdy w wielokanałowym klastrze koordynacji. Top-ranked klaster jest
bit-identyczny w obu silnikach. Zaostrza to SimHash na krótkich tekstach (mała
entropia → więcej przypadkowych kolizji kubełkowych) - stąd rekomendacja
char-n-gramów zamiast słownych 3-gramów, jeśli kiedyś ruszać ten kanał.

---

## 7. Fuzja, Leiden i scoring - od krawędzi do rankingu klastrów

### Fuzja kanałów

Pięć projekcji kanałowych normalizuje się osobno do [0,1] (max-scaling, bo kanały
mają nieporównywalne jednostki surowe), potem sumuje z wagami:

```
A_fused = Σ_c waga_c · normalize(A_c)
```

Wagi kodują decyzję red-team o odporności (§3). Krawędzie poniżej progu
(`min_edge_weight=0.15`) są przycinane, izolaty odrzucane.

### Leiden - wykrywanie społeczności

Na zfuzowanym grafie ważonym uruchamiany jest algorytm Leiden
(`ModularityVertexPartition`). Leiden dzieli graf na społeczności maksymalizujące
modularity - miarę "więcej krawędzi wewnątrz grupy, niż wynikałoby z przypadku".
Wybór Leiden nad Louvain jest świadomy: Louvain potrafi produkować społeczności
wewnętrznie niespójne (rozłączone kawałki w jednej etykiecie); Leiden gwarantuje
spójność społeczności i jest stabilniejszy. `n_iterations=-1` = iteruj do
zbieżności, dla powtarzalności wyniku (ten sam wynik przy tym samym seedzie -
[zmierzone] top score deterministyczny przez 3 runy).

Klaster = PODEJRZENIE koordynacji, nie dowód intencji. Timed link-sharing wykrywa
też grupy medialne, aktywistów, sieci reklamowe - granica koordynacja/inautentyczność
jest analitycznie nieostra.

### Scoring: density × corroboration × mass

Każdy klaster dostaje score złożony z trzech czynników o rozłącznych rolach.
Formuła (potwierdzona w kodzie):

**density** - intensywność sygnału koordynacji:
```
density = (Σ_c waga_c · strength_c · coverage_c) / Σ_c waga_c
```
gdzie strength_c = średnia waga krawędzi kanału c wewnątrz klastra, coverage_c =
frakcja par wewnętrznych połączonych w kanale c. coverage niesie większość
informacji: jedna mocna para to nie klaster, spójne pokrycie to klaster.

**corroboration** - jak dobrze udowodniony klaster:
```
corroboration = max(breadth, peak)
breadth = (Σ waga_c dla kanałów z coverage_c > 0) / Σ waga_c
peak    = max_c (strength_c · coverage_c)
```
To jest naprawa defektu logicznego. Pierwotnie corroboration = sama breadth
(frakcja aktywnych kanałów), co KARAŁO jedyny kanał, który przeżył adaptację:
klaster z jednym mocnym odpornym sygnałem (shared_source o pełnym pokryciu)
przegrywał z klastrem czterech słabych przypadkowych. Reguła "nie ufaj jednemu
kanałowi" obrócona przeciw sobie. `max(breadth, peak)` pozwala jednemu odpornemu
sygnałowi o wysokim pokryciu samodzielnie unieść klaster.

**mass** - nasycona masa dowodowa, blokuje zatrucie:
```
mass = internal_edges / (internal_edges + MASS_KNEE)     # MASS_KNEE = 20
```
Krzywa nasycenia (soft knee): przy 20 krawędziach wewnętrznych mass≈0.5, dąży do
1 asymptotycznie. Dwa cele naraz: (a) mikro-klaster (3 konta, 1 domena,
coverage=1.0) ma znikomą masę i nie przeskoczy dużego wielokanałowego klastra
samą gęstością - to blokuje wektor detector-poisoning (przeciwnik wstrzykuje
gęsty mikro-klaster, by zepchnąć realny sygnał w rankingu); (b) nasycenie sprawia,
że ogromna organiczna społeczność nie wygrywa samym rozmiarem.

```
score = density · corroboration · mass
```

[wniosek] Każdy z trzech czynników adresuje inny wektor ataku na ranking: density
mierzy sygnał, corroboration broni przed adaptacją do jednego kanału, mass broni
przed zatruciem mikro-klastrem i przed dominacją rozmiaru. Iloczyn, nie suma -
klaster musi wypaść dobrze na WSZYSTKICH trzech, słabość w jednym zeruje.

---

## 8. Warstwa ról (L3): kierunek z grafu retweet-flow

Graf koordynacji jest NIESKIEROWANY - mówi "te konta działają razem", nie
"kto steruje kim". Role wymagają kierunku, odbudowanego z retweetów (kto kogo
wzmacnia: amplifier → source).

Dla każdego konta w klastrze i jego sąsiedztwie liczone są cztery wielkości
[zmierzone z danych]: in_cluster (ile razy wzmocnione przez klaster), in_external
(przez kogoś spoza), out_cluster (ile razy wzmacnia klaster), out_external.
Z bilansu tych czterech wynikają role [wniosek]:

- **origin** - sink narracji: wysokie in_cluster, zero out. Źródło. W grafie
  koordynacji wygląda jak zwykły członek; tu jest ujściem, które wszyscy
  retweetują.
- **amplifier** - trzon botnetu: wzmacnia źródło, mało własnego zasięgu.
- **bridge** - straddler graniczny: retweetuje WEWNĄTRZ klastra I jest
  retweetowany Z ZEWNĄTRZ. To węzeł laundering - punkt, w którym treść botnetu
  przenika do autentycznego zasięgu. Najważniejszy obiekt systemu.
  `bridge_score = (out_cluster · in_external) / (1 + out_external)`: iloczyn
  siły ciągnięcia z klastra i pchania na zewnątrz, tłumiony przez czysto
  zewnętrzny szum.
- **reach_out** - autentyczny target: masowo wzmacniany z zewnątrz, dotyka
  klastra ale masa jest zewnętrzna. Cel operacji, nie uczestnik. Odróżniony od
  bridge bilansem: `in_external ≥ 4·out_cluster` → external sink, nie bridge.

Wszystkie role to POZYCJE STRUKTURALNE, nie zarzuty intencji. "Bridge" nie znaczy
"świadomy agent" - znaczy "konto w pozycji przenoszenia narracji". Świadomość vs
nieświadomość to ocena człowieka (L2), poza zakresem.

[zmierzone] Role degradują się pod adaptacją tak samo jak koordynacja: na
adwersarialnym świecie origin przestaje być wykrywalny jako sink (jitter tłumi
co-retweet → spada in_cluster), bridge łapie fałszywe pozytywy. To strukturalne -
L3 stoi na tym samym retweet-flow, który przeciwnik zaszumia. Realny system musi
to raportować jako niską pewność ról pod wykrytą adaptacją, nie udawać pewności.

---

## 9. Meta-klaster (Sprint 4): koordynacja o poziom wyżej

`shared_source` ma znany wektor obejścia: rozprosz narrację na wiele źródeł, żeby
żadne nie było współwzmacniane. Wtedy koordynacja na poziomie kont fragmentuje się
na wiele małych klastrów (każde źródło ze swoim izolowanym podbotnetem).

Ale rozproszenie źródeł nie USUWA koordynacji - przenosi ją wyżej. Jeśli dziesięć
źródeł seeduje TĘ SAMĄ narrację w TYM SAMYM oknie, to same źródła są skoordynowane,
choć żadne dwa wzmacniacze nie dzielą źródła. Wykrycie tego to ta sama projekcja
bipartytu o poziom wyżej:

```
poziom kont:    konta × tokeny              → koordynacja kont (§4)
poziom źródeł:  źródła × kubełki-narracji   → koordynacja ŹRÓDEŁ
```

Token narracji = kubełek pasma SimHash treści + miękkie nakładające się okno
czasowe. "Miękkie nakładające się" to naprawa bug-a granicy okna: pierwotnie
token sprzęgał treść i czas w jedno (`narr:pasmo:kubełek:okno`), przez co dwa
źródła seedujące tę samą narrację w SĄSIEDNICH oknach dostawały różne tokeny i
wyglądały na nieskoordynowane - ten sam błąd granicy okna co w Sprincie 1.
Naprawa: każdy post emituje token dla DWÓCH nakładających się okien (krok = pół
okna), więc post na granicy i tak koliduje z sąsiadem.

[zmierzone] Na multi-origin fixture (5 źródeł, izolowane podbotnety) koordynacja
kont fragmentuje się na 11 klastrów (największy 6 kont), a meta-klaster odzyskuje
wszystkie 5 skoordynowanych źródeł: P=R=F1=1.0, zero wycieku organicznego szumu.
Warunek: narracja musi być SPÓJNA między źródłami (realna operacja pcha spójny
frame - to założenie z definicji narracji). Zbyt zaszumiona treść rozbija kubełki
SimHash i meta-klaster się dzieli.

---

## 10. Red-team jako warstwa przekrojowa, nie dodatek

Trzy wektory ataku na SAM detektor są wbudowane w projekt, nie dopisane:

**Adaptacja przeciwnika** - świadomy detekcji aktor wprowadza jitter, unikatową
treść LLM, rotację domen. Sygnały czasowe i treściowe padają pierwsze,
infrastrukturalne trzymają dłużej, wspólne źródło/narracja najdłużej. Waga kanałów
i adwersarialny fixture są odpowiedzią na ten wektor.

**Zatruwanie detektora** - przeciwnik wstrzykuje sztuczną koordynację wokół
prawdziwych kont, by wygenerować fałszywe trafienia i zdyskredytować cel albo
zaszumić system. Człon `mass` (nasycenie + blok mikro-klastra) i wymóg
human-in-the-loop przed atrybucją są odpowiedzią.

**DoS na detektor** - popularny token wpuszczony do tysięcy kont wysadza pamięć
w naiwnej materializacji par. Bipartyt (rzadka projekcja zamiast par) i IDF
(tłumienie zamiast eksplozji) są odpowiedzią.

[wniosek] Wspólny mianownik: detektor operacji wpływu sam jest celem operacji
wpływu. Każdy mechanizm, który produkuje oskarżenie (klaster, rola, atrybucja),
jest projektowany z założeniem, że przeciwnik będzie próbował ten mechanizm
nakłonić do fałszywego oskarżenia - stąd konsekwentne oddawanie ostatniego skoku
(intencja, tożsamość aktora) człowiekowi, nigdy automatowi.

---

## Prowenancja twierdzeń w tym dokumencie

- Stałe (wagi, MASS_KNEE, wariant Leiden), formuły scoringu, kształt tokenizacji:
  odczytane ze źródła, nie z pamięci.
- Wyniki [zmierzone]: recovery F1, degradacja pod adaptacją, fragmentacja
  multi-origin - z runów na fixture względem jawnej prawdy podstawowej.
- Etykiety [wniosek]/[projekt]: interpretacje i decyzje projektowe, do rewizji
  gdy zmieni się threat model lub pojawią dane realne.
- Cała walidacja jest na fixture syntetycznym. Realne zbiory (IRA, Doppelganger)
  do offline-walidacji to wciąż TODO - liczby przeniosą się na realny feed z
  nieznanym marginesem, oczekiwany kierunek zmiany: niższy recall (survivorship
  bias w publicznej prawdzie podstawowej) i niższa precyzja (bogatszy szum).
