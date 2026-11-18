# Stream End-Credits

Lokale app die stream-eindcredits voor een Twitch-streamer maakt, met chat, subs, giftsubs en Bits. Alles draait op `127.0.0.1:4790`.

## Twitch-app koppelen

1. Maak op <https://dev.twitch.tv/console> een app met OAuth redirect-URL `http://localhost:4790/auth/twitch/callback`.
2. Voer `npm run setup:twitch` uit en geef Client ID en Client secret op wanneer erom gevraagd wordt. Ze worden versleuteld opgeslagen (Windows DPAPI); zet ze nooit in bestanden, logs of de repo.
3. Start de app en open <http://localhost:4790/auth/twitch> om in te loggen en toestemming te geven.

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

## OBS-instellingen

- Scene `Ending`: kopie van `Fullcam` met een Browser Source `Credits`.
- URL: `http://127.0.0.1:4790/overlay`, breedte 1920, hoogte 1080.
- Custom frame rate: **60**.
- "Shutdown source when not visible": **uit**.
- "Refresh browser when scene becomes active": **uit**.
- Page permissions: minstens "Read access to OBS status information".

## Autostart

Start de app bij aanmelden via Taakplanner (taak `StreamEndCredits`), zonder venster en met automatische herstart na een crash.

```
powershell -ExecutionPolicy Bypass -File scripts\install-autostart.ps1
powershell -ExecutionPolicy Bypass -File scripts\uninstall-autostart.ps1
```

Draait er al een app op poort 4790 (bijvoorbeeld een handmatige `npm start`), dan start de taak er geen tweede naast: hij wacht en probeert het later opnieuw. Stop de handmatige app dan.

De taak onthoudt het pad naar `node.exe`. Draai `install-autostart` opnieuw na een Node-upgrade.

## Controle vóór de stream

Open <http://127.0.0.1:4790/api/status> en kijk naar `twitch`:

- `connected`: goed, de app telt mee.
- `needs_login`: open <http://localhost:4790/auth/twitch> en log opnieuw in.
- `error`: kijk in de logs (zie hieronder).

## Problemen oplossen

- **OBS startte vóór de app** en de credits blijven leeg: klik in OBS met rechts op de bron `Credits` en kies **Vernieuwen**.
- **"De Twitch-gegevens konden niet worden gelezen"**: draai `npm run setup:twitch` opnieuw en log daarna opnieuw in via <http://localhost:4790/auth/twitch>.

## Bijwerken

```
git pull
npm install
npm run build:web
```

Start daarna de app opnieuw: beëindig de taak `StreamEndCredits` in Taakplanner en voer hem opnieuw uit, of meld je af en weer aan.

## Logs en data

Alles staat in `%APPDATA%\stream-end-credits` (of de map in `STREAM_CREDITS_DATA_DIR`):

- `logs\` met een logbestand per dag (14 dagen bewaard)
- `credits.db` met tellingen per stream
- `secrets.bin` met de versleutelde Twitch-gegevens. Deel dit bestand nooit.

## Demo

Vul een tijdelijke map met voorbeeldgegevens en start de app daarmee. Stop eerst de gewone app, anders is poort 4790 bezet. In PowerShell:

```powershell
$env:STREAM_CREDITS_DATA_DIR = "$env:TEMP\sec-demo"
node scripts\seed-demo.ts
npm start
```

Open daarna <http://127.0.0.1:4790/overlay?start=load>. De demosessie is afgesloten en blijft nog ruim anderhalf uur zichtbaar. Het script weigert de echte datamap (`%APPDATA%\stream-end-credits`). Sluit het PowerShell-venster als je klaar bent, zodat de variabele verdwijnt.
