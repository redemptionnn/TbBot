================================================================================
         TRUSTBRIDGE ESCROW BOT — NÁVOD NA VYTVORENIE A SPUSTENIE
================================================================================

1. VYTVORENIE OFICIÁLNEHO BOTA NA DISCORDE (3 MINÚTY)
--------------------------------------------------------------------------------
1. Choď na stránku: https://discord.com/developers/applications
2. Prihlás sa svojím Discord účtom a klikni vpravo hore na "New Application".
3. Pomenuj aplikáciu napríklad: "TrustBridge Escrow" alebo "TrustBridge Guard".
4. V záložke "General Information":
   - Nahraj ako App Icon tvoje oficiálne biele TB logo (TrustBridge_Official_Logo_Final.png).
   - Do Description napíš: "Official TrustBridge Escrow & Reputation System."
5. V ľavom menu klikni na záložku "Bot":
   - Klikni na "Reset Token" -> potvrď -> skopíruj si ten dlhý kód (Token).
   - POZOR: Nikomu tento token neukazuj! Kto má token, ovláda bota.
6. V záložke "Bot" zoscrolluj nižšie na "Privileged Gateway Intents":
   - Pre istotu môžeš zapnúť "Message Content Intent" (ak chceš používať núdzový príkaz !sync).

2. POZVANIE BOTA NA TVOJ SERVER
--------------------------------------------------------------------------------
1. V ľavom menu klikni na "OAuth2" -> "URL Generator".
2. V tabuľke "SCOPES" zaškrtni dve políčka:
   [x] bot
   [x] applications.commands
3. Nižšie v "BOT PERMISSIONS" zaškrtni:
   [x] Administrator (alebo View Channels, Send Messages, Embed Links, Attach Files, Read Message History, Mention Everyone)
4. Úplne dole sa ti vygeneruje odkaz ("Generated URL"). Skopíruj ho, otvor v prehliadači a pozvi bota na server TrustBridge.

3. SPUSTENIE BOTA
--------------------------------------------------------------------------------
1. V tomto priečinku otvor súbor ".env" (napr. v Poznámkovom bloku).
2. Prepíš text SEM_VLOZ_SVOJ_DISCORD_BOT_TOKEN na tvoj skopírovaný token (bez medzier a úvodzoviek).
   Príklad:
   DISCORD_TOKEN=MTIzNDU2Nzg5MDEyMzQ1Njc4.Gabcde.xyz123...
3. Ulož súbor ".env".
4. Dvakrát klikni na súbor "start_bot.bat".
5. Otvorí sa čierne okno a po 2 sekundách vypíše:
   "Logged in as TrustBridge Escrow..."

4. PRVÉ NASTAVENIE NA DISCORDE
--------------------------------------------------------------------------------
Keď bude bot online, choď do Discordu a zadaj tieto príkazy:
1. /set-vouch-channel channel:#vouches-and-proofs
   (Všetky vouche od ľudí bude bot automaticky a čisto posielať sem!)
2. /set-min-account-age days:7
   (Zabráni novým alt účtom mladším ako 7 dní písať falošné vouche. Na testovanie môžeš dať 0 a potom vrátiť na 7.)

5. ZOZNAM VŠETKÝCH PRÍKAZOV
--------------------------------------------------------------------------------
Pre členov (v #bot-commands / v tickete):
- /vouch        -> Pridá overené hodnotenie (len v odomknutom tickete)
- /verify-mm    -> Overí, či je daná osoba alebo Discord ID skutočný Official Middleman
- /check-user   -> Ukáže vek účtu, počet obchodov, rating a rizikový profil člena
- /fee-calc     -> Vypočíta presný escrow poplatok podľa sumy obchodu
- /profile      -> Ukáže štatistiku Middlemana / Tradera (počet vouchov, objem, posledné recenzie)
- /leaderboard  -> Rebríček TOP 10 členov s najvyššou reputáciou

Pre teba (LEN Owner / Server Owner):
- /vouch-console         -> Pošle do tajného kanála (#🧐-vouch) stály panel s tlačidlom "Create & Send Vouch"
- /custom-vouch          -> Rýchly Owner príkaz na vytvorenie a poslanie identického vouchu do ľubovoľného kanála
- /setup-stats-channels  -> Vytvorí hore na serveri uzamknuté štatistické kanály (Members, Verified Deals, Volume)
- /refresh-stats         -> Okamžite aktualizuje štatistické kanály
- /remove-stats-channels -> Zmaže štatistické kanály
- /set-commands-channel  -> Obmedzí verejné príkazy bota len na #🤖・bot-commands
- /set-trader-roles      -> Nastaví roly pre auto-prideľovanie (1 trade = Verified Trader, 10 = VIP Trader)
- /sync-trader-roles     -> Spätne pridelí Verified / VIP Trader roly všetkým existujúcim traderom
- /set-mm-info           -> Nastaví kolaterál a platobné metódy pre /verify-mm
- /reset-user-vouches    -> Vymaže všetky vouche konkrétneho člena z DB, profilu aj leaderboardu (aj správy v Discorde)
- /reset-all-vouches     -> Vymaže VŠETKY vouche na serveri (potvrdenie: RESET) + reštartuje #ID a leaderboard
- /delete-vouch          -> Zmaže jeden konkrétny vouch podľa #ID (aj správu v Discorde)
- /set-owner-role        -> Nastaví exkluzívnu Owner rolu pre všetky admin príkazy bota
- /set-middleman-role    -> Nastaví rolu, ktorá môže v tickete spúšťať /unlock-vouch
- /set-ticket-category   -> Nastaví kategóriu pre aktívne escrow tickety
- /set-vouch-mode        -> Režim vouchovania: strict (Ticket + /unlock-vouch), ticket_only, anywhere
- /set-vouch-channel     -> Nastaví kanál pre vouche (#⭐・vouches-and-proofs)
- /set-deal-log-channel  -> Nastaví kanál pre audit logy (#📊・deal-logs)
- /set-min-account-age   -> Nastaví minimálny vek účtu pre anti-spam
- /say / /embed          -> Pošle správu alebo embed cez bota do vybraného kanála

Pre Middlemanov (v tickete):
- /unlock-vouch         -> Po úspešnom obchode v tickete odomkne vouchovanie (max 1 vouch na osobu za ticket) a pridá tlačidlo "⭐ Leave Verified Vouch"

6. NASTAVENIE TAJNÉHO KANÁLA (SECRET VOUCH CONSOLE)
--------------------------------------------------------------------------------
1. Na svojom Discord serveri vytvor súkromný kanál (napr. #vouch-console).
2. V nastaveniach kanála (Edit Channel -> Permissions) zakáž pre @everyone právo
   "View Channel" (nikto okrem teba/adminov ho neuvidí).
3. V tom kanáli napíš príkaz: /vouch-console
4. Bot tam natrvalo vloží ovládací panel s tlačidlom "➕ Create & Send Vouch".
   (Funguje aj po reštarte bota.)
5. Klikni na tlačidlo, vyber ľubovoľný cieľový kanál, prípadne meno používateľa /
   trade info / hodnotenie / komentár a potvrď. Vouch bude vyzerať na 100 %
   rovnako ako originál z /vouch.

7. AKO HO NECHAŤ BEŽAŤ 24/7 (AJ KEĎ VYPNEŠ PC)?
--------------------------------------------------------------------------------
Kým ti beží "start_bot.bat" na tvojom PC, bot je online. Ak vypneš počítač, bot sa vypne.
Keď ho budeš chcieť mať online nonstop 24/7:
- Stačí nahrať tieto 3 súbory (bot.py, db.py, requirements.txt) na lacný Discord Bot Hosting (napr. SparkedHost, PebbleHost za ~1-2 €/mesiac, alebo Railway / Render / vlastné VPS).
================================================================================
