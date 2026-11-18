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

## Logs en data

Alles staat in `%APPDATA%\stream-end-credits` (of de map in `STREAM_CREDITS_DATA_DIR`):

- `logs\` met een logbestand per dag (14 dagen bewaard)
- `credits.db` met tellingen per stream
- `secrets.bin` met de versleutelde Twitch-gegevens. Deel dit bestand nooit.

## Demo

Vul een tijdelijke map met voorbeeldgegevens en start de app daarmee:

```
set STREAM_CREDITS_DATA_DIR=%TEMP%\sec-demo
node scripts\seed-demo.ts
npm start
```
