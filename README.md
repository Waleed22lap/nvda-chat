# Patron Chat (NVDA add-on, formerly NVDA Chat)

An NVDA add-on (Patron Chat) to chat with other NVDA users: text messages, files (up to 1 GB), voice messages and voice calls,
with accounts, contacts, groups, read receipts and a public NVDA Community chat.

Een NVDA-add-on om te chatten met andere NVDA-gebruikers: berichten, bestanden, spraakberichten en bellen.

- `addon/` - the add-on source (NVDA global plugin)
- `server.py` - the chat server (runs on Render, database on Neon PostgreSQL)
- `i18n/` - translations (English, Arabic), `tools/` - build scripts

Build: `python tools/bouw_addon.py`. Pushing to `main` builds the add-on and creates a GitHub release.

Keys: NVDA+Shift+M opens the chat window, NVDA+Shift+L reads the last message.

License: MIT
