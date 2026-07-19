# Status projektu

Mapa stanu, nie prognoza. "Ile zostało sprintów" to pytanie z aspiracji, nie z
pomiaru - ten projekt nie ma zdefiniowanego końca, bo to otwarte narzędzie
badawcze. Poniżej to, co jest zamknięte i co realnie otwarte, wyciągnięte z
dokumentów sprintów.

## Zamknięte (8 sprintów, wersja 0.8.0)

| obszar | stan |
|---|---|
| Detekcja koordynacji | 6 kanałów, rdzeń bipartytowy (sparse account×token, A = B·Bᵀ) |
| Role L3 | origin / amplifier / bridge / target z przepływu retweetów |
| Meta-klaster | koordynacja na poziomie źródeł (obejście source-distribution) |
| Realne dane IRA | adapter FiveThirtyEight, walidacja odzysku |
| Światy testowe | naiwny, adwersarialny, multi-origin, multi-narrative, Doppelganger |
| Profile wag | full_api / public_dump (rusztowanie, nie kalibracja) |
| Konsolidacja silników | bipartyt jedyny, pairwise jako oracle (Dług-1/2/3 domknięte) |
| Publikacja | GitHub publiczne, Apache-2.0, CI na 3.11/3.12 |

## Otwarte - merytoryczne, nie architektoniczne

| pozycja | status | blokada |
|---|---|---|
| Kalibracja wag profilu | [rusztowanie] | zbiór z żywym shared_source |
| Realne dane Doppelganger | [projekt/syntetyk] | dostęp do listy domen (Qurium/EU DisinfoLab) |
| Char-n-gramy SimHash | [otwarte] | brak - do zrobienia |
| Próg popularności tokenu | [otwarte] | nieskalibrowalny na 50-kontowym syntetyku |

Dwie pierwsze są zablokowane na **dostępie do danych**, nie na pracy. Reszta to
ulepszenia bez wymuszonego końca.

## Poza obecnym zakresem (warstwy z designu, świadomie niezbudowane)

- **L2 atrybucja** - świadomie human-in-the-loop, nigdy automatyczna. To nie dług,
  to decyzja projektowa (granica koordynacja≠atrybucja).
- **L4 wczesne ostrzeganie** - nowcasting trajektorii narracji. Warstwa z designu,
  niezbudowana; wymaga strumienia czasowego, nie snapshotu.

## Dlaczego nie ma liczby sprintów

MVP jest osiągnięty (narzędzie wykrywa koordynację, waliduje się na realnych
danych, jest opublikowane). Badawcze dopracowanie nie ma naturalnego domknięcia -
"gotowość" zależy od tego, gdzie postawi się linię. Backlog to nie kolejka do
wyczerpania: dwie pozycje czekają na dane spoza zasięgu, reszta to opcjonalne
ulepszenia. Kolejny sprint wybiera się z tego, co odblokowane i mierzalne, nie z
odgórnego planu.
