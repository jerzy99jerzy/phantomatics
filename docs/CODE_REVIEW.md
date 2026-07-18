# Phantomatics - Code Review i opis komponentów

Stan: po Sprincie 4. Review na kodzie z dysku, nie z pamięci (w tym projekcie
kod już raz rozjechał się z narracją, więc każdy plik czytany od nowa).

Werdykt jednym zdaniem: rdzeń jest solidny i dobrze przetestowany względem prawdy
podstawowej, ale sprint-4 zostawił dwa realne bugi integracyjne w CLI (naprawione
w trakcie tego review) i jeden dług architektoniczny (dwa równoległe silniki
detekcji), który trzeba domknąć zanim projekt urośnie dalej.

---

## Bugi złapane i naprawione w trakcie review

**BUG-1 (krytyczny, naprawiony): `cmd_meta` wołało niezaimportowany moduł.**
`cli.py` importował `channels, detect, evaluate, fixture, roles` - bez `meta` i
bez `detect_bipartite`. Komenda `meta` (cały Sprint 4) wywalałaby się na
`NameError` przy pierwszym uruchomieniu. Fakt, że przeszła moje testy w sprincie,
znaczy tylko tyle, że testowałem funkcję `meta.detect_meta_clusters` bezpośrednio,
nie przez CLI. To jest dokładnie ta klasa błędu, którą łapie się tylko end-to-end.

**BUG-2 (poważny, naprawiony): `--engine` był ignorowany.** Dodałem flagę
`--engine {pairwise,bipartite}` z domyślnym `bipartite`, ale `cmd_detect` na
sztywno wołało `detect.detect_clusters` (pairwise, O(k^2)). Cała praca nad
efektywnym silnikiem bipartytowym - o który był explicit request - nie była
podpięta. Użytkownik dostawał legacy engine mimo domyślnej flagi. Naprawione:
`cmd_detect` rozgałęzia się na silnik i zapisuje wybór do `params.engine`.

Oba bugi to ten sam wzorzec: **kod jednostkowo działał, integracyjnie nie.**
Lekcja do procesu: każdy sprint musi kończyć się runem przez CLI wszystkich
komend, nie tylko testem funkcji rdzenia.

---

## Komponenty - opis krok po kroku

### `schema.py` (26 linii) - kontrakt danych

Definiuje `EVENT_SCHEMA` (pyarrow): jeden znormalizowany kształt eventu
(post_id, author, created_at, text, is_retweet, retweeted_*, domains,
media_phashes, lang, source). To jest **granica adaptera** - dowolny snapshot
Parquet zgodny z tym schematem jest wejściem, niezależnie czy to fixture czy
realny vendor. Ocena: czyste, minimalne, load-bearing. Bez zastrzeżeń.

### `fixture.py` (400 linii) - trzy syntetyczne światy + prawda podstawowa

Największy plik i słusznie - to substrat całej walidacji. Trzy generatory:

- `build_world(adversarial=False)` - naiwny świat: 12 amplifikatorów + origin +
  bridge + influencer, trzy czyste sygnatury (typosquat domain, co-retweet <=15s,
  reużyty phash) plus ścieżka laundering (bridge -> influencer -> organiczny zasięg).
- `build_world(adversarial=True)` - ten sam klaster pod adaptacją: rotacja domen,
  jitter czasowy, unikatowa treść, perturbacja phash. Świat, który realnie testuje
  wagi kanałów (naiwny testuje tylko czy infra wstrzyknięta czysto).
- `build_multi_origin_world()` - świat Sprintu 4: N źródeł seedujących tę samą
  narrację, każde z izolowanym podbotnetem. shared_source celowo pada (żaden
  amplifikator nie dzieli źródła z innym), koordynacja jest na poziomie origin.

Ocena: mocna strona projektu. Ground truth trzymany obok danych, prawda podstawowa
jawna. Dwa zastrzeżenia:
1. Duplikacja logiki zapisu: `write_fixture` i `write_multi_origin` mają
   identyczny wzorzec atomic-write (tmp + replace). Do wyniesienia w helper.
2. `build_world` jest gęsta (dwa tryby przez flagi wewnątrz jednej funkcji).
   `build_multi_origin_world` słusznie wydzielona osobno - ten sam ruch przydałby
   się dla trybu adversarial, gdyby doszedł trzeci wymiar wariacji.

### `channels.py` (227 linii) - LEGACY: pięć kanałów jako pary O(k^2)

Oryginalny rdzeń detekcji: pięć kanałów (infra_domain, content_phash,
content_neardup, temporal_coretweet, shared_source), każdy emituje krawędzie
konto-konto. Tu żyją `CHANNELS`, `CHANNEL_WEIGHTS` (przez detect), `_simhash64`.

**Status: częściowo legacy, ale wciąż load-bearing.** Domyślny silnik
(bipartite) go NIE używa do detekcji, ale:
- `_simhash64` z tego pliku jest importowany przez `bipartite` i `meta`
- `extract_all` jest wołane w `cmd_detect` do policzenia `edges_per_channel`
  (statystyka do raportu) NAWET przy engine=bipartite
- pairwise engine (`--engine pairwise`) wciąż go potrzebuje jako oracle regresji

Problem O(k^2): każdy token współdzielony przez k kont generuje k(k-1)/2 par.
Token w 500 kontach = 125k krawędzi. To jest wektor DoS na własny detektor
(przeciwnik wpuszcza popularny token, wysadza pamięć). Cap popularności to
tłumi, ale tnie legalną koordynację >25 kont. To był powód przepisania na bipartyt.

Ocena: kod poprawny i dobrze skomentowany (red-team noty w docstringach), ale
architektonicznie w zawieszeniu - ani w pełni żywy, ani martwy. Patrz Dług-1.

### `bipartite.py` (178 linii) - EFEKTYWNY rdzeń: rzadka macierz konto-token

Zastępuje materializację par rzadką macierzą incydencji B (konta x tokeny),
IDF-ważoną per token. Graf koordynacji to projekcja A = B·Bᵀ liczona jako rzadki
matmul - koszt skaluje się z nnz, nie z sum_t k_t^2. IDF żyje W macierzy, więc
popularne tokeny są tłumione ciągle, nie twardym capem (kampania 40 kont nie
znika, tylko dostaje niższą wagę). B zachowana, więc **wiadomo który token łączy
które konta** - struktura, którą płaski graf par gubił.

Pięć tokenizerów pod jeden mechanizm (`TOKENIZERS` dict): infra->domena,
phash->hash, shared_source->źródło, coretweet->(post, time_bucket),
neardup->band bucket SimHash. Dodanie kanału = zdefiniowanie tokenizacji, nie
napisanie kolejnej pętli O(k^2).

Ocena: to jest właściwa metoda i najlepszy pojedynczy moduł w projekcie. Dwa
niuanse do świadomości:
1. Tokenizacja coretweet/neardup zmieniła semantykę z parowej na bucketową. To
   nie jest bit-identyczne ze starym pairwise (stąd size=18 vs 19 na naiwnym
   świecie), ale recovery jest identyczny (F1=0.963, ten sam FP). Świadoma
   aproksymacja, nie regresja.
2. `project()` robi `A = B @ B.T` gęsto w pamięci wyniku, jeśli graf jest gęsty.
   Przy realnym feedzie z bardzo popularnym tokenem (mimo IDF) to wciąż może
   spuchnąć. Do rozważenia: przycinanie tokenów o skrajnej popularności PRZED
   projekcją (nie cap, ale próg sanity na k >> n).

### `detect.py` (202 linie) - scoring i wagi (współdzielone przez oba silniki)

Trzyma `CHANNEL_WEIGHTS` (shared_source=4.0 skalibrowane sweepem, infra=2.5,
content=2.0, temporal=1.0), `MASS_KNEE`, oraz pairwise `detect_clusters` (fuzja,
Leiden, scoring). Formuła: `score = density x corroboration x mass`, gdzie
corroboration = max(breadth, peak) - jeden odporny kanał sam unosi klaster
(naprawa defektu ze Sprintu 3, gdzie "nie ufaj jednemu kanałowi" karało jedyny
kanał, który przeżył adaptację).

Ocena: scoring jest przemyślany i każdy człon ma uzasadnienie red-team. Zastrzeżenie
architektoniczne: `detect_bipartite` importuje z `detect` stałe scoringu
(`CHANNEL_WEIGHTS`, `MASS_KNEE`) ORAZ duplikuje formułę scoringu w swoim ciele.
Formuła żyje w dwóch miejscach - jeśli zmienisz człon mass w jednym, drugi
zostanie stary. Patrz Dług-2.

### `detect_bipartite.py` (189 linii) - detekcja na rdzeniu bipartytowym

Fuzuje rzadkie projekcje per kanał, Leiden na zfuzowanym grafie, ten sam scoring
co detect. Zwraca `(clusters, graph, bips)` - trójkę (extra: bipartyty do
odzyskania linking-tokenów). `Cluster` ma dodatkowe pole `top_tokens`: dla każdego
kanału konkretne tokeny łączące klaster (która domena, które źródło) - dowód dla
L2 atrybucji, którego pairwise nie miał.

Ocena: dobry, ale to jest miejsce Długu-2 (zduplikowana formuła scoringu) i
Długu-1 (dwa silniki). `channel_stats` liczy strength/coverage przez slicing
rzadkiej macierzy - poprawne, ale przy dużych klastrach `R[members,:][:,members]`
materializuje podmacierz; do profilowania na realnej skali.

### `roles.py` (163 linie) - L3: role z kierunkowego grafu retweet-flow

Przypisuje role (origin / amplifier / bridge / reach_out) z KIERUNKU retweetów,
którego nieskierowany graf koordynacji nie ma. origin = sink narracji (wysokie
in, zero out). bridge = straddler (retweetuje wewnątrz klastra I retweetowany z
zewnątrz) - węzeł laundering, najważniejszy obiekt systemu. reach_out vs bridge
rozdzielone bilansem masy (in_external >= 4*out_cluster => target, nie bridge).

Ocena: analitycznie najciekawszy moduł, ale najsłabszy empirycznie - i to jest
uczciwie udokumentowane. Na naiwnym świecie trafia wszystkie trzy role; na
adwersarialnym degraduje (origin przestaje być sinkiem pod jitterem, bridge łapie
FP). To jest strukturalne: L3 stoi na tym samym retweet-flow, który przeciwnik
zaszumia. Zastrzeżenie: progi (origin_in_ratio=3.0, bridge mnożnik 4x) są
ustawione obserwacyjnie na fixture, nie skalibrowane sweepem jak wagi kanałów.
Ryzyko przeuczenia pod fixture - do walidacji na realnym zbiorze.

### `meta.py` (185 linii) - Sprint 4: meta-klaster origin-ów

Druga projekcja bipartytu, poziom wyżej: origin x narrative-bucket zamiast
konto x token. Gdy przeciwnik rozprasza źródła (zabijając shared_source),
origin-y same się koordynują wokół wspólnej narracji - a narracja jest payloadem,
którego nie da się rotować. Token = band bucket SimHash treści + miękkie
nakładające się okno czasowe (rozprzężone od treści po bugu granicy okna).

Ocena: dowodzi tezy (P=R=F1=1.0, zero wycieku szumu na multi-origin świecie).
Historia debugowania w sprincie jest pouczająca: pierwotnie token sprzęgał treść
i czas, przez co źródła w sąsiednich oknach nie kolidowały - ten sam błąd granicy
okna co w Sprincie 1. Zastrzeżenie: `mass = internal/(internal+5.0)` ma
zahardkodowany knee=5.0 różny od MASS_KNEE głównego scoringu - kolejna kopia stałej.

### `evaluate.py` (54 linie) - odzysk klastra vs prawda podstawowa

Best-matching cluster po Jaccard -> precision/recall/F1 na członkostwie kont.
Mierzy TYLKO koordynację, nie atrybucję (świadomie rozdzielone). Ocena: proste,
poprawne. Zastrzeżenie: importuje `Cluster` z `detect` (pairwise), ale dostaje
też bipartite Cluster - działa bo duck typing (`.accounts`), ale type hint kłamie.

### `cli.py` (220 linii) - orkiestracja

Trzy komendy: fixture (+adversarial, +multi-origin), detect (+engine), meta.
Po naprawie bugów podpina oba silniki i wszystkie światy. Ocena: po naprawie
działa, ale to tu żyły oba bugi integracyjne - najmniej przetestowany plik
względem jego wagi. Potrzebuje smoke-testu w repo (patrz Rekomendacje).

---

## Długi architektoniczne (uszeregowane)

**Dług-1 (największy): dwa równoległe silniki detekcji.** `detect.py` (pairwise)
i `detect_bipartite.py` (bipartyt) robią to samo dwoma sposobami. Bipartyt jest
domyślny i lepszy; pairwise przetrwał jako oracle regresji. To jest OK jako stan
przejściowy, ale nie jako stan docelowy - dwie ścieżki znaczą podwójne utrzymanie
i ryzyko rozjazdu. Decyzja do podjęcia: albo pairwise zostaje jawnie tylko jako
test-oracle (przenieś do tests/, nie do głównego pakietu), albo go usuwasz i
ufasz bipartytowi. Nie zostawiaj obu w pakiecie jako równorzędnych.

**Dług-2: formuła scoringu i stałe zduplikowane.** `density x corroboration x mass`
żyje w `detect.py` I w `detect_bipartite.py`. `MASS_KNEE` importowane, ale knee=5.0
w `meta.py` zahardkodowane osobno. Jedna zmiana scoringu wymaga edycji w 2-3
miejscach. Remediacja: wynieś scoring do `scoring.py` (jedna funkcja
`score_cluster(strength, coverage, internal_edges)`), oba silniki i meta wołają
ją. To jest tania zmiana o dużym zwrocie.

**Dług-3: `channels.py` w zawieszeniu.** Ani żywy (engine domyślny nie używa go
do detekcji), ani martwy (`_simhash64`, `extract_all` dla statystyk, pairwise
oracle). `_simhash64` powinien mieszkać w `bipartite` albo w osobnym `text.py`,
skoro to on jest teraz rdzeniem. Domknięcie Długu-1 rozwiązuje większość tego.

---

## Rekomendacje (kolejność)

1. **Smoke-test w repo** (`tests/test_smoke.py`): run wszystkich trzech komend
   przez CLI na wszystkich światach, assert na recovery. Oba złapane bugi
   przeszłyby ten test od razu. Najwyższy priorytet - to jest luka procesu, nie
   kodu.
2. **Wynieś scoring do `scoring.py`** (Dług-2). Tania, wysoki zwrot.
3. **Rozstrzygnij dwa silniki** (Dług-1): pairwise do tests/ jako oracle albo
   usuń. Potem `_simhash64` do właściwego domu (Dług-3).
4. **Kalibracja progów ról sweepem** (roles.py) - jak zrobiłeś dla wag kanałów,
   zamiast wartości obserwacyjnych z fixture.
5. **Sanity-próg popularności tokenu przed projekcją** (bipartite.py) - ochrona
   pamięci na realnym feedzie, gdzie IDF sam nie wystarczy przy k >> n.

## Co jest mocne (nie tylko krytyka)

- Walidacja względem jawnej prawdy podstawowej na trzech światach o rosnącej
  trudności - to jest rzadko robione dobrze i tu jest.
- Adwersarialny fixture jako pierwszoklasowy obywatel, nie dopisek - system jest
  testowany przeciw adaptacji, nie tylko przeciw czystemu sygnałowi.
- Provenance measured/inference konsekwentne w raportach i docstringach.
- Rozdzielenie koordynacji (tania, pewna) od atrybucji (droga, human-in-the-loop)
  trzymane dyscyplinarnie - L2 nigdy nie jest automatyczne.
- Bipartyt jako jeden mechanizm dla pięciu kanałów + meta-klastra to realna
  elegancja architektoniczna, nie tylko optymalizacja.
