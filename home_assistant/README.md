# Home Assistant

Config-as-code for my Home Assistant install, plus `hactl`, a small Python CLI
for the HA API and for syncing config to and from the HA host.

```
home_assistant/
├── config/               # mirrors HA's /config directory
│   ├── configuration.yaml
│   ├── automations.yaml  # UI-managed (edited in HA, pulled back with `hactl pull`)
│   ├── scripts.yaml      # UI-managed
│   ├── scenes.yaml       # UI-managed
│   ├── packages/         # hand-written features, one file per area/feature
│   ├── custom_templates/ # Jinja macros shared by packages (see Alerts)
│   ├── custom_components/lan_watch/  # our own passive network listener (see LAN Watch)
│   ├── dashboards/       # dashboards in YAML mode (see Dashboards)
│   └── secrets.example.yaml
├── src/hactl/            # CLI + API client
└── tests/
```

## Setup

```sh
cd home_assistant
make install                      # creates .venv with hactl + dev tools
cp .env.example .env              # fill in HA_URL, HA_TOKEN, HA_SSH
cp config/secrets.example.yaml config/secrets.yaml   # real values; git-ignored
.venv/bin/hactl ping
```

Create the token in HA under **Profile → Security → Long-lived access tokens**.

## Workflow

1. Edit YAML under `config/` (prefer new files in `config/packages/`).
2. `make lint test`, plus `make check-config` if a container engine is available
   (podman by default; `make check-config CONTAINER=docker` for docker). The HA config
   check also runs in CI on every PR that touches `home_assistant/`.
3. Deploy with `make deploy`, which runs `hactl deploy --dry-run` and then `hactl deploy`.
   This rsyncs `config/` to the host, has HA validate it, and reloads
   (`make deploy ARGS=--restart` for a full restart).
4. If you edited automations, scripts or scenes in the HA UI, run `hactl pull` and commit the diff.

Deploy never deletes files on the host and never copies `secrets.yaml`
(pass `--include-secrets` to do that), `.storage/` or the database.

## `hactl` commands

| Command | What it does |
| --- | --- |
| `hactl ping` | Check connectivity and show the HA version |
| `hactl states [--domain light] [--unavailable] [--json]` | List entity states |
| `hactl call light.turn_on --data '{"entity_id": "light.kitchen"}'` | Call a service |
| `hactl check` | Validate the config on the host |
| `hactl reload [--restart]` | Check, then reload all YAML (or restart) |
| `hactl deploy [--dry-run] [--no-reload] [--restart] [--include-secrets]` | Push `config/` to the host |
| `hactl pull [--dry-run]` | Fetch UI-edited automations, scripts and scenes |
| `hactl backups pull [--dry-run] [--stale-after HOURS]` | Copy HA's backups off the host and keep them here |

## Backups

Only `config/` is in git. `.storage` (entities, areas, dashboards, the Matter fabric),
`secrets.yaml`, HACS and `custom_components/` are not, and none of it is reconstructable
from this repo — so the backups are the real safety net, not the git history.

HA OS runs off eMMC/SD, and its only backup agent (`hassio.local`) writes to that same
card. Two layers, so a copy survives the card:

1. **HA creates one weekly**, Sunday at 04:15, to `hassio.local`, database and all add-ons
   included, keeping 3 copies (about three weeks). Configured under Settings → System →
   Backups. `sensor.house_alerts` warns when the newest is over 8 days old.
2. **Another machine pulls them off** with `hactl backups pull`, into
   `~/backups/home-assistant` (override with `HA_BACKUP_LOCAL`).

The pull never deletes. HA prunes the host to 3 copies; the local side keeps every backup
it has ever seen, which is the whole point of the second layer. It also exits non-zero
when the newest backup is older than `--stale-after` (default 48h; pass 192 for the weekly
schedule) — a schedule that quietly stops is the failure that actually happens, and this
makes it loud.

The pull currently runs on the Windows desktop, from the Ubuntu (WSL) clone at
`~/projects/dev_tools`, into `D:\Backups\home-assistant`. A Task Scheduler task named
"Home Assistant backup pull" starts it every Sunday at 10:00, or at the next logon if the
PC was off, and appends to `pull.log` in that folder:

```
wsl.exe -d Ubuntu -- bash -lc "cd ~/projects/dev_tools/home_assistant && .venv/bin/hactl backups pull --stale-after 192 >> /mnt/d/Backups/home-assistant/pull.log 2>&1"
```

On a Linux box, the units in `systemd/` do the same job (they run daily, which is harmless
with a weekly backup):

```sh
ln -s "$PWD"/systemd/hactl-backup-pull.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now hactl-backup-pull.timer
systemctl --user list-timers hactl-backup-pull.timer
```

They assume this repo is at `~/projects/dev_tools`. The timer needs
`loginctl enable-linger "$USER"` to run while you are not logged in.

Backups are unencrypted, so the tars contain `secrets.yaml` and long-lived tokens in the
clear. Keep the folder they land in out of anything that syncs to the cloud.

Both copies are in the same house, which covers a dead SD card but not fire or theft. An
off-site leg is still missing. HA's built-in Google Drive location was tried and set aside
(it needs your own Google Cloud OAuth client); its OneDrive location, or Home Assistant
Cloud, are the simpler routes, and either wants backup encryption switched on first.

## Dashboards

Overview is edited in the HA UI and lives in `.storage`, so only the backups hold it.
The rest are in YAML mode, registered under `lovelace:` in `configuration.yaml`.

Only one of them, **Home** (`config/dashboards/family.yaml`, URL `/family-home`), is in
the sidebar. It is organised by room and ends in a "More" section that opens the others,
so there is one place to start instead of a sidebar entry per topic. A new dashboard
should be registered with `show_in_sidebar: false` and get a tile under "More"; a
single-view one should also set `subview: true` and `back_path: /family-home/home` so its
header has a back arrow. The ones opened from Home:

- Monitoring Hub (`config/dashboards/monitoring-hub.yaml`) is for the house itself:
  climate, air quality, appliances.
- Network (`config/dashboards/computers-network.yaml`, URL `/computers-network`) lists the
  devices on the home network. Anything about computers or the network goes here, not on
  the hub.
- Kitchen (`config/dashboards/kitchen.yaml`, URL `/kitchen-hub`) holds the Use soon and
  Shopping lists, a tab each. Anything about food or groceries goes here; see
  "Kitchen lists" below.

### Household dashboards

Four phone dashboards, one per kind of person, so each phone opens to what its owner
needs. The last three are not in the sidebar; Home's Household page links to them. They are named for roles, not people, because this repo is public.

| Dashboard | URL | For |
| --- | --- | --- |
| Home (`dashboards/family.yaml`) | `/family-home` | the adults who run the house |
| DADU (`dashboards/dadu.yaml`) | `/dadu-stay` | whoever is staying in the DADU |
| Helping out (`dashboards/helping-out.yaml`) | `/helping-out` | grandparents and sitters |
| Guest (`dashboards/guest.yaml`) | `/guest-welcome` | visitors, on a screen in the house |

Each person signs in with their own regular (non-administrator) user and picks their
dashboard under their profile → **Dashboard** on that phone. This is tidiness, not access control: Home
Assistant cannot limit a user to certain devices.

`packages/household.yaml` holds what the four share: the "DADU in use" switch behind the
**I'm here** / **Heading out** buttons, and text helpers for phone numbers, the address,
the guest Wi-Fi and house notes. Those are typed on Home's Household page and stay in Home
Assistant; a card for an empty helper is hidden. It also has the scripts behind Home's
one-tap **Goodnight** and **Lights off** buttons.

Edit the file, deploy, then pick **Refresh** from the dashboard's menu; the UI editor is
disabled for these. A newly registered dashboard only appears after a restart
(`make deploy ARGS=--restart`). Utilities is deliberately not here:
its charts hardcode the household's utility usage and this repo is public.

Adding a YAML dashboard under a URL that a UI-managed one already uses needs a restart,
after which the YAML one wins and HA logs that the stored one could not be registered.
Delete the stored copy under Settings → Dashboards once the YAML one looks right.

## LAN Watch

A passive list of every device on the home network, with an alert when one shows up that
has never been seen before. It is written here (`config/custom_components/lan_watch/`),
runs inside Home Assistant on the Home Assistant box, and installs nothing on any computer.

It only listens, and sends nothing. Two kinds of broadcast reach every machine on the
network, and it reads those:

- **ARP**: every active device regularly asks "who has the router's address?", which gives
  its hardware (MAC) address and IP address.
- **DHCP requests**: a device sends one when it joins, which adds the name it gives itself.

`sensor.lan_devices` holds the list (state: devices seen in the last 24 hours). The
"Devices on the network" card on the Network dashboard shows it. For the first
24 hours everything is taken as belonging to the house; after that a new device raises one
House Alert, stays marked new for a day, and then is simply part of the list. Both periods
are set in `packages/lan_watch.yaml`. The list itself lives in `.storage/lan_watch` on the
host, never in this repo.

What it cannot do:

- See what any device sends to the internet. The router keeps that to itself, so this is a
  "who is here" monitor, not a "what are they doing" one. Seeing destinations would take a
  mirroring switch between the modem and the router, and even then not per device.
- Recognise a device that changes its hardware address. Phones and tablets use a made-up
  ("private") address per network, marked 📱 on the card. It normally stays the same for
  this network, but a phone whose network settings were reset comes back as a new device.
- Name a device that has not rejoined since the listener started. Names arrive with DHCP
  requests, so a device shows as an address until its next join, usually within a day.

The code changes only with a restart (`make deploy ARGS=--restart`); a reload is enough for
the alert rule in `custom_templates/lan_watch.jinja`. The sensor's `listening` attribute
says which of ARP and DHCP it managed to open; if one is missing, the Home Assistant log
has a "LAN Watch cannot listen" line saying why.

## Kitchen lists

`packages/kitchen.yaml` keeps two lists, each with its own tab on the Kitchen dashboard
(`/kitchen-hub`). The Home dashboard has shortcut tiles that open them:

- **Use soon** (`todo.use_soon`): perishables with a use-by date. `sensor.kitchen_eat_first`
  counts the ones two days from their date or closer, which puts an **Eat first** tile on
  the Family page and sends one notification at 4 pm when something is due today or
  tomorrow. Something added by hand with no date gets four days. Ticked items are cleared
  overnight.
- **Shopping** (`todo.shopping_list`): Home Assistant's own shopping list.

Nothing outside the house can reach Home Assistant, so the lists are filled and read
through one Google Sheet. Every hour the package reads new rows from its **Feed** tab
(`Item | Use by | Note`, one row per delivered perishable) and **Inbox** tab
(`List | Action | Item | Due | Note`, where List is `shopping` or `use soon` and Action is
`add`, `done`, `remove` or `clear`). Whenever a list changes it appends the whole list as
one row to the **In kitchen** or **Shopping list** tab, so the newest row there is the
list as it stands. Rows in Feed and Inbox are handled once and must only ever be added,
never deleted or reordered.

One-time setup, all in the Home Assistant UI:

1. Settings → Devices & services → Add integration → **Local to-do**, named `Use soon`.
   The lists and the dashboard work from here on; the rest only adds the sheet.
2. Add integration → **Google Sheets** (it needs the Google Cloud OAuth client the Nest
   integration already uses, with the Sheets and Drive APIs enabled). It creates a
   spreadsheet called "Home Assistant" and can read and write that one document only.
3. In that spreadsheet add the four tabs above, with the header rows shown for Feed and
   Inbox. Feed can be a formula that imports from wherever the receipts are kept.
4. Copy the integration entry's id (the `config_entry=` part of its page address under
   Devices & services) into **Kitchen sheet link** (`input_text.kitchen_sheet_entry`)
   under Settings → Devices & services → Helpers. The id is typed there because this repo
   is public; while the helper is empty nothing talks to the sheet.

## Getting config onto the host

- **Any install type (default):** `hactl deploy` uses rsync over SSH. It needs `rsync` on
  both ends. On HA OS, install the *Advanced SSH & Web Terminal* add-on and add `rsync`
  to its packages.
- **HA OS alternative:** the *Git pull* add-on can pull this repo directly. HA expects
  the repo root to be `/config`, though, and this config lives in `home_assistant/config/`.
  To use it, split the config into its own repo or add a sync step.
