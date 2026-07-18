# Sprint 5 - spłata długu z code review

Sprint bez nowej funkcjonalności. Cel: zamknąć rekomendacje z `CODE_REVIEW.md`
w kolejności, jaką sam sobie wystawiłem. Dwie rzeczy wyszły przy okazji i są
ważniejsze niż plan.

---

## Rekomendacja #1: smoke-test przez CLI - ZROBIONE

`tests/test_smoke.py`, 16 testów. Kluczowa decyzja: **subprocess, nie import**.
Wszystkie trzy bugi, które ten projekt wypuścił, były integracyjne - wywołania
jednostkowe ich nie widziały:

- BUG-1: `cmd_meta` wołało niezaimportowany moduł → NameError przy pierwszym
  runie CLI, podczas gdy `meta.detect_meta_clusters()` testowało się dobrze.
- BUG-2: `--engine` parsowany, ale ignorowany; `cmd_detect` na sztywno brało
  silnik parowy, podczas gdy oba silniki działały wołane wprost.
- BUG-3: CLI drukowało `cluster_id` z Leiden jako etykietę rankingu, więc "#0"
  znaczyło różne klastry w różnych silnikach.

Reguła, która z tego wynika: **jeśli użytkownik może to uruchomić, test musi to
uruchomić tak samo.**

### Weryfikacja mutacyjna - i defekt w moim własnym teście

Testy zweryfikowane przez celowe przywrócenie każdego buga. To ujawniło, że
**pierwsza wersja testu na BUG-2 była tautologiczna**: sprawdzała
`params.engine == requested`, a to pole jest echem z argparse, zapisywanym
niezależnie od tego, który kod się wykonał. Mutacja (wyłączenie gałęzi silnika)
zostawiła zestaw zielony - test niczego nie walidował.

Naprawa: `test_engine_flag_actually_routes` żąda, żeby flaga **zmieniała
zachowanie** (silniki dają mierzalnie różne `density`), nie żeby wracała w
raporcie. Po naprawie mutacja pada poprawnie.

[wniosek] Test, który przechodzi, a niczego nie łapie, jest gorszy niż brak
testu - daje fałszywe poczucie pokrycia. Mutacja jest jedynym tanim sposobem,
żeby to wykryć.

## Rekomendacja #2: scoring w jednym domu (Dług-2) - ZROBIONE

`scoring.py`. Formuła `density x corroboration x mass` istniała **dwa razy**
(detect.py, detect_bipartite.py), a `MASS_KNEE` w **trzech** wersjach: 20.0 w
głównym scorerze, zahardkodowane 5.0 w `meta.py`. Zmiana modelu wymagała edycji
w 2-3 miejscach i nadziei, że żadnego nie pominięto.

Teraz: jedna funkcja `score_cluster`, trzy moduły ją importują. Rozjazd jest
strukturalnie niemożliwy. Rozbieżność knee dla meta-warstwy (`META_MASS_KNEE=5.0`)
jest **zamierzona i nazwana** - skoordynowane zbiory źródeł są z natury małe
(5-10), knee=20 tłumiłby każdy legalny meta-klaster do zera - ale teraz widać ją
w jednym miejscu zamiast jako magiczną liczbę zakopaną w meta.py.

Strażnik: `test_scoring_has_exactly_one_home` skanuje pakiet i pada, jeśli
formuła ucieknie ze `scoring.py`. Zweryfikowany mutacyjnie.

## Rekomendacja #4: kalibracja progów ról sweepem - ZROBIONE, dwa defekty

`tools/sweep_roles.py`. Wagi kanałów były kalibrowane sweepem (shared_source=4.0
to punkt przegięcia, nie przeczucie); progi ról **nie były** - ustawione na oko
na fixture. Ta niespójność metodologiczna była oflagowana w review jako ryzyko
przeuczenia. Sweep nie potwierdził progów - **wywrócił je**.

### Defekt 1: `origin_in_ratio` był parametrem martwym

Sweep pokazał identyczny wynik dla **każdej** wartości 1.0-8.0. Przyczyna:
warunek brzmiał `total_in >= ratio * max(1, oc) AND oc == 0`. Skoro `oc == 0`,
to `max(1,0) = 1`, więc test redukował się do `49 >= ratio` (origin miał
in_cluster=49). Parametr musiałby przekroczyć 49, żeby cokolwiek zmienić.

[zmierzone] Prawdziwym dyskryminatorem było `oc == 0`. `origin_in_ratio` wyglądał
na strojony próg, a był dekoracją.

### Defekt 2: `oc == 0` było ostrzem noża ukrytym za martwym parametrem

Wstrzyknięcie originowi **jednego** retweetu wewnątrz klastra flipowało rolę z
`origin` na `amplifier` - system gubił seedera całkowicie. Na realnym feedzie
źródła narracji rutynowo podbijają własne amplifikatory (cross-promocja, farming
zasięgu), więc ten warunek padałby bez przerwy.

### Naprawa

Origin to teraz **test proporcji**, którym `origin_in_ratio` faktycznie rządzi:
`in_cluster >= 2 AND total_in >= ratio * out_cluster`. Degraduje łagodnie zamiast
pękać.

[zmierzone] Re-sweep po naprawie - plateau przy rosnącej autopromocji origina:

```
 rt_origina |  1.0   2.0   3.0   5.0  10.0     <- origin_in_ratio
          0 |  OK    OK    OK    OK    OK
          3 |  OK    OK    OK    OK    OK
          5 |  OK    OK    OK    OK    --
          6 |  OK    OK    OK    OK    --
```

`origin_in_ratio=3.0` siedzi w środku szerokiego plateau [1.0, 5.0] i toleruje
do 6 własnych retweetów. Ratio 10.0 pęka przy 5 - poprawnie, żąda
dziesięciokrotnej przewagi. To jest kalibracja; poprzednio była dekoracja.

Regresja zabezpieczona dwoma testami: `test_origin_survives_self_promotion`
(kruchość) i `test_origin_ratio_is_a_live_parameter` (martwy parametr).

### Znalezisko poboczne: `bridge_min_external_out` JEST ostrzem noża

Sweep pokazał, że tylko wartość 1 wykrywa bridge; 2 i 3 go gubią. Przyczyna:
prawdziwy bridge ma `in_external=1` (retweetuje go tylko influencer). To jest
[wniosek] artefakt fixture - realny bridge miałby więcej zewnętrznych odbiorców -
ale oznacza, że **próg jest niekalibrowalny na obecnym syntetyku**. Zostawiam
1 z jawną notą: to wartość minimalna z definicji (straddler musi mieć co
najmniej jednego zewnętrznego odbiorcę), a nie strojony próg. Realna kalibracja
wymaga feedu, gdzie bridge ma rozkład zasięgu, nie pojedynczy retweet.

---

## Czego NIE zrobiłem i dlaczego

**Dług-1 (dwa równoległe silniki) - zostawiony do decyzji.** Review mówił:
albo pairwise do `tests/` jako oracle, albo usunąć. Nie zrobiłem tego
jednostronnie, bo usunięcie `--engine pairwise` zmienia interfejs użytkownika, a
pairwise ma realną wartość jako oracle regresji dowodzący poprawności bipartytu
(`test_engines_agree_on_top_ranked_cluster`). To decyzja właściciela projektu,
nie sprzątanie.

**Rekomendacja #5 (próg sanity popularności tokenu przed projekcją)** - nie
tknięta. Ochrona pamięci na realnym feedzie, gdzie IDF sam nie wystarczy przy
k >> n. Nie da się jej sensownie skalibrować na syntetyku o 50 kontach.

---

## Stan zestawu testów

16 testów, wszystkie przez CLI tam, gdzie użytkownik ich dotyka. Pokrycie klas
błędów, nie linii:

- integracja: każda komenda musi się uruchomić (BUG-1, BUG-2)
- kontrakty recovery: progi jako **podłogi**, nie cele - ustawione poniżej
  zmierzonych wartości, żeby uczciwe drobne zmiany nie wywalały builda, ale
  realna regresja tak
- równoważność silników: decyzje muszą być niezależne od silnika (BUG-3);
  bit-identyczność szumu jawnie NIE wymagana
- determinizm: ten sam wejściowy snapshot + seed = ta sama odpowiedź
- provenance: raport nigdy nie twierdzi atrybucji - invariant o wadze prawnej,
  więc egzekwowany testem, nie dyscypliną
- strażnicy długu: scoring nie ucieka ze scoring.py, kanały spójne z wagami
- kruchość ról: origin przeżywa autopromocję, ratio faktycznie bije

## Metawniosek

Sweep progów ról miał być rutynowym domknięciem rekomendacji. Ujawnił parametr,
który udawał kalibrację, i ostrze noża, które ten parametr maskował - oba
niewidoczne na fixture, oba fatalne na realnym feedzie. To trzeci raz w tym
projekcie, gdy **systematyczne sprawdzenie znalazło coś, czego obserwacja nie
mogła**: adwersarialny fixture obalił "infra trzyma najdłużej", mutacja obaliła
mój własny test, sweep obalił progi ról. Wzorzec jest na tyle konsekwentny, że
warto go traktować jako regułę: **jeśli parametr nie był sweepowany, załóż, że
nie wiesz, co robi.**
