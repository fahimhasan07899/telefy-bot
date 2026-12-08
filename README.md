# ☁️ Telefy-style Telegram Cloud Bot

Facebook video-ta (Agent Hunter, Telefy Cloud) je idea-ta dekhiyeche —
Telegram-ke Google Photos / Drive-er moto unlimited cloud banano —
setar bot version. Video-te ja chilo: folder, original-quality upload,
gallery, search, favourite, Private Vault, multi-device sync.

Ei bot-e ja ache:
- 📁 Folder: `/newfolder`, `/folders`, `/setfolder`
- 🖼️ Gallery: `/gallery` (mash onujayi), `/recent`, `/bytype photo|video|document|audio`
- 👥 Manush: `/tag <id> <naam>`, `/people`, `/person <naam>` — chehara
  chena jay na bole naam nije tag korte hoy
- 🔗 Chat = Folder: `/link <folder>`, `/link <chat> <folder>`, `/links`,
  `/unlink` — forward kora file link kora folder-e jay, link na thakle
  je chat theke forward hoyeche oi naam-e folder hoy
- 💾 Auto-backup: `/autobackup on|off`, `/backup Camera|WhatsApp|Screenshots|Downloads`
- 🔗 Share: `/share <id>`, `/shares`, `/unshare <token>` — Telegram deep link
- ⬆️ Upload: photo / video / document / audio pathalei save hobe
- 🔍 Khujo: `/search`, list: `/files`, abar pao: `/get <id>`
- ⭐ Favourite: `/fav <id>`
- 🔒 Private Vault: `/vault <PIN>` (recovery key dey), `/unlock <PIN>`,
  `/recover <recovery-key>`, `/lock`
- 🔄 `/sync`, ⭐ `/pro` — multi-device ar Pro somporke tothyo
- 📊 `/stats` — koto file, koto MB

Ja nei (bot diye same vabe hoy na): automatic face recognition
(bodle manual tag), phone-er folder theke nije nije auto-backup
(tumi file pathalei backup hobe), desktop sync (Telegram-er
baire alada sync nei), Telegram chara browser-e download-er
share-link, fingerprint unlock.

## Notun command-er byabohar

- Gallery: `/gallery` mash onujayi sajay, `/recent` shesh 10 ta dekhay,
  `/bytype video` shudhu video dekhay.
- Manush: `/tag 3 Amma` — file #3-e Amma tag koro, `/person Amma`
  diye Ammar sob file pabe.
- Chat = Folder: onno chat theke file forward korle bot oi chat-er
  naam-e folder banay. `/link Wedding Photos` dile sob forward kora
  file Wedding Photos-e jabe; `/link Movies Channel Movies` dile
  shudhu Movies Channel theke forward kora file Movies folder-e jabe.
- Auto-backup: `/backup Camera` dile "Backup - Camera" folder hoy ar
  seta current hoy. `/autobackup on` thakle photo/video "Auto Backup
  YYYY-MM" folder-eo save hobe — kintu phone-er folder theke bot
  nije file ante pare na, tumi pathate hobe.
- Share: `/share 3` dile `https://t.me/<bot>?start=share_<token>`
  link pabe — link khulte Telegram lagbe. `/unshare <token>` dile
  link bondho hoy. Vault-er file share kora jay na.
- Vault: `/vault 1234` dile ekta recovery key dekhabe — ekbar-i
  dekhabe, jotno kore rekho. PIN bhulle `/recover 1234-5678-9012`
  diye vault khulbe. Bot key-ta rakhe na, shudhu tar hash rakhe.

## Chalano — 3 step, 5 min

1. Telegram-e **@BotFather** khulo → `/newbot` → naam dao → token pabe
   (token-ta `123456:ABC...` erokom dekhte).
2. Terminal-e:
   ```bash
   cd telefy-bot
   TELEGRAM_BOT_TOKEN=tomar-token-ta python3 bot.py
   ```
   Kono `pip install` lagbe na — shudhu Python 3.10+.
3. Telegram-e nijer bot-ke `/start` likho, tarpor ekta photo pathao.
   Folder banate: `/newfolder Wedding Photos`, tarpor
   `/setfolder Wedding Photos`.

Token-ta `.env` file-e rakhte chaile `.env.example` dekho.
**Token kauke dio na** — eta diye je keu tomar bot chalate parbe.

## 24 ghonta chaliye rakhte chaile (optional)

- Computer bondho hole bot-o bondho hobe. Sob somoy cholte hole
  Render / Railway / ekta choto VPS-e `python3 bot.py` chalate hoy,
  ar `TELEGRAM_BOT_TOKEN` environment variable hishebe dite hoy.
- File Telegram-ei thake — bot shudhu `file_id` rakhe `cloud.db`-te.
  Tai bot bondho thakleo file haray na, ar original quality thake.

### Render-e deploy — Webhook version (free)

- Ei folder-e ekhon `webhook_bot.py` ache, ar `render.yaml` ekta
  free Web Service hishebe sajano. Polling bot (`bot.py`) free-te
  cholbe na, kintu webhook bot cholbe — karon Telegram message
  asle Render-ke POST kore, ar setai inbound traffic hishebe
  service-ta jagiye tole.
- Deploy step:
  1. Code-ta GitHub-e push koro (`.gitignore` e `cloud.db` ache,
     tai database GitHub-e jabe na).
  2. Render-e giye New > Web Service, GitHub repo select koro.
     `render.yaml` thekei setting asbe: free plan, start command
     `python3 webhook_bot.py`, health check `/`.
  3. Environment-e `TELEGRAM_BOT_TOKEN` add koro
     (token chat-e likho na, Render-er dashboard-e bosao).
  4. Prothom deploy hoye gele Render je URL dibe (jemon
     `https://telefy-bot.onrender.com`), seta `WEBHOOK_URL`
     hishebe environment-e add koro, tarpor Manual Deploy > Deploy
     latest commit dao. Deploy-er somoy server nijei Telegram-ke
     janiye dey je update `<URL>/webhook`-e pathate hobe.
  5. Telegram-e bot-ke `/start` diye test koro.
- **Sotti kotha — Render free-r limit:**
  - 15 min kono message na asle service ghumiye jay. Porer
    message asle jagte pray 1 min lage, tai reply aste deri
    hote pare. Kono message haray na — Telegram update pathiye
    rakhe, service jagle bot seta process kore.
  - Free service-e persistent disk nei, tai restart / redeploy
    hole `cloud.db` harate pare — mane folder ar file-er list
    muche jete pare. File-gulo nije Telegram-e thake, kintu
    bot-er list-ta thake na. Tai list-ta niyomito backup rakha
    bhalo, ba alada database use kora bhalo.
  - Mase 750 free instance hour — ekta service-er jonno etai
    jothesto, kintu free plan bodle jete pare, Render-er site-e
    ekhonkar plan check koro.
  - Sotti 24 ghonta, ghum chara chalate paid worker (age
    $7/month chilo) ba alada database-i safe rasta.
- **Polling version (paid worker):** `bot.py` diye chalate chaile
  Render-e Background Worker lagbe, free-te na. `render.yaml`
  ekhon webhook-er jonno sajano — worker chaiyele `type: worker`,
  `plan: starter`, `startCommand: python3 bot.py` korte hobe,
  ar `healthCheckPath` uthiye dite hobe.

## File-gulo

- `bot.py` — puro bot (stdlib only), polling version
- `webhook_bot.py` — webhook version, Render free Web Service-er jonno
- `render.yaml` — Render free Web Service-er setting
- `cloud.db` — bot chalale nije toiri hobe (tomar folder + file list)
