# Aqua Dumbrăvița (apă-canal) for Home Assistant

Balance, invoices (with PDFs), payments, water meter index and monthly consumption from the
Aqua Dumbrăvița customer portal (emsys "self_utilities"), plus the meter-index window
(days **5–25**), reminders and a one-tap link to pay. Read-only: it never pays and never sends
an index by itself.

## Signing in: you log in, Home Assistant does the rest

The portal's login sits behind a human check, so this integration **never logs in by itself
and never tries to get past the check**. Instead it reuses a session that **you** open:

**Recommended — the Home Assistant browser (works from your phone, nothing to install on it)**

1. Add the add-on repository **https://github.com/alexbelgium/hassio-addons** to Settings →
   Add-ons → Add-on store → ⋮ → Repositories, and install the **chromium** add-on. It runs a
   normal desktop Chromium inside Home Assistant, opened from the sidebar (Ingress).
   Turn its published ports (3000/3001) off in the add-on's Network settings: through
   Ingress it is protected by your Home Assistant login, on those ports it is not.
2. Copy the **HA Session Bridge** extension (`ha-session-bridge-extension` in this project) to
   `/share/ha-session-bridge`, put your bridge addresses in its `config.js` (`PRESET`, see that
   README; use `http://172.30.32.1:8123/api/webhook/<id>` — the add-on cannot resolve
   `homeassistant`), add `http://172.30.32.1:8123/*` to its `host_permissions`, and set the
   add-on option `env_vars`: `CHROME_CLI = --load-extension=/share/ha-session-bridge
   --disable-features=DisableLoadExtensionCommandLineSwitch`. Restart the add-on.
3. When a read is due, the integration fires `aqua_dumbravita_session_expired`; the extension sees
   that the integration needs a session and opens the portal's login page in that browser by
   itself. You open **chromium** from the sidebar (or the notification), log in, done: the
   extension hands the session over and closes the tab. On a phone use the fill page below.

**From a phone** (the Home Assistant browser is a picture streamed by Selkies, so the phone's
keyboard, password manager and clipboard don't reach it):

- **Fill page (recommended).** The login notification's **Completează login** button (and the
  event's `fill_url`) opens a small Home Assistant page with two native fields, so your phone's
  password manager autofill or a normal paste works there. **Send** hands the two values to the
  extension (kept only in Home Assistant's memory, 2 minutes, handed out once, never written to
  disk); the extension fills the portal's login form in the Home Assistant browser and opens it if
  needed. It never submits: you open the browser and tap the portal's login button yourself.
  The page is reachable only through that signed link (valid 2 h) (an absolute link: the Android app opens it in the phone's
  browser, where the password manager works; a relative /api link does not load in the app).
  Its "Open the Home Assistant browser" link defaults to `/app/db21ed7f_chromium` (the
  alexbelgium add-on's usual sidebar path); change it under Configure → *Home Assistant browser page*.
- **Paste button.** On the portal login pages the extension shows **📋 Paste**: tap a field, tap
  Paste, and the Home Assistant browser's clipboard is inserted. Note that only text copied *inside*
  Home Assistant (or put in Selkies' side panel → Clipboard) is there - other phone apps don't share
  their clipboard with it, which is why the fill page exists.
- The Home Assistant browser does not save the password (it is filled, not typed, and it is a
  separate Chromium without your Google passwords); your phone's password manager does that job.

**Reconnect now:** action `aqua_dumbravita.request_login` asks for a fresh session immediately (sends the
notification with the fill link and makes the extension open the login page).

**Alternatives:** the same extension in your desktop Chrome/Edge/Firefox (Options page instead
of `config.js`), or paste the whole `Cookie` request header into Configure → Reconfigure.

**When does it ask?** Never just because a session ended. Data is cached; while a session works
it is kept alive and read every 3 h; once it ends Home Assistant goes quiet and only asks when a
read is actually useful: the day after the next invoice usually arrives (median of your past
issue days) or the day after the due date of an unpaid invoice.

## Entities
Always (no portal needed): `binary_sensor.*_index_window_open`, `sensor.*_index_deadline`,
`sensor.*_days_left_to_send_index`, `switch.*_index_sent_this_month` (turns on by itself once
the portal shows this month's reading; resets monthly). They carry `pay_url`, `iban`,
`beneficiary` and `payment_reference` ("Cod client …") for a bank transfer.

With a portal session: Balance (negative = credit), Amount to pay, Latest invoice (`pdf_url`,
`invoices` history), Last payment (`invoice_pdf_url`), Paid this year, Meter index (m³,
`total_increasing`, usable in the Energy dashboard), Last consumption (`readings`,
`average_last_12`), Water this year, Last meter reading, Contract; binary sensors Payment due and
Portal session (`next_read_due`). PDF links are signed Home Assistant URLs (30 days).
Events: `aqua_dumbravita_new_invoice`, `aqua_dumbravita_session_expired`.

## Install
HACS → Custom repositories → this repository (Integration) → install → restart → Add
integration → **Aqua Dumbrăvița** → client code (session optional). Not affiliated with
Aqua Dumbrăvița SRL or emsys.

## Dashboard
Ready-made cards (an agenda of due dates and one utility card per provider) are in
[mbaciu/ha-bills-cards](https://github.com/mbaciu/ha-bills-cards).
