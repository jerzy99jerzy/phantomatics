# Pairwise vs Bipartite: mechanizm różnicy, krok po kroku

Ten dokument rozwija wątpliwość z poprzedniego review ("18 vs 19 kont, różne
peryferia") i prześledza ją do końca. Wniosek zmienił się w trakcie analizy,
więc zaczynam od korekty własnej wcześniejszej diagnozy.

---

## 0. Korekta: co naprawdę się różni (i czego NIE napisałem dobrze)

W poprzednim review napisałem, że silniki "dają nieco różne klastry (size 18 vs
19 na naiwnym)" i że "przełączenie silnika zmienia peryferyjne członkostwo
klastra". To było prawdą tylko powierzchownie i **źle zdiagnozowane**. Prześledzenie
mechanizmu ujawniło trzy rzeczy, których wtedy nie widziałem:

1. **Top-ranked klaster jest bit-identyczny w obu silnikach** - 14 kont, zero
   różnicy. Klaster, który realnie się liczy (najwyższy score, prawdziwy sygnał
   koordynacji), jest w obu ścieżkach dokładnie ten sam.

2. **Liczby "18 vs 19" pochodziły z bug-a raportowania, nie z detekcji.** CLI
   drukowało `cluster_id` (surowy indeks społeczności z Leiden) jako etykietę
   "#", a `cluster_id` NIE odpowiada pozycji w rankingu i różni się między
   silnikami. `grep "#0"` łapał więc **różne klastry** w obu silnikach - oba
   przypadkiem o etykiecie cluster_id=0, oba na DNIE rankingu (najniższy score),
   a nie na szczycie. Porównywałem jabłko z gruszką, myśląc że to dwa jabłka.

3. **Realna różnica jest na rank-1 (klaster szumu), nie na rank-0.** 18 vs 19
   kont dotyczy klastra o score ~0.03 (dwadzieścia razy niższym niż top), który
   jest zlepkiem organicznego szumu, nie sygnałem koordynacji.

Bug raportowania naprawiony (CLI drukuje teraz `rank N (leiden_cid=M)`). Poniżej
prawdziwy mechanizm różnicy, która pozostaje realna, ale w zupełnie innym
miejscu niż sądziłem.

---

## 1. Skąd bierze się różnica - dwie tokenizacje tego samego sygnału

Oba silniki liczą pięć kanałów koordynacji. Cztery z nich (infra_domain,
content_phash, shared_source, temporal_coretweet w rdzeniu) są **równoważne**
między silnikami, bo opierają się na dokładnym współdzieleniu tokenu (ta sama
domena, ten sam hash, to samo źródło). Różnica siedzi w JEDNYM kanale:
**content_neardup** - i pochodną w temporal_coretweet.

### Pairwise (channels.py): weryfikacja parami

Stary silnik dla near-dup robi tak:
1. liczy SimHash każdego tekstu (64-bitowy odcisk)
2. grupuje w kubełki LSH (banding) żeby znaleźć KANDYDATÓW na pary
3. dla każdej pary kandydatów **weryfikuje dystans Hamminga** (`<=6 bitów`)
4. krawędź powstaje TYLKO jeśli para przejdzie weryfikację Hamminga

To jest dokładne: dwa teksty są połączone wtedy i tylko wtedy, gdy ich odciski
różnią się o <=6 bitów. Kubełek LSH to tylko przyspieszenie (redukcja par do
sprawdzenia), nie kryterium końcowe.

### Bipartite (bipartite.py): współczłonkostwo kubełka

Nowy silnik dla near-dup robi tak:
1. liczy SimHash każdego tekstu
2. dla każdego z 4 pasm bierze 16-bitowy wycinek jako TOKEN (`nd:band:bucket`)
3. konto -> lista tokenów kubełkowych; projekcja B·Bᵀ łączy konta dzielące token

Tu **nie ma weryfikacji Hamminga**. Dwa konta są połączone, jeśli wpadły do tego
samego 16-bitowego kubełka w którymkolwiek paśmie. To jest APROKSYMACJA dokładnej
relacji near-dup: współczłonkostwo kubełka implikuje bliskość Hamminga
prawdopodobnie, ale nie deterministycznie.

### Sedno różnicy

- **Pairwise**: krawędź near-dup = udowodniona bliskość (Hamming <=6).
- **Bipartite**: krawędź near-dup = współdzielony kubełek LSH (bliskość
  prawdopodobna, niezweryfikowana).

Bipartyt jest odrobinę bardziej HOJNY w kanale near-dup: dopuszcza pary, które
dzielą kubełek, ale mają dystans Hamminga np. 8-10 (fałszywie bliskie w obrębie
16-bitowego pasma). Pairwise takie pary odrzuca na kroku weryfikacji.

---

## 2. Dlaczego różnica dotyka TYLKO szumu, nie sygnału

To jest najważniejsza część i dokładnie to, co czyni aproksymację akceptowalną.

Prawdziwy skoordynowany klaster (top-ranked, 14 kont) jest spojony przez **wiele
kanałów naraz**: współdzieloną domenę (infra), reużyte phashe, wspólne źródło
(shared_source), ciasny co-retweet. Te kanały są w obu silnikach IDENTYCZNE, bo
opierają się na dokładnym tokenie. Klaster koordynacji nie potrzebuje kanału
near-dup, żeby się utrzymać - trzyma się na infrze i shared_source, które są
bit-identyczne. Dlatego rank-0 jest ten sam co do konta.

Klaster szumu (rank-1) to co innego. Prześledziłem konta, które się różnią:

```
tylko pairwise:  acct_org_17, acct_org_33   (postow=2-3, retweetow=0, zrodel=0)
tylko bipartite: acct_org_02                (postow=1,   retweetow=0, zrodel=0)
```

To są organiczne konta BEZ retweetów i BEZ współdzielonych źródeł. Nie mają
żadnego mocnego kanału - łączą się z klastrem szumu WYŁĄCZNIE przez słaby sygnał
treściowy (przypadkowa kolizja SimHash na krótkim tekście). To jest dokładnie
region, gdzie aproksymacja kubełkowa vs weryfikacja Hamminga daje inne krawędzie:
przy słabym, granicznym sygnale near-dup jedno konto wpada, drugie wypada,
zależnie od tego, czy silnik weryfikuje Hamming czy ufa kubełkowi.

Mechanizm w jednym zdaniu: **różnica silników objawia się tylko tam, gdzie near-dup
jest JEDYNYM łączącym sygnałem - czyli w organicznym szumie, nigdy w
wielokanałowym klastrze koordynacji.**

---

## 3. Dlaczego SimHash na krótkich tekstach potęguje efekt

Dodatkowy czynnik, który to zaostrza (flagowany wcześniej jako osobny TODO).
SimHash liczę na 3-gramach SŁOWNYCH. Krótki organiczny tweet (np. "Pogoda dzis
dobra (347)") ma 3-4 słowa, czyli 1-2 trigramy. Przy tak małej liczbie cech:

- odcisk SimHash jest zdominowany przez pojedyncze trigramy
- dwa niepowiązane krótkie teksty mogą przypadkiem trafić w ten sam 16-bitowy
  kubełek pasma (mała entropia -> więcej kolizji)
- weryfikacja Hamminga (pairwise) częściowo to ratuje, bo sprawdza pełne 64 bity;
  współczłonkostwo kubełka (bipartite) nie ma tej siatki bezpieczeństwa

Stąd akurat organiczne konta o 1-2 postach są najbardziej podatne na rozjazd
między silnikami. Gdyby teksty były dłuższe (jak narracje botnetu, 15-20 słów),
odciski byłyby bogatsze i kolizje kubełkowe rzadsze - różnica by zniknęła.

---

## 4. Konsekwencje i decyzja projektowa

### Co to znaczy w praktyce

- **Recovery jest identyczny** (F1=0.963 oba silniki, ten sam FP `acct_bridge_01`),
  bo metryka mierzy top-ranked klaster względem prawdy podstawowej, a ten jest
  bit-identyczny.
- Różnica żyje w klastrze szumu, który i tak jest odfiltrowany przez score (rank-1
  ma score 20x niższy) i w realnym użyciu nie trafiłby do przeglądu człowieka.
- Bipartyt jest odrobinę bardziej recall-hojny w near-dup (dopuszcza niezweryfikowane
  pary kubełkowe), pairwise odrobinę bardziej precyzyjny. Oba w regionie, który
  nie wpływa na decyzje.

### Trzy opcje

**A. Zostawić jak jest (rekomendacja).** Różnica jest w szumie poniżej progu
istotności, top-ranked identyczny, recovery identyczny. Koszt bit-identyczności
nie kupuje nic, co zmienia decyzje operatora. Udokumentować aproksymację w
docstringu near-dup (jest) i zamknąć temat.

**B. Dodać weryfikację Hamminga do bipartytu.** Po projekcji B·Bᵀ, dla krawędzi
z kanału near-dup, doliczyć filtr Hamminga na parach kandydatów. Przywraca
bit-identyczność, ale wprowadza z powrotem pętlę po parach dla near-dup -
częściowo cofa zysk wydajnościowy w tym jednym kanale. Sensowne TYLKO jeśli
kiedyś near-dup stanie się jedynym dostępnym sygnałem (np. przeciwnik zabije
wszystkie inne kanały), co dziś nie zachodzi.

**C. Poprawić tokenizację near-dup (char-n-gramy).** Zamiast 3-gramów słownych,
liczyć SimHash na char-n-gramach (np. 4-znakowych). Bogatszy odcisk na krótkich
tekstach -> mniej kolizji kubełkowych -> różnica silników maleje sama, bez
kosztu weryfikacji Hamminga. To adresuje PRZYCZYNĘ (uboga entropia krótkich
tekstów), nie objaw. Najlepsza opcja, jeśli w ogóle ruszać temat - ale wciąż
opcjonalna, bo problem jest w szumie.

### Rekomendacja

**A teraz, C przy następnym dotknięciu near-dup.** Bit-identyczność między
silnikami nie jest celem samym w sobie - celem jest, żeby DECYZJE (który klaster
trafia do przeglądu, jaka atrybucja) były niezależne od silnika. Ten warunek już
jest spełniony: top-ranked i recovery są identyczne. Różnica w szumie to nie
dług do spłaty, to własność aproksymacji, którą trzeba znać i udokumentować -
co niniejszym jest zrobione.

---

## 5. Metawniosek (proces, nie kod)

Pierwotna wątpliwość była poprawnym instynktem ("silniki dają różne liczby") przy
błędnej diagnozie ("różne top-klastry przez tokenizację"). Prawdziwa przyczyna
liczb była prozaiczna - bug raportowania mylący cluster_id z rankingiem - a realna
różnica silników leży gdzie indziej i jest łagodniejsza, niż sugerowałem. Lekcja:
**gdy dwie ścieżki dają różne liczby, najpierw sprawdź, czy porównujesz te same
obiekty, ZANIM wyjaśnisz różnicę mechanizmem.** Zacząłem od mechanizmu (tokenizacja)
i miałem rację co do jego istnienia, ale przypisałem mu skutek, który w
rzeczywistości pochodził z bug-a etykietowania. Prześledzenie do konkretnego konta
(`acct_org_02` vs `acct_org_17/33`) rozstrzygnęło to, czego teoria sama nie
rozstrzygnęła.
