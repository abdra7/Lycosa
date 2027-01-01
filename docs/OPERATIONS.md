# Back up, update, go back

## What to keep

Everything the controller knows is in one place:

| Setup | Place |
|---|---|
| Desktop app | the data folder, shown under *Settings → This computer → Data* |
| Docker | the volumes `postgres_data`, `qdrant_data` and `api_data` |

The database alone is not enough. The key that decrypts your provider keys, and
`secrets.json` (desktop), are files next to it. **Without them the stored provider
keys are lost** and you have to enter them again.

## Back up

- **Desktop, complete:** close Lycosa, copy the whole data folder, start it again.
- **Desktop, quick:** *Settings → This computer → Back up now* writes the database only into
  `backups/` and keeps the newest five. The app does this by itself before a new
  version changes the database. A test build with the same version number does not:
  press the button first.
- **Docker:** `docker compose -f infra/docker-compose.yml stop`, then copy the
  volumes.

## Update

1. Back up.
2. Desktop: press *Update now* on the card of the new version ([updates](GUIDE.md#updates)), or
   install it over the old one. Docker: pull and build the new images. The database changes run
   at the next start.
3. Update `lycosa-agent` on the other computers when you like. An older agent keeps
   working with a newer controller, and the other way round; new features need both.

## Go back to an older version

**An older version can't open a database that a newer one has changed**, so the
data goes back together with the program:

1. Close Lycosa (or stop the containers).
2. Put the complete copy from before the update in place of the data folder or volumes.
3. Install the older version and start it.

What happened after that copy is lost. Every database change also has a step back
(`alembic downgrade <revision>`, run with the **newer** version's code before you
install the older one). It drops the columns and tables that the newer version
added, with what is in them. Use it only when there is no copy.

## Known limits

- **No sandbox** for commands and MCP tools of agents; see
  [What a Lycosa agent may do](AGENT_PERMISSIONS.md).
- **Plain HTTP between computers.** Use Lycosa in a network you trust, or put a
  reverse proxy with TLS in front of the controller.
- **macOS and Linux:** the app is built and started there by the automatic checks,
  but nobody has used it there day to day. Windows is where it is used for real.
- **NVIDIA, AMD and Apple graphics:** the detection is tested with recorded data, not
  on such machines.
- **The installers have no certificate of Windows or Apple**, so Windows warns about an unknown
  publisher. The signature that an update from inside the app needs is another one: Lycosa's own.
- **The audit log grows without end.** There is no setting to remove old entries.
- **Changing how a collection is searched** (its embedding) means adding its documents
  again.
- **Single documents** can't be removed from a collection, only the whole collection.
- **Sign-ins to subscriptions** can't be renewed in place: disconnect and connect.
- **A ChatGPT plan** may need a new sign-in after about an hour. Lycosa renews it by
  itself, but that isn't tested with a real account yet.
