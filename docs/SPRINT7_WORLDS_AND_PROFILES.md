# Sprint 7 - trzy kroki naraz: wielonarracyjność, profile wag, Doppelganger

Trzy naturalne następstwa Sprintu 6, zrealizowane razem, bo się zazębiają: fixture
wielonarracyjny ujawnia, po co profile wag, a Doppelganger dowodzi, że profil
dostępności kanałów jest własnością źródła, nie systemu.

---

## Krok 1: fixture wielonarracyjny - potwierdzenie

Sprint 6 na realnych danych IRA pokazał, że jeden atrybuowany aktor to NIE jeden
klaster - to kilka podoperacji o różnych narracjach (LeftTroll/RightTroll/
NonEnglish/HashtagGamer). Zbudowałem to jako kontrolowany fixture: jeden operator,
N równoległych narracji, każda z własnym podbotnetem, bańką hashtagów i domeną
frontową; podbotnety łączy tylko słaba wspólna infrastruktura back-endu operatora.

Prawda podstawowa zapisuje OBIE warstwy: podklastry per narracja (co detektor ma
odzyskać) i pełny zbiór aktora (co połączyłaby atrybucja - robiona osobno przez
człowieka). To pozwala mierzyć WŁAŚCIWĄ metrykę: czystość wewnątrzklastrową per
narracja, nie recall względem monolitu.

[zmierzone] Detektor rozdziela 3 narracje na 3 czyste podklastry (czystość 1.00
każdy), organiczny szum osobno. Dokładnie zachowanie, którego nauczył się na IRA,
teraz odtworzone w syntetyku z prawdą podstawową.

Poboczne znalezisko: klaster organiczny (30 kont) trzymał się na współdzielonych
organicznych hashtagach - ale jego score był 28x niższy niż narracyjnych, więc
triage go odfiltruje. To NIE fałszywy pozytyw, tylko słaby klaster. Ale ujawniło
ryzyko: na źródle, gdzie hashtag jest dominującym żywym kanałem, organiczne
hashtagi mogą generować klastry-śmieci. To jest argument za krokiem 2.

## Krok 2: profile wag per źródło - hipoteza OBALONA, potem naprawiona

Sprint 6: różne źródła mają różne żywe kanały (pełne API vs publiczny dump).
Dodałem `WEIGHT_PROFILES` (`full_api`, `public_dump`) i wpiąłem `--profile` w
detekcję (fuzja + scoring).

**Pierwsza wersja profilu była błędna i dane to pokazały.** Rozumowałem:
"na publicznym dumpie hashtag jest organiczno-szumny, więc obniż jego wagę (2.0->1.5)
i podnieś knee (20->35), żeby stłumić słabe klastry hashtagowe". [zmierzone] Na
realnych IRA to POGORSZYŁO wynik: czystość 0.82 -> 0.79, zgubiony czysty klaster
HashtagGamer.

**Dlaczego:** HashtagGamer to podoperacja DEFINIOWANA przez hashtagi. Kara za
hashtag uderzyła w prawdziwy sygnał, nie w szum. `content_neardup` promowany do
3.0 nie skompensował, bo to grupa hashtagowa, nie duplikatów tekstu.

[wniosek] To dokładnie ten sam błąd, który projekt złapał już trzy razy: **wagi
zbudowane z rozumowania o threat modelu, nie z pomiaru na danych, powtarzają błąd,
który miały naprawić.** Naprawa: `public_dump` koryguje teraz TYLKO dowodliwie
martwy kanał (`shared_source`, którego strukturę retweetu eksport usuwa) i poza
tym śledzi `full_api`. Hashtag NIE jest karany, bo bywa sygnałem definiującym.
Knee równy full_api. [zmierzone] Po naprawie: 0.82 = 0.82, profil nie psuje nic,
czego nie musi.

Właściwy status kroku 2: profile to **rusztowanie na przyszłe KALIBROWANE wagi**,
nie gotowe strojenie. Różnica full_api/public_dump ujawni się dopiero na zbiorze,
gdzie shared_source jest częściowo żywy i wprowadzałby szum - czego IRA nie testuje.
Świadomie NIE stroję wag pod threat model; czekają na sweep na realnym zbiorze
z żywym shared_source.

## Krok 3: Doppelganger - inny threat model, odwrócony profil kanałów

[projekt/syntetyk] WAŻNE: nie mam dostępu do realnych IOC Doppelgangera z tego
środowiska (listy domen Qurium/EU DisinfoLab nie są w dozwolonych domenach sieci).
Zbudowałem REALISTYCZNY fixture z PUBLICZNIE UDOKUMENTOWANYCH TTP operacji
(typosquat domeny "news" klonujące realne outlety, współdzielony back-end,
recykling assetów), NIE z realnych wskaźników. Fixture sam się oznacza jako
syntetyk (`provenance` w prawdzie podstawowej), żeby nikt nie wziął jego domen
za realne IOC.

Doppelganger różni się od IRA threat modelem: jest INFRASTRUKTURALNY (fałszywe
domeny "news", nie kampanie hashtagowe) i recyklinguje assety (te same obrazy
artykułów w wielu fałszywych outletach).

[zmierzone] Ten sam detektor, bez zmian w kodzie, odwrócił profil kanałów:

| kanał | IRA (public dump) | Doppelganger |
|---|---|---|
| content_hashtag | dominujący | **0** |
| infra_domain | ~martwy (2) | **106, dominujący** |
| content_phash | 0 | **100, żywy** |

Odzysk na Doppelgangerze: F1=0.97 (P=0.94, R=1.00) na infra+phash. Klaster łapie
15 amplifikatorów + outlet, jeden FP (bridge - semi-skoordynowany, poprawnie).

[wniosek] To dowodzi dwóch rzeczy naraz: (1) architektura kanałów generalizuje na
inny threat model bez zmian w kodzie; (2) profil dostępności kanałów jest
własnością ŹRÓDŁA/OPERACJI, nie systemu - co jest całym uzasadnieniem kroku 2.

---

## Stan i ograniczenia

- 26 testów (dodane 6), wszystkie syntetyczne, bez sieci. Testy profilu i
  Doppelgangera zweryfikowane mutacyjnie.
- Doppelganger to syntetyk z TTP, nie realne dane. Realna walidacja wymaga listy
  domen z Qurium/EU DisinfoLab - poza zasięgiem sieci tego środowiska.
- Profile wag są rusztowaniem, nie kalibracją. `public_dump` różni się od
  `full_api` tylko na martwym kanale; realne strojenie czeka na zbiór z żywym
  shared_source i sweep.
- Metryka wielonarracyjna (czystość podklastra) zależy od account_category jako
  proxy prawdy podoperacji na IRA - to przybliżenie (kategorie Clemson to etykiety,
  nie granice koordynacji).

## Metawniosek

Krok 2 to czwarty raz, gdy pomiar obalił założenie zbudowane z rozumowania.
Wcześniej: adwersarialny fixture ("infra trzyma najdłużej"), mutacja (mój
tautologiczny test), realne dane (hierarchia kanałów + metryka odzysku). Teraz:
profil public_dump zbudowany z threat modelu pogorszył wynik, bo ukarał sygnał,
który wziąłem za szum. Reguła jest już nie hipotezą tylko wzorcem: **każda waga,
próg czy profil zbudowany z rozumowania, nie z pomiaru, jest podejrzany do czasu
sweepu na danych, których nie kontrolujesz.**
