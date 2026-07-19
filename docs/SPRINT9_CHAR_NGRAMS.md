# Sprint 9 - char-n-gramy SimHash: wynik negatywny, ale wartościowy

Sprint z backlogu (STATUS.md, pozycja odblokowana). Cel: char-n-gramy dla kanału
near-dup, żeby łapać parafrazy na poziomie słów i krótkie teksty, które word-3-
gramy przegapiają. **Wynik: char-gramy są mechanicznie poprawne, ale NIE poprawiają
odzysku na zmierzonych danych. Zostają jako opcja, nie stają się domyślne.**

To piąte obalenie oczekiwania przez pomiar w tym projekcie i najczystszy przykład
dyscypliny: feature, który wyglądał na oczywistą poprawę i był mechanicznie
poprawny, okazał się bezwartościowy (a minimalnie szkodliwy) na danych, których
nie kontroluję.

## Co zmierzone - słabość jest realna

[zmierzone] Word-3-gramy przegapiają WSZYSTKIE parafrazy słowne. Zmiana jednego
słowa daje 12-25 bitów różnicy Hamminga (próg ~6). Na mechanizmie LSH band
(tym, czego faktycznie używa bipartyt): word-gramy dzielą band na 0/5 par
parafraz, char-gramy na 2/5, przy 0 fałszywych połączeń na kontroli. Char jest
tu ściśle bezpieczniejszy (zero FP) i ściśle czulszy na parafrazy.

[zmierzone] Na świecie adwersarialnym char daje 2× więcej współdzielonych
kubełków near-dup (53 vs 27) - bo świat adwersarialny celowo używa unikalnego
tekstu, dokładnie tego, co char łapie.

[zmierzone] Ale krótkich tekstów jest mało: tylko 2% tweetów IRA ma <3 słowa
(zero word-gramów). 61% ma 11+ słów. Słabość "krótki tekst" jest realna, ale
marginalna. Prawdziwa słabość to parafraza, nie długość.

## Co zmierzone - zysk NIE materializuje się na odzysku

[zmierzone] Świat adwersarialny, pełna detekcja: word F1=0.923, char F1=0.923.
**Identyczne.** Char daje 2× kubełków, ale odzysk się nie zmienia - dodatkowe
połączenia trafiają w konta i tak złapane przez inne kanały (infra, shared_source).

[zmierzone] Realne IRA (public_dump, gdzie near-dup jest kluczowy bo infra/shared
martwe): word 22 kont / czystość 0.818, char 21 kont / czystość 0.810.
**Char nieznacznie GORZEJ.**

[wniosek] Wielokanałowa architektura jest odporna: słabość jednego kanału jest
maskowana przez inne. Near-dup nie jest wąskim gardłem ani na świecie
adwersarialnym (infra/shared trzymają), ani na IRA (hashtagi trzymają). Char-gramy
naprawiają kanał, który nie decydował o wyniku. A na IRA realny sygnał koordynacji
to hashtagi i konkretne linki, nie subtelne parafrazy, których w zbiorze jest mało.

## Decyzja

Char-gramy **zostają w kodzie jako opcja** (`mode='char'` w `_tok_neardup` i
`simhash64`), bo są poprawne i mogą pomóc na zbiorze z realnymi parafrazami
(np. Doppelganger, gdzie tekst jest recyklingowany między fałszywymi outletami).
**NIE stają się domyślne** - domyślny pozostaje word, więc istniejące zachowanie,
oracle i fixtury są nietknięte.

To rusztowanie, nie kalibracja: próg rozdzielający parafrazy od niepowiązanych
(~21 bitów na char) był dobrany na 11-elementowym ręcznym zbiorze przykładów,
które sam napisałem. Marża jest cienka (21 vs 22, jeden bit). Nie kalibruję tego
na danych, których nie kontroluję - i właśnie dlatego nie robię z tego domyślnego.

## Dlaczego wynik negatywny jest wartościowy

Gdybym wdrożył char jako domyślny na podstawie testów jednostkowych (gdzie łapie
parafrazy i ma zero FP), pogorszyłbym system na realnych danych. Pomiar na pełnym
zbiorze zapobiegł złej zmianie. To jest cała wartość dyscypliny "sprawdź na danych,
których nie kontrolujesz" - czasem odpowiedź brzmi "nie rób tego domyślnym", i to
jest tak samo wartościowe jak feature, który działa.

## Stan

- 29 testów zielonych (dodane 5). Test różnicy char/word zweryfikowany mutacyjnie.
- Testy asertują właściwości MECHANICZNE (char łapie parafrazy, nie łączy
  niepowiązanych, obsługuje krótki tekst, domyślny to word) - NIE asertują zysku
  odzysku, którego pomiar nie pokazał. Test nie może kłamać o wyniku.

## Metawniosek

Pięć obaleń oczekiwania przez pomiar: adwersarialny fixture, mutacja testu, realne
dane (hierarchia + metryka), profil public_dump, teraz char-gramy. Wzorzec jest
niepodważalny: **poprawność mechaniczna feature'a nie implikuje jego wartości -
tylko pomiar na niekontrolowanych danych to rozstrzyga, i czasem rozstrzyga na
"nie".**
