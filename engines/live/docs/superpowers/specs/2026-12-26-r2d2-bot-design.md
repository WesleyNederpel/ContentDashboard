# R2D2 chatbot design

Dec 26, 2026 · @Wesley

R2D2 is the chatbot for Wesley’s Twitch channel. It runs inside the Stream App, takes over from Linky, and answers in cheeky Dutch that starts with a beep.

## How R2D2 talks

R2D2 is cheeky, stubborn and loyal, and believes the whole stream runs on R2D2 alone. It teases Wesley, protects the viewers, and never makes anyone feel they should pay. Every message follows five rules:

1. Start with a beep that fits the mood: *Bwiep* is happy, *Boep* is calm, *Brrrt* is annoyed. Each message has its own sound, so they don’t all start the same. Only the !raid message has none.
2. Give the answer first, then at most one joke.
3. The joke follows from what just happened in chat.
4. One or two short sentences, in informal Dutch.
5. No jokes in scam warnings.

Version 1 is the standard line and sets the style for new ones. Version 2 only shows up now and then, so chat doesn’t see the same line every time:

| Moment | Version 1 | Version 2 |
| --- | --- | --- |
| `!discord` | Piep-boep! Join de Discord via {link}. Daar mogen jullie ook praten als Wesley slaapt. | Bliep! Hier is de Discord: {link}. Ik heb jullie alvast goedgekeurd. |
| `!socials` | Twiedel-die! Alle socials van Wesley: {link}. Mijn account mocht er weer niet bij. | Bwiep-bwiep! Alle socials van Wesley: {link}. Over mijn eigen Instagram zijn we nog in gesprek. |
| `!dono` | Doe-woep! Doneren kan hier: {link}. Je bent zonder ook welkom, heb ik besloten. | Bloep! Doneren kan hier: {link}. Moet niet, mag wel. |
| `!lurk` | Pssjt. {naam} gaat lurken. Ik zal niemand vertellen dat je er nog bent. | Boep. {naam} gaat lurken. Laat het volume op 3 staan, dan tel je nog mee als kijker. |
| New sub | WOEEEP! {naam} is gesubt, dankjewel! Je staat nu officieel onder mijn bescherming. | PIEP PIEP PIEP! Bedankt voor je sub, {naam}! Ik ga even doen alsof dit me niks doet. |
| Resub | TWIEDEL-DIE! Al {maanden} maanden gesubt, {naam}, dankjewel! En dat terwijl je Wesley inmiddels kent. | BWIEP! Bedankt voor {maanden} maanden, {naam}! Je hoort inmiddels gewoon bij de inventaris. |
| Gifted subs | WAAAAH! {naam} geeft {aantal} subs weg, dankjewel! Ik was hier emotioneel niet op voorbereid. | BLIEP BLIEP! Bedankt voor de {aantal} giftsubs, {naam}! Ik moet hier even van bijkomen. |
| Donation | WIEP-WOEP! {naam} doneert {bedrag}, dankjewel! Ik krijg hier dus nog steeds geen salaris. | PIEP-BOEP! Bedankt voor de {bedrag}, {naam}! Ik zorg dat Wesley er iets verstandigs mee doet. |
| Raid | WOEP WOEP WOEP! {naam} komt binnen met {aantal} kijkers, welkom allemaal! Wesley, gedraag je even. | TUUUT! Welkom {naam} en alle {aantal} raiders! Ik had graag even geweten dat we bezoek kregen. |
| Link removed | Brrrt. Link verwijderd, {naam}. Vraag het even aan een mod, dan hoef ik niet zo streng te doen. | Bzzzt. {naam}, voor links heb je toestemming van een mod nodig. |
| Scam link removed | BWAP! Die link was oplichting, dus ik heb hem weggehaald. Klik er niet op. |  |
| Mistyped command | Oe-wiep? Die ken ik niet. Typ !commands, dan doen we alsof dit nooit gebeurd is. | Boep? Die staat niet tussen mijn commando’s. Check !commands voordat je aan mij gaat twijfelen. |

New followers get: *Hoe-wiep! Welkom {naam}, dankjewel voor de follow! Ik hou Wesley wel voor je in de gaten.* If more than three people follow within 10 seconds they share one message, and in a wave of fake followers R2D2 stays quiet.

Wesley’s own emotes go into the lines once the bot account has a sub to the channel. Whether they show up in messages sent by the app is the first thing to test.

## What R2D2 does

R2D2 does everything that is switched on in Linky today. Viewer points are replaced by credits in the game.

| Part | What it does | Who can use it |
| --- | --- | --- |
| Commands | All current Linky commands and their aliases, with a counter for how often each is used | Everyone |
| Managing commands | Add, change, remove or switch off a command from chat, or in the Stream App | Mods and Wesley |
| `!commands` | Types the list of commands in chat; once the website is up, it links to the commands page there | Everyone |
| `!so` | Types another streamer’s link and the game they last played, and plays a random clip of theirs in the overlay | Mods |
| `!title`, `!game` | Shows the title or game; mods can change it | Everyone sees, mods change |
| `!poll` | Starts a Twitch poll | Mods |
| `!permit` | Lets one viewer post links for 60 seconds | Mods |
| Link removal | Removes links, scam links and Discord invites; mods and permitted viewers are skipped | Automatic |
| Thank-yous | Thanks for follows, subs, resubs, gifted subs, donations and raids | Automatic |
| Timers | Socials, sub, follow and Discord reminders, one every 30 minutes in turn | Automatic |

Three rules keep it from filling up chat:

- Each command keeps its cooldown from Linky, mostly 30 seconds. New commands get 10 seconds, and every cooldown can be changed.
- A timer only posts while the stream is live and viewers have typed at least 15 messages since the last one.
- R2D2 only reacts to an unknown command if it looks like a typo of a real one. Commands for chat games, such as `!kukoro`, are ignored.

R2D2 types only in Twitch chat. The only sound it makes on stream is the clip of a shoutout, and it never posts in YouTube chat.

## Wesley’s commands

These are the commands switched on in Linky on January 2, 2027, with R2D2’s version of each. Prices, codes and links stay the same, and `!discord`, `!socials`, `!dono` and `!lurk` keep the lines from the table above.

| Command | Also works with | What R2D2 types |
| --- | --- | --- |
| `!customs` |  | Tuut-tuut! Custom key: {key}. Joinen, ik hou een plekje voor je vrij. |
| `!sac` |  | Bliep-bloep! Gebruik Support-a-Creator code wesleynederpel in de Epic Games Store en in hun games. Ik vroeg ook om een code, maar droids krijgen er geen. |
| `!hypetrain` |  | Tsjoe-tsjoe! Ons hypetrainrecord staat op {record}. W community, en ik heb ook geduwd. |
| `!tripping` |  | Bwoe-oe-oep! Bro tript m volledig: {link}. Ik heb dit uiteraard bewaard. |
| `!lengte` |  | (personal, in the design doc only) |
| `!slay` |  | Wiep-woep! weSLAY |
| `!raid` |  | WESLEY RAID wesley183Raid wesley183Raid wesley183Raid WESLEY RAID wesley183Raid wesley183Raid wesley183Raid WESLEY RAID wesley183Raid wesley183Raid wesley183Raid WESLEY RAID wesley183Raid wesley183Raid wesley183Raid WESLEY RAID wesley183Raid wesley183Raid wesley183Raid WESLEY RAID wesley183Raid wesley183Raid wesley183Raid |
| `!mods` |  | Biep-biep. De mods hier zijn {mods}. W beste mods, na mij. |
| `!leeftijd` |  | (personal, in the design doc only) |
| `!w` |  | Woep! W esley |
| `!l` |  | Bwoeeep. wesLey |
| `!tiktok` | `!tt` | Tik-tik-bliep! Volg Wesley ook op TikTok: {link}. Voor als een hele stream je te lang duurt. |
| `!youtube` | `!yt` | Piep! Volg Wesley ook op YouTube: {link}. Daar kun je Wesley tenminste op pauze zetten. |
| `!instagram` | `!insta` | Klik-bwiep! Volg Wesley ook op Insta: {link}. Nog steeds geen foto’s van mij. |
| `!zingen` |  | La-la-bwiep! Ik ga liegen: Wes kan echt mooi zingen. |
| `!sub` |  | Doe-wiep! Geen ads en wel exclusieve emotes voor €4,99 per maand: {link}. Het hoeft niet, maar het helpt enorm. Doe het via je browser, niet via de Twitch-app. |
| `!wot` |  | Ssst-bliep! Join de Discord van Whispers of Treason: {link}. Zeg maar dat ik je stuur. |

`!dc` also works for `!discord`, and `!donatie` and `!doneren` for `!dono`. Two details are easy to lose, so they move along:

- `!dono` also says that text-to-speech starts at €2,50 and that the savings goal is a new PC.
- `!customs` stays silent while no key is filled in.

`!subgoal` was switched off in the video, so it comes along switched off: *Miauw-bliep! Bij 50 subs gaat Wesley een Hello Kitty-spel spelen. Ik hou de teller persoonlijk in de gaten.*

### The hype train record

`!hypetrain` starts at Linky’s record, level 13 and 86%. R2D2 follows every hype train, and when one ends higher, it saves the new record and tells chat:

*TSJOE TSJOE! Nieuw hypetrainrecord: {record}! W community, ik sta te trillen op mijn wieltjes.*

A higher level wins, and at the same level the higher percentage wins. Trains shared with other channels don’t count, because [Twitch keeps a separate record](https://dev.twitch.tv/docs/api/reference/hype-train#get-hype-train-status) for those. If the record is broken while the app is off, R2D2 gets the new level from Twitch at the next start, but without the percentage, because Twitch doesn’t store that.

### Shoutouts with a clip

A mod types `!so @naam`. Two things happen:

1. R2D2 types: *Fiew-fiew! Ga eens kijken bij {naam}: twitch.tv/{login}. Speelde laatst {game}. Goedgekeurd door mij.*
2. A random clip from that channel plays in the overlay with sound, with the streamer’s name on it, and disappears when it ends.

The clip is picked from the channel’s 100 most watched clips, and never the same one twice in a row. Someone without clips only gets the message. If several shoutouts come at once, the clips play one after another. Mods can stop a clip with `!stopclip`, in case it shows something that doesn’t belong on stream.

The clip gets its own source in OBS, which goes into each scene, so it plays only once and has its own volume slider. It uses [Twitch’s own clip player](https://dev.twitch.tv/docs/embed/video-and-clips/), because downloading clips needs the other streamer’s permission. Whether that player starts by itself with sound in OBS is the first thing to test.

## The game: build your own smuggler ship

Every viewer owns a ship that starts as scrap. They smuggle cargo past the Empire, spend the credits on better parts, and can betray each other. The game never ends.

### One round

1. Someone types `!smokkel`. R2D2 announces the flight, and for 60 seconds others can fly along by typing `!smokkel` too.
2. In that same minute, anyone who isn’t flying can type `!verraad {naam}` to report one pilot.
3. R2D2 posts one message with all the results. The next round can start 5 minutes later.

Each viewer picks one per round: fly or betray. One start message and one result message cover the whole round, whether 3 or 100 people play.

| What happens | Result |
| --- | --- |
| The pilot gets through | Keeps the full cargo, worth 100 to 500 credits on a new ship |
| The pilot gets through, but was betrayed | Pilot and traitor each get half |
| The pilot is caught (30% chance on a new ship) | Loses the cargo, never the ship or saved credits |
| The pilot is caught and was betrayed | The traitor pays a fine of 50 credits for a useless tip |

If several people betray the same pilot, only the first one counts. Viewers who chat also earn a few credits, so everyone can afford a first part.

### Building

`!bouw {onderdeel}` upgrades one of four parts. The first level costs 200 credits, about one good flight, and each next level costs half as much again.

| Part | What each level does |
| --- | --- |
| Laadruim | Cargo is worth 15% more |
| Stoorzender | 2 points less chance of getting caught, down to 10% |
| Schild | Keeps 5% more of the cargo when caught, up to 50% |
| Radar | 1 point more chance of rare cargo, which is worth three times as much |

When all four parts reach level 10, `!bouw schip` trades the ship for a bigger model. The parts start again at zero, but all cargo is worth 25% more for good. There is always a next ship.

In a simulation with 40 rounds per stream, finishing the first ship took about 4 streams for someone who plays every round, and about 14 for someone who plays one in four.

### Leaderboards

`!top` shows the top three of two lists:

- **All time:** the most valuable ships.
- **This stream:** the most credits earned today. It starts at zero every stream, so a new viewer can win it.

The end credits can show the best smuggler and the “Grootste verrader” of the stream.

### Commands and lines

| Command | What R2D2 types |
| --- | --- |
| `!smokkel` | Vrrrm-bwiep! {naam} vertrekt met 12 kratten blauwe melk. Vlieg mee met !smokkel of verklik iemand met !verraad. |
| Result | Brrrt! Sanne komt erdoor met 300 credits, maar Tim heeft de vlucht verraden en pakt de helft. Gezellige community dit. |
| `!bouw laadruim` | Klonk-bliep! Laadruim naar level 4, {naam}. Het begint bijna op een schip te lijken. |
| `!schip` | Biep-boep. {naam}: laadruim 4, stoorzender 2, schild 1, radar 0. Vliegt beter dan het eruitziet. |
| `!top` | Ta-da-bwiep! Top 3: Sanne, Tim, Joris. Ik doe niet mee, dat zou oneerlijk zijn. |

The game runs only while the stream is live, and mods can pause it with `!spel uit`. Credits can’t be bought with money, subs or bits.

## How it is built

R2D2 becomes a part of the Stream App’s live engine, which already reads Twitch chat, subs and DonoLink donations. What is missing is typing in chat, the moderator actions and a Bot screen in the app.

The bot uses its own Twitch account, for example `R2D2_Wesley`, because `r2d2` is taken. Wesley makes that account and gives it moderator in the channel. The name is a setting, so it can change later.

Wesley chose to have the app send the messages for the bot, so R2D2 gets Twitch’s official Chat Bot badge. The other way, sending from the bot’s own login, is simpler but gives [no badge](https://discuss.dev.twitch.com/t/introducing-the-chat-bot-badge-and-chat-identity-for-chatbots/64265).

Permissions needed, from [Twitch’s list](https://dev.twitch.tv/docs/authentication/scopes/):

- **Bot account:** `user:read:chat`, `user:write:chat`, `user:bot`, `moderator:manage:chat_messages`.
- **Wesley’s account:** the current three, plus `channel:read:hype_train`, `moderator:read:followers`, `channel:bot`, `channel:manage:broadcast` and `channel:manage:polls`. This means logging in to Twitch once more in the app.

Reading chat stays on the connection the app has now. Logins are stored encrypted on the PC, like the existing ones. Commands, lines and counters go in the app’s existing database.

The Bot screen shows whether R2D2 is connected, the commands, the lines per moment and the timers. It also has a test mode, in which messages appear in the app and not in chat.

R2D2 is only awake while the Stream App runs on the streaming PC.

## Switching over from Linky

Linky stays on until R2D2 has done a full stream without problems.

1. Build the bot and copy over Linky’s commands, so nothing has to be typed again.
2. Try everything in test mode.
3. Do one stream with R2D2 on. Linky’s commands, timers, thank-yous and link removal are switched off, so chat never gets two answers.
4. If something breaks, switch Linky’s parts back on.
5. Linky keeps only its viewer points until the ship game is live. After that Linky can go.

The bot is built first and the game second, so R2D2 can already run while the game is being made. Song requests and giveaways are not part of this design.

## Choices to check

Claude filled these in. Wesley can change any of them:

- Timers wait for 15 viewer messages and only run while live.
- Viewer points stay in Linky until the game is ready, and don’t carry over: everyone starts with the same scrap ship.
- The game’s prices, odds and waiting times are starting values. They can be changed in the app after a few streams.
- New on January 2: R2D2’s versions of the Linky commands, shared hype trains not counting, clips from the 100 most watched, and !stopclip.
