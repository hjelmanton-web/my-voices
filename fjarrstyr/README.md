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

## På mobilen

**Android**

1. Hämta [Fjarrstyr.apk](https://github.com/hjelmanton-web/my-voices/raw/ccr-ed8e48cf-f4a35s/fjarrstyr/Fjarrstyr.apk) i Chrome och öppna filen. Android frågar om Chrome får installera appar: tillåt det, och stäng gärna av det efteråt. Det här går att göra innan datorn är klar.
2. Öppna Fjärrstyr och skriv adressen från datorn, till exempel `100.x.y.z`. Du kan hoppa över `http://` och `:8765`.
3. Skriv in koden. Det behövs bara en gång.

**iPhone**

1. Öppna adressen, till exempel `http://100.x.y.z:8765`, i Safari.
2. Välj *Dela → Lägg till på hemskärmen*.
3. Öppna den därifrån och skriv in koden. Hemskärmen har en egen inloggning, så gör det i den här ordningen.

Testa sedan med wifi avstängt i mobilen, så vet du att det fungerar hemifrån.

## Styra

- **Direkt på bilden:** tryck för att klicka, dra för att scrolla, håll in för högerklick, håll in och dra för att flytta. Zooma med två fingrar.
- **Fliken Mus:** styrspak till vänster, scroll och klickknappar till höger. Håll in *Vänsterklick* och styr samtidigt för att dra eller markera. Vrid gärna mobilen åt sidan.
- **WASD:** tryck på *WASD* i fliken Mus för spelläge. Vänster styrspak håller in W, A, S och D (även snett), höger styr musen, och det finns knappar för Skift, Space, E, Q, R, F, Ctrl, Esc, 1–4 och båda musknapparna. Kör spelet i fönster eller "kantlöst fönster" om bilden blir svart. Spel med fuskskydd kan blockera styrningen.
- **Bilden** skickas som i ett videosamtal, med upp till 60 bilder per sekund. Därför öppnas ett litet webbläsarfönster (Chrome eller Edge) på datorn medan mobilen är ansluten, och Windows visar att skärmen delas. Låt det vara, det stängs av sig självt strax efter att mobilen kopplats från. Går videosamtalet inte att starta används en enklare bild, och orsaken står i Fjärrstyr-fönstret.
- **Hackar bilden?** Under *Mer* står hur många bilder per sekund som kommer fram, och där kan du sänka bildkvaliteten. Video och spel drar som mest ungefär 0,7 GB i timmen på *Låg*, 1,8 GB på *Mellan* och 4,5 GB på *Hög*. När bilden står still skickas nästan inget.
- **Hackar det bara i spel?** Då använder spelet nästan hela grafikkortet. Ställ in spelet på *Fönster utan ram* (Borderless) i stället för helskärm, och begränsa spelets bilder per sekund (FPS limit) till 60. *Just nu* under *Mer* visar hur många bilder datorn själv ser och hur många den skickar.
- **Ljud:** tryck på *Ljud* ovanför bilden för att höra datorn i mobilen. Det är av från början och drar ungefär 175 MB i timmen, men inget när det är tyst. Ljudet hålls tillbaka lika mycket som bilden är försenad, så att de stämmer överens. Båda fördröjningarna står under *Mer*. Knapparna under *Knappar → Ljud på datorn* ändrar volymen på datorn.
- **Röst:** tryck på *Röst* ovanför bilden och säg vad datorn ska göra. När du tystnar gör den det. Till exempel "öppna YouTube", "sök efter pizza", "volym 50", "pausa", "byt skärm", "skriv hej och tryck enter" eller "ring Anna på Discord". Svenska och engelska fungerar. Avstängning, omstart, viloläge och låsning frågar alltid först. Mobilens egen röstigenkänning gör om talet till text, oftast hos Google. Appen behöver vara version 4.0 eller senare (`100.x.y.z:8765/app`) och frågar en gång om den får använda mikrofonen. Den lyssnar bara efter att du tryckt på *Röst*.
- **Röst från hemskärmen:** tryck på *Lägg Röst på hemskärmen* under *Mer*. Knappen öppnar Fjärrstyr och lyssnar direkt, medan appen ansluter. Kräver version 5.0 av mobilappen.
- **Prata genom mobilen:** tryck på mikrofonen ovanför bilden, så hörs du genom mobilen i till exempel Discord. Slå på den innan du ringer, för Discord byter inte alltid mikrofon mitt i ett samtal. Använd helst hörlurar, annars kan den du pratar med höra sig själv. Mikrofonen stängs av när du lämnar appen. Datorn behöver gratisprogrammet [VB-CABLE](https://vb-audio.com/Cable/), en låtsaskabel som Discord ser som en mikrofon. Hur du installerar det står under *Mer*. Medan du pratar är *CABLE Output* standardmikrofon i Windows, sedan ställs din vanliga tillbaka. Kräver version 5.0 av mobilappen.
- **Egna fraser:** under *Mer* väljer du vad du vill säga och vad som då ska hända, med ett kommando per rad. De sparas bara på datorn, i `%LOCALAPPDATA%\Fjarrstyr\fraser.json`.
- **Ringa på Discord:** datorn öppnar Discord, söker upp personen, kontrollerar att rätt chatt är öppen och trycker på Discords kortkommando för samtal (Ctrl+'). Skriv namnet så som det visas i Discord. Samtalet går genom datorns mikrofon och högtalare.
- **Filer:** i fliken *Filer* skickar du filer från mobilen till *Hämtade filer* på datorn, och hämtar filer från Skrivbord, Dokument, Bilder och de andra egna mapparna. Låt appen vara öppen medan du skickar. Android-appen behöver vara version 2.0 eller senare: öppna `100.x.y.z:8765/app` (datorns adress) i Chrome i mobilen och installera filen ovanpå den gamla.
- **Flera skärmar:** tryck på *Skärm* uppe till vänster. Musen följer med till den nya skärmen.

## Uppdatera

Tryck på *Mer* i mobilen. När det finns en ny version står det där, och ett tryck på *Uppdatera* gör resten: datorn hämtar den från GitHub, provar att den fungerar, byter och startar om. Startar den inte går datorn tillbaka till den gamla. Mobilen förblir kopplad, och dina ändringar i `config.json` är kvar. Det fungerar när Fjärrstyr är startat med `Starta.bat`.

För hand: stäng Fjärrstyr-fönstret, packa upp den nya zip-filen över den gamla mappen och kör `Starta.bat`.

## Innan du åker hemifrån

- Kör `Starta-med-Windows.bat` en gång, så startar programmet när du loggar in.
- Kontrollera i Windows *Inställningar → Konton → Inloggningsalternativ* när datorn kräver inloggning, och att skärmsläckaren inte låser den.
- Fjärrstyr håller datorn vaken så länge fönstret är öppet. Stäng inte locket på en bärbar dator, och låt den sitta i laddaren.
- Låt datorn stå på ett tag och prova från mobilen innan du litar på det.

## Det här går inte

- **Låst skärm och inloggning.** Windows släpper inte in program där. Om datorn låses eller startar om måste du logga in på plats. Ha gärna Chrome Remote Desktop som reserv.
- **Säkerhetsfrågor** ("Vill du tillåta att den här appen gör ändringar?") och program som körs som administratör.

## Säkerhet

- Programmet går bara att nå från datorn själv och via Tailscale, inte från det lokala nätverket eller internet. Trafiken krypteras av Tailscale.
- Varje ny mobil behöver en kod från datorn. Koden gäller en gång, och efter fem fel pausas kopplingen i en minut.
- En kopplad mobil kan göra allt du kan göra på datorn. Ha skärmlås på mobilen.
- **Tappat mobilen?** Ta bort den på [login.tailscale.com](https://login.tailscale.com/admin/machines), och kör `Koppla-bort-alla-mobiler.bat` på datorn.

## Utan APK-filen (Android)

Du kan i stället installera webbsidan som app från Chrome. Kör då `Android-app.bat` på datorn, godkänn länken och öppna `https://`-adressen i mobilen. Datorns namn i Tailscale hamnar i en offentlig lista över certifikat, så byt först namnet på [login.tailscale.com](https://login.tailscale.com/admin/machines) om det innehåller något privat.

## Egna programknappar

Efter första starten finns `config.json` i mappen. Öppna den i Anteckningar och ändra listan `program`. `oppna` kan vara en webbadress, ett program eller en fil. Skriv `\\` i stället för `\` i sökvägar. Starta sedan om Fjärrstyr.

## För utvecklare

`server.py` är webbservern, `auth.py` sköter kopplingen, `windows.py` allt som rör Windows, `sound.py` ljudet, `mic.py` mobilens mikrofon, `share.py` och `web/share.js` sköter videosamtalet, `video.py` den enklare bilden, `files.py` filerna, `voice.py` röstkommandona, `discord.py` samtalen, `update.py` uppdateringarna (höj siffran i `version.json` för att erbjuda en ny version) och `web/` är mobilappen (`web/tinyh264.js` är [tinyh264](https://github.com/udevbe/tinyh264), Apache 2.0). `android/` är Android-appen, som visar `web/` från datorn. Den byggs med `android/build.sh`.

    pip install -r requirements.txt pytest pytest-aiohttp
    pytest -o asyncio_mode=auto tests
