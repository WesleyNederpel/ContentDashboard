# Stream End-Credits

Lokale app die stream-eindcredits voor een Twitch-streamer maakt, met chat, subs, giftsubs, Bits en nieuwe volgers. Alles draait op `127.0.0.1:4790`.

## Twitch-app koppelen

1. Maak op <https://dev.twitch.tv/console> een app met OAuth redirect-URL `http://localhost:4790/auth/twitch/callback`.
2. Voer `npm run setup:twitch` uit en geef Client ID en Client secret op wanneer erom gevraagd wordt. Ze worden versleuteld opgeslagen (Windows DPAPI); zet ze nooit in bestanden, logs of de repo.
3. Start de app en open <http://localhost:4790/auth/twitch> om in te loggen en toestemming te geven.

## YouTube koppelen (voor de chat)

1. Maak in de Google Cloud Console een project met de YouTube Data API v3 aan en een OAuth-client van het type Web application met redirect-URL `http://localhost:4790/auth/youtube/callback`.
2. Voer `npm run setup:youtube` uit en geef Client ID en Client secret op. Ze worden versleuteld opgeslagen (Windows DPAPI) in `%APPDATA%\stream-end-credits\youtube.bin`; zet ze nooit in bestanden, logs of de repo.
3. Start de app en open <http://localhost:4790/auth/youtube> om in te loggen.

Zolang de OAuth-app de status Testing heeft, verloopt de refresh token na 7 dagen: `youtube` in `/api/status` wordt dan `needs_login`. Log opnieuw in via dezelfde URL.

YouTube-chat werkt alleen zolang er een Twitch-streamsessie open is; de app zoekt elke 60 s naar een actieve uitzending. Het kost ongeveer 5.400 quotumeenheden per stream van 3 uur (`liveChatMessages.list`; standaard dagquotum 10.000). Is het dagquotum op, dan pauzeert de YouTube-chat tot de volgende dag. Twitch gaat gewoon door.

## DonoLink koppelen (voor donateurs)

1. Maak op <https://donolink.nl/dashboard/settings> een API-sleutel met de rechten `activity:read` en `donations:read`.
2. Open het paneel, tab **Status**, en plak de sleutel bij de rij DonoLink in het veld "API-sleutel". Klik op "Opslaan". De sleutel wordt nooit teruggetoond: het paneel laat alleen het begin van de sleutel zien, gevolgd door `…`. Met "Verwijderen" haal je de sleutel weer weg.
3. Zet in de tab **Credits** de sectie "Donateurs (DonoLink)" aan.
4. Wil je de donateurs in het voorbeeld zien, klik dan in de tab **Testen** één keer op "Nieuwe testgegevens". Een testsessie van vóór deze koppeling bevat nog geen donateurs.

De sleutel verloopt na een tijd. Het paneel toont de verloopdatum en waarschuwt 14 dagen van tevoren; maak dan een nieuwe sleutel en plak die op dezelfde plek. Alleen donaties in euro tellen mee; donaties in een andere valuta worden overgeslagen.

## Installeren

```
npm install
npm run build:web
```

## Starten

```
npm start
```

Status: <http://127.0.0.1:4790/api/status>. Overlay: <http://127.0.0.1:4790/overlay>.

## Paneel

Open <http://127.0.0.1:4790/paneel> om de app te beheren. Het paneel heeft zes tabs:

- **Status**: toont of Twitch, YouTube, de overlay en de chat-vensters verbonden zijn, plus de open sessie met tellingen. Met "Koppelen" of "Opnieuw koppelen" log je in bij Twitch of YouTube. Bestaande installaties klikken één keer op "Opnieuw koppelen" bij Twitch om Nieuwe volgers toe te staan (`moderator:read:followers`); tot die tijd blijft die sectie weg uit de credits.
- **Credits**: sleep de secties in een andere volgorde, zet ze aan of uit en stel het aantal en de titel per sectie in (Nieuwe volgers toont iedereen en heeft geen aantal). Ook de openings- en sluitingsteksten, de Giftsub-ontvangers in de Subs-lijst en extra uitgesloten accounts stel je hier in.
- **Vormgeving**: accentkleur, scrolsnelheid, breedte van de kolom, kant van het scherm (links of rechts), donkerte van de achtergrond en ruimte tussen secties, met een voorbeeld dat direct meebeweegt.
- **Goals**: het donatiedoel en subdoel van de stream-overlays: naam, doel, stand en aan of uit.
- **Gegevens**: bekijk de sessies en de credits die getoond zijn, sluit de huidige sessie af of start een nieuwe.
- **Testen**: een voorbeeld met testgegevens en je opgeslagen instellingen. "Speel af in OBS" speelt de testcredits over je scene, maar alleen als `Ending` live in Program staat en OBS niet streamt. Testgegevens komen nooit in je echte credits.

Instellingen gelden vanaf de volgende keer dat de credits starten; een draaiende overlay verandert niet.

## OBS-instellingen

- Scene `Ending`: kopie van `Fullcam` met een Browser Source `Credits`.
- URL: `http://127.0.0.1:4790/overlay`, breedte 1920, hoogte 1080.
- Custom frame rate: **60**.
- "Shutdown source when not visible": **uit**.
- "Refresh browser when scene becomes active": **uit**.
- Page permissions: minstens "Read access to OBS status information". Staat dit lager, dan spelen testcredits uit het paneel nooit af.

### Chat

Eén pagina `/chat` voor alle chatbronnen (Twitch en YouTube). Parameters in de URL:

| Parameter | Betekenis | Standaard |
|---|---|---|
| `size` | Lettergrootte in px; badges, emotes en iconen schalen mee | 30 |
| `bg` | Dekking van de zwarte achtergrond, 0-1 | 0 |

| Bron | Scenes | URL | Afmeting |
|---|---|---|---|
| `Chat` | StartingSoon, BeRightBack (ook in de verticale canvas) | `http://127.0.0.1:4790/chat?size=42` | 750 × 450 |
| `ChatBottom` | Main, WoS | `http://127.0.0.1:4790/chat?size=32` | 750 × 450 |
| `Chatbox` | JustChatting | `http://127.0.0.1:4790/chat?size=28&bg=0.15` | 600 × 1080 |

### Stream-overlays

Eén pagina `/stream` met doelen, laatste volger/sub/donatie/bits, chat en de draken. Per scene één Browser Source van **1920 × 1080** op positie 0, 0, bovenop de andere bronnen.

| Scene | URL |
|---|---|
| Facecam | `http://127.0.0.1:4790/stream?scene=facecam` |
| Gameplay | `http://127.0.0.1:4790/stream?scene=gameplay` |
| Words on Stream | `http://127.0.0.1:4790/stream?scene=wos` |

- Met `&demo=1` achter de URL zie je voorbeeldgegevens, handig om alles neer te zetten. Haal het weg voor je live gaat.
- Het camkader is doorzichtig: zet je camera eronder, 396 × 223 (16:9), op positie **44, 408** (gameplay) of **1490, 393** (Words on Stream).
- Words on Stream: zet het bord links (ongeveer 1420 px breed, vanaf x = 30) en een kleurbron `#430073` helemaal onderaan.
- De doelen stel je in bij de tab **Goals**. Donaties via DonoLink tellen vanzelf mee. Donaties van toen de app uit stond, worden opgehaald zodra de app weer start; die komen niet in de eindcredits.
- Het aantal subs en de nieuwste volger komen van Twitch en verversen elke 30 seconden zolang er een overlay open staat. De laatste sub, donatie en bits komen uit wat de app zelf heeft opgeslagen.
- De chat gebruikt ieders eigen Twitch-kleur en badges. Kleuren die te donker zijn om te lezen, worden iets lichter.
- Een naam of blok zonder gegevens blijft verborgen.

## Autostart

Start de app bij aanmelden via Taakplanner (taak `StreamEndCredits`), zonder venster en met automatische herstart na een crash.

```
powershell -ExecutionPolicy Bypass -File scripts\install-autostart.ps1
powershell -ExecutionPolicy Bypass -File scripts\uninstall-autostart.ps1
```

Draait er al een app op poort 4790 (bijvoorbeeld een handmatige `npm start`), dan start de taak er geen tweede naast: hij wacht en probeert het later opnieuw. Stop de handmatige app dan.

De taak onthoudt het pad naar `node.exe`. Draai `install-autostart` opnieuw na een Node-upgrade.

`uninstall-autostart` verwijdert alleen de taak; een app die nog draait blijft draaien tot je afmeldt of hem stopt.

## Controle vóór de stream

Open <http://127.0.0.1:4790/api/status> en kijk naar `twitch`:

- `connected`: goed, de app telt mee.
- `needs_login`: open <http://localhost:4790/auth/twitch> en log opnieuw in.
- `error`: kijk in de logs (zie hieronder).

Kijk ook naar `youtube`: `idle` (niet live) en `connected` (chat actief) zijn goed; `not_configured` betekent dat `npm run setup:youtube` nog moet; `needs_login`: log opnieuw in via <http://localhost:4790/auth/youtube>; `error`: kijk in de logs. `chatClients` is het aantal open chatpagina's (OBS-bronnen).

## Problemen oplossen

- **OBS startte vóór de app** en de credits blijven leeg: klik in OBS met rechts op de bron `Credits` en kies **Vernieuwen**.
- **"De Twitch-gegevens konden niet worden gelezen"**: draai `npm run setup:twitch` opnieuw en log daarna opnieuw in via <http://localhost:4790/auth/twitch>.

## Bijwerken

```
git pull
npm install
npm run build:web
```

Start daarna de app opnieuw:

```
powershell -ExecutionPolicy Bypass -File scripts\restart-autostart.ps1
```

Of meld je af en weer aan. De taak in Taakplanner beëindigen werkt niet: dat stopt alleen het `conhost.exe`-proces van de taak, terwijl de supervisor en de app blijven draaien. Een nieuwe run wacht dan op de bezette poort. Het script stopt de supervisor en de app zelf en start de taak opnieuw.

## Logs en data

Alles staat in `%APPDATA%\stream-end-credits` (of de map in `STREAM_CREDITS_DATA_DIR`):

- `logs\` met een logbestand per dag (14 dagen bewaard)
- `credits.db` met tellingen per stream
- `secrets.bin` met de versleutelde Twitch-gegevens. Deel dit bestand nooit.
- `youtube.bin` met de versleutelde YouTube-gegevens. Deel dit bestand nooit.

## Demo

Vul een tijdelijke map met voorbeeldgegevens en start de app daarmee. Stop eerst de gewone app, anders is poort 4790 bezet. In PowerShell:

```powershell
$env:STREAM_CREDITS_DATA_DIR = "$env:TEMP\sec-demo"
node scripts\seed-demo.ts
npm start
```

Open daarna <http://127.0.0.1:4790/overlay?start=load>. De demosessie is afgesloten en blijft nog ruim anderhalf uur zichtbaar. Het script weigert de echte datamap (`%APPDATA%\stream-end-credits`). Sluit het PowerShell-venster als je klaar bent, zodat de variabele verdwijnt.
