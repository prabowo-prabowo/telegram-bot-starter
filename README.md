# Telegram Bot Starter

A small, working Telegram bot in pure Python (standard library only — no
pip installs). Long polling, inline keyboard menu, FAQ answers from a JSON
config, subscriber broadcasts, and a simple anti-spam link filter.
Subscribers are stored in SQLite.

Built as proof of work by [Prabowo Prabowo](https://prabowo-prabowo.github.io/)
— freelance web developer (websites, Telegram bots, automation, smart
contracts).

## Features

- `/start` and `/help` with an inline keyboard menu
- `/faq` — browse questions, or just type a question and the bot matches it
  to the FAQ by keywords (`faq.json`, edit freely)
- `/subscribe` / `/unsubscribe` — broadcast list, stored in SQLite
- `/broadcast <message>` — admin-only, sends to all subscribers
- Anti-spam: messages containing links outside your allowed domains are
  deleted with a warning

## Quick start

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy the token.
2. Run it (Python 3.10+):

   ```bash
   BOT_TOKEN=123456789:your-token-here python3 bot.py
   ```

   **Never commit the token.** It is read from the environment only.
   See `.env.example` for all settings.

3. Message your bot `/start`.

### Optional settings (environment variables)

| Variable          | Purpose                                                        |
| ----------------- | -------------------------------------------------------------- |
| `BOT_TOKEN`       | BotFather token (required)                                     |
| `ADMIN_IDS`       | Comma-separated Telegram user ids allowed to `/broadcast`      |
| `ALLOWED_DOMAINS` | Comma-separated domains exempt from the anti-spam link filter  |
| `FAQ_FILE`        | Path to FAQ JSON (default `faq.json`)                          |
| `DB_FILE`         | Path to SQLite file (default `subscribers.db`)                 |

To find your Telegram user id, message [@userinfobot](https://t.me/userinfobot).

## Editing the FAQ

`faq.json` is a list of entries:

```json
{
  "faq": [
    {
      "question": "How much does it cost?",
      "keywords": ["price", "cost", "how much"],
      "answer": "From $49..."
    }
  ]
}
```

A message is matched to the entry with the most keyword hits. Restart the
bot after editing.

## Tests

Logic (FAQ matching, anti-spam, menus, subscriber store, update handling)
is unit-tested without any network access or real token:

```bash
python3 -m unittest discover -s tests -v
```

## How it works

`handle_update()` is pure logic: it turns a Telegram update into a list of
actions (send message / broadcast / delete). The polling loop in `main()`
executes those actions against the Bot API using `urllib`. That split is
what makes the whole bot testable offline.

## License

MIT — see [LICENSE](LICENSE).
