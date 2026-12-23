# Fjärrstyr

Styr din Windows-dator från mobilen, även när du inte är hemma. Du ser skärmen live, klickar genom att trycka, skriver med mobilens tangentbord eller diktering och har knappar för ljud och program.

## Kom igång (på datorn)

1. **Tailscale på datorn:** installera från [tailscale.com/download](https://tailscale.com/download) och logga in.
2. **Tailscale på mobilen:** installera appen från App Store eller Google Play och logga in med **samma konto**. Slå på anslutningen.
3. **Packa upp** zip-filen: högerklicka → *Extrahera alla*. Lägg mappen där den ska ligga kvar, till exempel i Dokument.
4. **Dubbelklicka på `Starta.bat`.** Första gången installeras det som behövs, det tar någon minut.
   - Om Windows varnar för en okänd fil: *Mer information* → *Kör ändå*.
   - Om brandväggen frågar: välj *Tillåt*.
5. Fönstret visar en **adress** och en **kod**.
6. **Bara för Android:** låt fönstret vara öppet och dubbelklicka på `Android-app.bat`. Första gången visas en länk: öppna den, godkänn HTTPS och gå tillbaka. Du får då en adress som börjar med `https://`, och den går att installera som en app.
   - Datorns namn i Tailscale hamnar då i en offentlig lista över certifikat. Ingen kommer åt datorn genom den, men om namnet innehåller något privat kan du först byta det på [login.tailscale.com](https://login.tailscale.com/admin/machines).

## På mobilen

**Android**

1. Öppna `https://`-adressen i Chrome. Första gången kan det ta upp till en minut.
2. Välj *⋮ → Installera app* (eller *Lägg till på startskärmen → Installera*).
3. Öppna Fjärrstyr bland dina appar och skriv in koden. Det behövs bara en gång.

**iPhone**

1. Öppna adressen, till exempel `http://100.x.y.z:8765`, i Safari.
2. Välj *Dela → Lägg till på hemskärmen*.
3. Öppna den därifrån och skriv in koden. Hemskärmen har en egen inloggning, så gör det i den här ordningen.

Testa sedan med wifi avstängt i mobilen, så vet du att det fungerar hemifrån.

## Innan du åker hemifrån

- Kör `Starta-med-Windows.bat` en gång, så startar programmet när du loggar in.
- Kontrollera i Windows *Inställningar → Konton → Inloggningsalternativ* när datorn kräver inloggning, och att skärmsläckaren inte låser den.
- Fjärrstyr håller datorn vaken så länge fönstret är öppet. Stäng inte locket på en bärbar dator, och låt den sitta i laddaren.
- Låt datorn stå på ett tag och prova från mobilen innan du litar på det.

## Det här går inte

- **Låst skärm och inloggning.** Windows släpper inte in program där. Om datorn låses eller startar om måste du logga in på plats. Ha gärna Chrome Remote Desktop som reserv.
- **Säkerhetsfrågor** ("Vill du tillåta att den här appen gör ändringar?") och program som körs som administratör.
- **Ljud** från datorn hörs inte i mobilen.

## Säkerhet

- Programmet går bara att nå från datorn själv och via Tailscale, inte från det lokala nätverket eller internet. Trafiken krypteras av Tailscale.
- Varje ny mobil behöver en kod från datorn. Koden gäller en gång, och efter fem fel pausas kopplingen i en minut.
- En kopplad mobil kan göra allt du kan göra på datorn. Ha skärmlås på mobilen.
- **Tappat mobilen?** Ta bort den på [login.tailscale.com](https://login.tailscale.com/admin/machines), och kör `Koppla-bort-alla-mobiler.bat` på datorn.

## Egna programknappar

Efter första starten finns `config.json` i mappen. Öppna den i Anteckningar och ändra listan `program`. `oppna` kan vara en webbadress, ett program eller en fil. Skriv `\\` i stället för `\` i sökvägar. Starta sedan om Fjärrstyr.

## För utvecklare

`server.py` är webbservern, `auth.py` sköter kopplingen, `windows.py` allt som rör Windows och `web/` är mobilappen.

    pip install -r requirements.txt pytest pytest-aiohttp
    pytest -o asyncio_mode=auto tests
