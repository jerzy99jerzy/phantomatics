# Sprint 8 - domknięcie Długu-1: jeden silnik, pairwise jako oracle

Sprint porządkowy, bez nowej funkcjonalności. Domyka najstarszy otwarty dług z
code review (Sprint 5), który przez trzy sprinty czekał na decyzję: dwa
równoległe silniki detekcji (`detect.py` pairwise + `detect_bipartite.py`).

## Decyzja

Review dawał wybór: pairwise do `tests/` jako oracle albo usunąć. Mapa zależności
rozstrzygnęła to za mnie - **nie dało się usunąć pairwise czysto**, bo
`channels.py` był load-bearing niezależnie: `_simhash64` importowały z niego
bipartyt i meta, a `CHANNELS` szło do wielu miejsc. "Usuń pairwise" wyrwałoby
fundament pod bipartytem.

Więc decyzja: **pairwise zostaje jako oracle poprawności, ale przechodzi z roli
równorzędnego silnika produkcyjnego do roli wyłącznie testowej.**

## Co zrobione

1. **`text.py`** - wyodrębnione `simhash64` / `hamming` z channels. Bipartyt i
   meta importują teraz z neutralnego modułu, nie z legacy. Usunięcie pairwise w
   przyszłości nie może już zepsuć prymitywów, od których zależy reszta.
   (Domyka też Dług-3 z review: `_simhash64` w zawieszeniu.)

2. **`CHANNELS` wyprowadzone z `CHANNEL_WEIGHTS`** w scoring.py. Lista kanałów to
   teraz klucze wag - "kanał bez wagi" jest strukturalnie niemożliwy, nie coś, co
   test łapie po fakcie. Jedno źródło prawdy o kanałach.

3. **`--engine` usunięty z CLI.** Bipartyt jest jedynym silnikiem produkcyjnym.
   Statystyka kanałów w raporcie idzie teraz z macierzy bipartytu (nnz), a nie z
   osobnego przebiegu pairwise - cmd_detect nie woła już `channels.extract_all`
   wcale. Stara flaga daje czysty błąd argparse, nie crash.

4. **Oracle jako biblioteka, nie CLI.** Test równoważności (`test_engines_agree_
   as_a_library_oracle`) woła pairwise bezpośrednio przez import i porównuje
   top-ranked klaster z bipartytem. Pairwise żyje jako biblioteka dla testu, nie
   jako komenda użytkownika. Zweryfikowane mutacyjnie: zepsucie rankingu bipartytu
   wywala oracle.

## Stan

- 24 testy zielone (było 26; netto -2: usunięte 3 testy CLI-engine, dodane 2
  oracle/detect - bo flaga zniknęła z interfejsu).
- Recovery bez zmian: F1=0.963 naiwny, profile wpięte, realny pipeline działa.
- Graf zależności: brak cyklu, bipartyt/meta odplątane od legacy channels dla
  prymitywów.

## Co zostaje z długu (świadomie)

- `detect.py` + pairwise-specyficzne części `channels.py` (`extract_all`,
  `*_edges`) zostają jako oracle. To NIE jest martwy kod - to sprawdzalny drugi
  sposób liczenia tego samego, uruchamiany w teście przy każdym CI. Gdyby kiedyś
  bipartyt się zepsuł subtelnie, oracle to złapie.
- Profile wag (`public_dump`) wciąż są rusztowaniem, nie kalibracją - czekają na
  zbiór z żywym shared_source i sweep. To dług merytoryczny, nie architektoniczny;
  osobna sprawa od Długu-1.

## Metawniosek

Dług, który przez trzy sprinty wyglądał na "usuń albo zostaw", okazał się trzecią
opcją, której review nie przewidział: **zredukuj rolę, nie byt.** Pairwise nie
jest ani produkcyjnym silnikiem (usunięty z CLI), ani martwym kodem (żywy oracle
w CI). Mapa zależności - nie preferencja - wskazała, że czyste usunięcie było
niemożliwe, a wyodrębnienie prymitywów było warunkiem, żeby w ogóle rozważać
usunięcie kiedykolwiek.
