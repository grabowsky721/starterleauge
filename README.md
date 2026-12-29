# PINDOLZ Discord Bot

Lekki bot do śledzenia meczów PINDOLZ w StarterLeague. Obecna wersja zachowuje automatyczne powiadomienia i narzędzia konfiguracji serwera.

Nazwa drużyny i logo w kartach meczowych są pobierane z danych StarterLeague. Zmiana nazwy lub logo drużyny z ID `869` powinna więc przejść do embedów automatycznie.

## Funkcje

- Mecze na żywo i końcowe wyniki.
- Przypomnienia 60, 30 i 10 minut przed meczem.
- Nadchodzące mecze i ostatnie wyniki dostępne na żądanie przez `/pindolz`, `/nadchodzace` i `/wyniki`.
- Powiadomienia AREDL.
- Wydarzenia Discord dla najbliższego meczu z ustalonym terminem.
- Ankieta „Kto może grać?” po ustaleniu daty i godziny meczu. Przy zmianie terminu ankieta zostaje zaktualizowana.
- Zaplanowane wiadomości.
- `/follow` — śledzenie meczu przez określony czas lub do jego końca; śledzenie drużyny przez określony czas albo do końca meczu wskazanego przez ID. Zmiany są wysyłane w DM.
- Powiadomienia o zmianie terminu, przeciwnika lub dywizji meczu oraz o anulowaniu, jeśli API zwróci status odwołania.
- `/przeciwnik` — bilans i ostatnie wyniki z wybraną drużyną; `/mapy` — liczba rozegranych meczów na mapach, jeśli API udostępnia mapy w historii.
- `/trening-ankieta` — głosowanie na 2–5 terminów treningu w kanale ankiet.
- `/przypomnij` — prywatne przypomnienie przed meczami; podaj `0`, żeby je wyłączyć.
- `/setup-kapitan` ustawia rolę kapitana, a `/panel-kapitana` pokazuje najbliższy mecz i stan ankiety.
- Status bota, kontrola API i GitHuba oraz watchdog.
- Tabela ligi o 8:00, 18:00, 20:00, 21:30 i 23:00.
- Codzienne czyszczenie starych danych o 4:00.

## Komendy

- `/setup-all` — panel konfiguracji kanałów.
- `/setup`, `/setup-live`, `/setup-tabela`, `/setup-ankiety`, `/setup-rola-sklad`, `/setup-ogloszenia`, `/setup-aredl` — konfiguracja poszczególnych kanałów i ról.
- `/ankieta-role` — wybierz role oznaczane przy nowych ankietach dostępności.
- `/setup-kapitan` — ustaw rolę kapitana.
- `/panel-kapitana` — podgląd najbliższego meczu i głosów w ankiecie.
- `/przypomnij` — ustaw prywatne przypomnienie o meczu.
- `/przeciwnik` i `/mapy` — statystyki.
- `/trening-ankieta` — utwórz ankietę terminów treningu.
- `/status` — stan bota, API i konfiguracji.
- `/pindolz` — nadchodzące mecze i ostatnie wyniki.
- `/nadchodzace` — nadchodzące mecze.
- `/wyniki` — ostatnie wyniki.
- `/pomoc` — skrócona pomoc.
- `/zaplanuj` — zaplanuj wiadomość na kanale głównym.
- `/follow` — wybierz `match` lub `team`, podaj ID i warunek zakończenia.

## Uruchomienie

Wymagany jest Python 3.10 lub nowszy. Ustaw `DISCORD_BOT_TOKEN` i `STARTERLEAGUE_API_TOKEN` w środowisku, zainstaluj pakiety z `requirements.txt` i uruchom `python -m src.bot`.

Przy pierwszym uruchomieniu użyj `/setup-all` i wybierz kanały. Bot potrzebuje uprawnień do wysyłania wiadomości, osadzonych linków oraz tworzenia i edytowania wydarzeń serwera.

Nie umieszczaj prawdziwych tokenów w repozytorium.

