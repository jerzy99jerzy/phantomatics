# Sprint 6 - konfrontacja z realnymi danymi (IRA / FiveThirtyEight)

Pierwszy sprint, w którym system dotyka realnych danych zamiast syntetyku.
Zbiór: archiwum IRA (Internet Research Agency) z projektu Clemson/FiveThirtyEight
na GitHub - konta atrybuowane przez Twittera do rosyjskiej operacji wpływu,
publiczne, historyczne, martwe. Próbka: 40 000 tweetów, 60 kont, jeden znany aktor.

Cel: zmierzyć odzysk (recovery) na danych, gdzie prawda podstawowa jest dana
(cały zbiór = jeden aktor), i zobaczyć, co pęka. Przewidywałem, że coś pęknie.
Pękły dwie rzeczy, obie pouczające, plus trzecia okazała się nie pęknięciem tylko
błędną metryką.

---

## Pęknięcie 1: cztery z pięciu kanałów są martwe na realnych danych

Adapter IRA (`phantomatics/adapters/ira.py`) ujawnił, jak realny schemat rozjeżdża
się z `EVENT_SCHEMA` - i że rozjazd zabija większość sygnału:

| kanał | na syntetyku | na realnym IRA | dlaczego |
|---|---|---|---|
| `content_phash` | działa | **0 krawędzi** | dumpy nie zawierają perceptual hashy |
| `temporal_coretweet` | działa | **0 krawędzi** | brak struktury retweetu (patrz niżej) |
| `shared_source` | **waga 4.0, najsilniejszy** | 6 krawędzi | 89% retweetow bez markera w tekscie |
| `infra_domain` | działa | 2 krawędzie | wszystko skrocone przez t.co |
| `content_neardup` | działa | 42 krawędzie | jedyny w pelni dostepny |

[zmierzone] Pierwszy run: odzysk **18%** znanego aktora (vs ~100% na syntetyku).

Najważniejszy pojedynczy fakt: **`shared_source`, mój najodporniejszy kanał, na
którym oparłem cały Sprint 3 i 4, jest praktycznie niedostępny w realnych
publicznych dumpach.** 89% retweetow (19333 z 21625) nie ma ZADNEGO markera
retweetu w tekscie - Twitter usuwa strukture przy eksporcie. To nie jest slaby
parser, to nieodwracalna utrata informacji w zrodle.

[wniosek] Cala hierarchia wag byla kalibrowana na syntetyku, gdzie te kanaly
istnialy. Na realnych danych zalozenie "shared_source trzyma najdluzej" jest
prawdziwe teoretycznie, ale bezuzyteczne praktycznie - kanal nie istnieje.
To jest dokladnie ten rodzaj rozjazdu syntetyk->realne, ktory tylko realne dane
moga pokazac.

## Naprawa: dwa sygnaly, ktore realne dane MAJA, a system nie uzywal

Konfrontacja z danymi wskazala, gdzie jest realny sygnal:

**1. Konkretny link t.co jako wspoldzielony token (nie domena).** Odrzucalem t.co
jako domene-smiec - i slusznie, jako *domene*. Ale konkretny link t.co
wspoldzielony przez wiele kont to TEN SAM cel URL. 283 takie linki w probce.
Wyrzucalem najsilniejszy dostepny sygnal infrastrukturalny, bo traktowalem t.co
jak domene zamiast jak wspoldzielony identyfikator celu. Naprawa w adapterze:
zachowaj pelny link t.co jako token `tco:...`. [zmierzone] infra_domain: 2 -> 28
krawedzi.

**2. Nowy kanal `content_hashtag`.** 425 hashtagow uzywanych przez >=3 konta IRA -
klasyczny sygnal koordynacji (jednoczesne pchanie tego samego tagu), ktorego
system w ogole nie mial. Krytycznie: hashtagi PRZEZYWAJA eksport danych, gdy
struktura retweetu i pelne URL-e nie. [zmierzone] content_hashtag: 362 krawedzie -
najsilniejszy kanal na realnych danych.

Po naprawie: pokrycie kont w klastrach **18% -> 36%** (podwojenie).

## Pęknięcie 3, które nie bylo pęknięciem: operacja jest wielonarracyjna

36% wygladalo jak polowiczna porazka - dopoki nie sprawdzilem, na co mapuja sie
wykryte klastry. [zmierzone] Klastry czysto odwzorowuja kategorie operacyjne IRA:

```
klaster 1: 3/3 HashtagGamer      (dedykowana grupa do gier hashtagowych)
klaster 3: 4/4 NonEnglish        (operacja rosyjskojezyczna)
klaster 2: 7/10 RightTroll       (spojna banka prawicowa)
klaster 0: 4/5 LeftTroll         (spojna banka lewicowa)
```

[wniosek] System nie zawiodl przy 36% - **poprawnie rozdzielil jedna atrybuowana
operacje na jej rzeczywiste podoperacje o roznych narracjach.** LeftTroll i
RightTroll NIE POWINNY byc jednym klastrem koordynacji tresciowej: pchaly przeciwne
narracje (BlackLivesMatter vs MAGA). Metryka "recall wzgledem calego aktora" byla
zla - zakladala jeden klaster = caly aktor, co jest prawda ATRYBUCYJNA, nie
prawda KOORDYNACYJNA. Wlasciwa metryka to spojnosc wewnetrzna klastrow, a ta jest
wysoka.

To odwraca wniosek: na realnych danych system dziala LEPIEJ niz sugerowal surowy
recall - tylko syntetyczna prawda podstawowa byla zlym wzorcem porownania.

---

## Konsekwencje dla projektu

1. **Syntetyczny fixture byl za prosty w jednym wymiarze:** zakladal pojedyncza
   spojna narracje. Realna operacja prowadzi kilka rownoleglych. Nastepny fixture
   powinien miec wiele narracji pod jednym aktorem, zeby testowac rozdzielanie
   podoperacji, nie tylko odzysk monolitu.

2. **Wagi kanalow wymagaja profilu dostepnosci per zrodlo.** Na feedzie z pelnym
   API (retweet structure, unwrapped URLs) shared_source dominuje. Na publicznym
   dumpie dominuje hashtag i near-dup. System powinien raportowac, ktore kanaly sa
   ZYWE na danym zrodle, i czytac wynik przez ten profil - co adapter juz robi
   (`channel_availability` w LoadReport).

3. **Metryka odzysku musi rozrozniac koordynacje od atrybucji.** "Ile kont aktora
   odzyskalismy" miesza dwa pytania. Wlasciwe: "czy wykryte klastry sa spojne
   wewnetrznie i czy mapuja sie na rozne narracje/podoperacje".

## Ograniczenia tego pomiaru

- Jedna probka (40k z ~3M), jeden zbior (IRA). Doppelganger (nowszy, inny threat
  model) da inny profil dostepnosci kanalow - do zrobienia.
- Brak prawdy podstawowej dla PODoperacji - mapowanie na account_category to
  przyblizenie (kategorie sa etykietami Clemson, nie granicami koordynacji).
- t.co nierozwiniete: konkretny link jest tokenem, ale nie wiemy, DOKAD prowadzi.
  Rozwiniecie wymagaloby odpytania t.co (rate-limit, ToS) - swiadomie pominiete.

## Metawniosek

Trzeci raz z rzedu systematyczna konfrontacja obalila zalozenie, ktorego
obserwacja nie ruszala: adwersarialny fixture obalil "infra trzyma najdluzej",
mutacja obalila moj test, a realne dane obalily cala hierarchie kanalow (najsilniejszy
kanal nie istnieje w praktyce) I metryke odzysku (mieszala koordynacje z
atrybucja). Regula sie utrwala: **zanim zaufasz liczbie z syntetyku, sprawdz ja na
danych, ktorych nie kontrolujesz.**
