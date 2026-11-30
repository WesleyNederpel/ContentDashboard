# Ontwerp: eigen chat-overlay (Fase 7)

Datum: 2026-11-18. Status: concept met antwoorden op de builder-check verwerkt; wacht op akkoord van Wesley.
Hoort bij de bestaande app `stream-end-credits` (Fase 2–3 staat op `main`).

## 1. Doel en waarom
Wesley wil de nutty.gg-multichat (drie OBS Browser Sources, gevoed door Streamer.bot) vervangen door een chat uit de eigen app. Eén app voor alle overlays, geen afhankelijkheid van nutty of Streamer.bot, en YouTube-chat erbij. Het moet klaar zijn voor de stream van **2026-11-19 09:00**. De look blijft zoals hij nu is.

### Doelen
- Eén pagina `/chat` in de app, gebruikt door alle drie de chatbronnen in OBS, elk met eigen lettergrootte en achtergrond via de URL.
- Twitch-chat (rechtstreeks uit de bestaande EventSub-verbinding) en YouTube-chat (rechtstreeks via Google) door elkaar, op volgorde van binnenkomst.
- Zelfde uiterlijk en gedrag als Wesley's huidige nutty-instellingen (§4).
- YouTube is optioneel: niet live op YouTube, YouTube niet ingelogd of YouTube-fout → de chat toont gewoon Twitch, zonder foutmelding in beeld.

### Niet-doelen (nu niet)
- YouTube-chatters in de credits: de credits tellen alleen Twitch (besluit Wesley 2026-11-18).
- TikTok en Kick (besluit Wesley).
- Events in de chat: follows, Subs, cheers, raids, aankondigingen, kanaalpunten, power-ups, Super Chats, Super Stickers, memberships (besluit Wesley 2026-11-18).
- Avatars, tijdstempels, voornaamwoorden, opeenvolgende berichten groeperen, `!commands` verbergen, chatters negeren, mentions markeren, YouTube-linkvoorbeelden (besluit Wesley 2026-11-18).
- Emotes van 7TV, BTTV of FFZ (nutty laadt die ook niet).
- Instellingen in een paneel (dat is Fase 4); instellingen staan in de URL van de Browser Source.
- Scene `Intermission` (vervalt; besluit Wesley).

### Anti-doelen (mislukt, ook als het technisch werkt)
- De chat breekt of vertraagt de credits of het tellen van chatters.
- Een verwijderd bericht, of berichten van iemand met een timeout of ban, blijven in beeld staan.
- Foutmeldingen, lege kaders of "verbinden…"-teksten zichtbaar in OBS.
- Een YouTube-probleem stopt de Twitch-chat.
- Chattekst komt in de database of in de logs (regel uit Fase 2: alleen tellingen opslaan).
- Tekst van kijkers kan HTML of scripts in de overlay zetten.

## 2. Randvoorwaarden
- Alle randvoorwaarden van het bouwplan Fase 2–3 blijven gelden (alleen `127.0.0.1:4790`, Origin-check, geheimen alleen in DPAPI-bestanden, alles injecteerbaar en getest zonder netwerk, TypeScript met wegwisbare syntax, Node 26).
- Zichtbare teksten in het Nederlands.
- Bouwen op een branch; `main` blijft de versie die nu werkt tot de chat is gecontroleerd.
- De nutty-bronnen blijven in OBS staan (verborgen) als terugval voor de stream van morgen.
- Google-project staat in **Testing**: YouTube vraagt elke 7 dagen opnieuw in te loggen.
- YouTube-quotum: 10.000 eenheden per dag per project.

## 3. Aanpakken
| Aanpak | Wat | Afweging | Besluit |
|---|---|---|---|
| **A. Chat in de bestaande app** | `/chat`-pagina, Twitch uit de bestaande EventSub-verbinding, nieuwe YouTube-module, berichten via de bestaande WebSocket `/live` | Eén proces en één Twitch-login; crasht de app, dan is de chat ±5 s leeg tot de supervisor hem herstart | **Gekozen** (Wesley, 2026-11-18) |
| B. Losse chat-app | Apart Node-proces | Tweede Twitch-login, tweede autostart; geen voordeel | Afgewezen |
| C. Twitch via Streamer.bot (zoals nutty) | WebSocket naar Streamer.bot `127.0.0.1:8080` | Streamer.bot weer verplicht, terwijl de app Twitch-chat al rechtstreeks ontvangt | Afgewezen |

YouTube: Wesley koos voor rechtstreeks via Google (eigen Google Cloud-project, OAuth) boven Streamer.bot.

## 4. Uiterlijk (overgenomen uit nutty, Wesley's huidige instellingen)
Waarden komen uit nutty's eigen stylesheet (`widgets.nutty.gg/multichat-overlay/style.css`) en Wesley's URL's; alleen waarden overnemen, geen code.

- Lettertype: systeemfont (`-apple-system, BlinkMacSystemFont, Segoe UI, Roboto, Helvetica, Arial, sans-serif`); in OBS op Windows dus Segoe UI.
- Tekst wit, schaduw `2px 2px 5px rgba(0,0,0,0.5)`. Regelafstand 1.7.
- Per bericht één blok: platform-icoon (Twitch of YouTube), badges, naam, dubbele punt, bericht op dezelfde regel (inline); lange berichten lopen door op de volgende regel.
- Naam in de Twitch-kleur van de chatter; geen kleur ingesteld → een vaste standaardkleur (keuze bouwer, zoals Twitch dat doet). Weergavenaam die niet overeenkomt met de login (bijv. Japanse tekens) → `Naam (login)`.
- `/me`-berichten: berichttekst in de kleur van de naam.
- Moderators: naam met de glow van nutty.
- Antwoord op een ander bericht: kleine regel boven het bericht met de naam en tekst van het originele bericht (zoals nutty).
- Gedeelde chat (shared chat) van andere kanalen: tonen als gewoon bericht, zonder markering (nutty-stand 1).
- Twitch-emotes als afbeelding; geanimeerde emotes geanimeerd ("GIFs" aan).
- Nieuwste bericht onderaan; oudere schuiven omhoog en verdwijnen boven uit beeld. Berichten verdwijnen nooit door tijd.
- Achtergrond: zwart met dekking uit de URL (standaard 0 = volledig transparant).
- Kijkstreaks (watch streaks): één regel zoals nutty, in het Nederlands: "**Naam** kijkt al **N** streams op rij!" (keuze Claude: Nederlands volgens de projectregel; nutty is Engels).

### URL-parameters
| Parameter | Betekenis | Standaard |
|---|---|---|
| `size` | Lettergrootte in px; badges, emotes en iconen schalen mee | 30 |
| `bg` | Dekking van de zwarte achtergrond, 0–1 | 0 |

OBS-bronnen (zelfde afmetingen als nu):
| Bron | Scenes | URL | Afmeting |
|---|---|---|---|
| `Chat` | StartingSoon, BeRightBack (ook in de verticale canvas) | `/chat?size=42` | 750 × 450 |
| `ChatBottom` | Main, WoS | `/chat?size=32` | 750 × 450 |
| `Chatbox` | JustChatting | `/chat?size=28&bg=0.15` | 600 × 1080 |

## 5. Onderdelen

### 5.1 Twitch-chat
- Bron: de bestaande `EventSubClient`. De huidige verwerking voor de credits (`normalize` → `Ingest`) blijft ongewijzigd; de chat krijgt dezelfde notificaties via een aparte, eigen normalisatie naar een weergavebericht.
- `channel.chat.message`: tekst, fragmenten (tekst, emote, cheermote → als tekst, mention → als tekst), badges, kleur, `message_type` (`/me`), antwoordgegevens, shared-chat-bron.
- Nieuwe abonnementen (zelfde scope `user:read:chat`, conditie `broadcaster_user_id` + `user_id`):
  - `channel.chat.message_delete` → dat ene bericht weghalen.
  - `channel.chat.clear_user_messages` (timeout/ban) → alle berichten van die gebruiker weghalen.
  - `channel.chat.clear` → alles weghalen.
  - Kijkstreaks: `channel.chat.notification` (Twitch voegde watch streaks toe op 2026-04-17, changelog dev.twitch.tv). Alleen het streak-type tonen, alle andere notificatietypen negeren. De exacte `notice_type`-waarde en velden haalt de bouwer uit de EventSub Reference. Levert Twitch het toch niet: kijkstreaks weglaten (besluit Wesley), geen IRC-verbinding.
- Een geweigerd nieuw abonnement mag de bestaande zeven niet raken (bestaande regel: per type loggen en overslaan).
- Badges: afbeeldingen via Helix `GET /chat/badges/global` en `GET /chat/badges?broadcaster_id=…`, opgehaald bij het starten en daarna in het geheugen bewaard; mislukt het, dan berichten zonder badges.
- Emote-afbeeldingen van `static-cdn.jtvnw.net` (Twitch-CDN; `animated` als dat formaat bestaat, anders `static`).

### 5.2 YouTube-chat (nieuw)
- **Instellen:** `npm run setup:youtube` vraagt Client ID (zichtbaar) en Client secret (verborgen) en slaat ze versleuteld op in een eigen DPAPI-bestand `%APPDATA%\stream-end-credits\youtube.bin` (keuze Claude: los van de Twitch-geheimen, zodat de Twitch-code niet verandert).
- **Inloggen:** `http://localhost:4790/auth/youtube` → Google OAuth (`access_type=offline`, `prompt=consent`, scope `https://www.googleapis.com/auth/youtube.readonly`, `state` tegen CSRF, zoals bij Twitch) → callback `http://localhost:4790/auth/youtube/callback` → Nederlandse bevestigingspagina met de kanaalnaam.
- **Tokens:** vernieuwen met de refresh token; mislukt dat (bijv. na 7 dagen in Testing), dan status `needs_login`, één logregel, YouTube stopt; Twitch gaat door.
- **Live vinden:** alleen zolang er een open Twitch-streamsessie is (keuze Claude: YouTube gaat alleen tegelijk met Twitch live, en zo blijft het quotum laag) elke **60 s** `liveBroadcasts.list?part=snippet&broadcastStatus=active&broadcastType=all` (geen `mine=true` erbij: Google staat precies één van mine/broadcastStatus/id toe en geeft anders 400; `broadcastStatus` beperkt al tot het ingelogde kanaal, en `broadcastType=all` neemt ook "stream now"-uitzendingen mee) → `snippet.liveChatId`. Geen actieve uitzending → niets doen.
- **Chat lezen:** `liveChatMessages.streamList` (houdt de verbinding open en stuurt berichten door; 5 eenheden per verbinding in plaats van per opvraging). Verbinding dicht → opnieuw met de laatste `nextPageToken`. Exacte HTTP-vorm volgens de Google-documentatie (**aan de bouwer**). Bij de eerste verbinding met een chat: oude berichten van vóór de verbinding niet tonen.
- **Quotum op (`403 quotaExceeded`) of andere blijvende fout:** één logregel, YouTube stopt tot de volgende dag of herstart; Twitch gaat door.
- **Berichten:** alleen `textMessageEvent`. Naam = `authorDetails.displayName`; badges voor eigenaar, moderator, lid en geverifieerd (eigen kleine iconen); naamkleur volgens rol zoals nutty (bouwer neemt nutty's YouTube-kleuren over).
- **Weghalen:** `messageDeletedEvent` → dat bericht weg; `userBannedEvent` → berichten van die gebruiker weg.
- Status in `/api/status`: `youtube: 'not_configured' | 'needs_login' | 'idle' | 'connected' | 'error'`.

### 5.3 Berichten naar de pagina
- Pagina verbindt met `ws://127.0.0.1:4790/live` en stuurt `{"type":"hello","role":"chat"}`. Overlay-telling blijft apart; `/api/status` krijgt `chatClients`.
- Server stuurt `{"type":"chat", message}` en `{"type":"chatRemove", …}` (per bericht-ID, per gebruiker, of alles) naar alle chatpagina's.
- **Geschiedenis:** de app houdt de laatste **50** berichten alleen in het geheugen (nooit op schijf) en stuurt die bij `hello`, zodat de chat na een scènewissel, herladen of herstart van OBS niet leeg begint. Na een herstart van de app is die geschiedenis weg (acceptabel).
- De pagina houdt maximaal 50 berichten in de DOM en haalt oudere weg.
- Verbinding weg → stil elke 5 s opnieuw proberen; bestaande berichten blijven staan.
- Veiligheid: alle tekst via `textContent`/DOM-elementen, nooit `innerHTML` met kijkersinhoud; afbeeldingen alleen van de Twitch-CDN of de eigen app.

## 6. Testen
- Geautomatiseerd (zonder netwerk): normalisatie van Twitch-chatberichten (emotes, geanimeerd, cheermote, mention, badges, `/me`, antwoord, shared chat, lege of kapotte payload → `null`), de drie verwijder-events, kijkstreak; YouTube-auth (state, token-ruil, refresh, `needs_login`), live zoeken, streamList met herverbinden en `nextPageToken`, quotumfout, verwijder- en ban-events; geschiedenisbuffer (max 50, alleen geheugen); WebSocket-uitzending en `chatClients`; renderlogica van de pagina als pure functie (bericht → elementbeschrijving) inclusief het weigeren van HTML in tekst.
- Handmatig: `/chat` naast de nutty-bron in de ingebouwde browser vergelijken; echte Twitch-chat (bericht, emote, geanimeerde emote, verwijderen, timeout); YouTube-login door Wesley; YouTube-chat pas te controleren bij een echte YouTube-uitzending (de stream van morgen, met nutty als terugval).

## 7. Uitrol en volgorde voor 2026-11-19 09:00
Besluiten Wesley (2026-11-18):
- Bouwen op een branch. Zijn de tests groen en is echte Twitch-chat samen met Wesley gecontroleerd, dan mergen naar `main`; de supervisor draait daarna de nieuwe versie (app herstarten).
- **Twitch-chat gaat vóór YouTube.** Wordt de tijd krap, dan gaat morgen een Twitch-only `/chat` live en volgt YouTube direct daarna.
- YouTube-chat wordt voor het eerst gecontroleerd tijdens de stream zelf; nutty blijft één klik weg.
- Google-project is klaar: YouTube Data API v3 aan, OAuth-client (Web application) met redirect `http://localhost:4790/auth/youtube/callback`, publicatiestatus Testing met Wesley's account als testgebruiker. Client ID en secret heeft Wesley; die typt hij zelf in bij `npm run setup:youtube`.
- Zodra Wesley een sleutel of geheim moet invoeren (DonoLink-sleutel, Google Client ID/secret), krijgt hij direct een stap-voor-stap-instructie.

### OBS
- Per bron een nieuwe Browser Source naast de nutty-bron (zelfde plek en afmeting, URL uit §4); de nutty-bron verbergen, niet verwijderen. Pas verwijderen na een geslaagde stream.
- Wie het doet: Wesley, of Claude via obs-websocket na expliciet akkoord.
- Intermission niet aanpassen.

## 8. Aan de bouwer
Bestandsindeling, de exacte vorm van de streamList-respons, de standaard naamkleur, de iconen voor platform en YouTube-badges, hoe de pagina gebouwd wordt (zelfde esbuild-aanpak als de overlay), herverbindwachttijden binnen redelijke grenzen.
