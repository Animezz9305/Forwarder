# Live Forward Bot - setup

1. @BotFather par /newbot karke token lo.
2. Apna numeric user ID lo (jaise @userinfobot se).
3. Bot ko source aur sabhi target channels me **admin** banao (target me "Post Messages" permission).
4. VPS ya PC par chalao (Python 3.10+):

       pip install -r requirements.txt
       export BOT_TOKEN="aapka_token"
       export OWNER_ID="aapka_id"
       python3 bot.py

   Windows PowerShell: `$env:BOT_TOKEN="..."` aur `$env:OWNER_ID="..."`

5. Bot me /start → Create Task
   - 1 source, 3 target: `-100SOURCE -100T1 -100T2 -100T3`
   - 1 source, 1 target: `-100SOURCE2 -100T4`

Channel ID: channel ki post ka link copy karo. `t.me/c/1234567890/5` ho to ID `-1001234567890`.

Settings `tasks.json` me save hoti hain. Token kisi ko mat dena.
