"""Constants for Aqua Dumbrăvița."""
from datetime import timedelta

DOMAIN = "aqua_dumbravita"
PORTAL_URL = "https://aquadumbravita-portal.emsys.ro/self_utilities/"
INVOICES_URL = "https://aquadumbravita-portal.emsys.ro/self_utilities/oui/cl/index.html#/facturi/1"
PAYMENTS_URL = "https://aquadumbravita-portal.emsys.ro/self_utilities/oui/cl/index.html#/plati/1"
INDEX_URL = "https://aquadumbravita-portal.emsys.ro/self_utilities/oui/cl/index.html#/transmitere/1"
SITE_URL = "https://aquadumbravita.ro/"
IBAN = "RO33INGB0000999903972952"
BANK = "ING Bank"
BENEFICIARY = "Aqua Dumbravita SRL"
CONF_CLIENT_CODE = "client_code"
CONF_SESSION = "session_id"
CONF_BASE_URL = "link_base_url"
CONF_WEBHOOK_ID = "webhook_id"
# Meter index is accepted on days 5-25 of the month (aquadumbravita.ro/informatii-utile/autocitire).
INDEX_FIRST_DAY = 5
INDEX_LAST_DAY = 25

# The portal session must be used to stay valid: a light check every 10 min keeps it alive,
# the full read (invoices, payments, readings) runs every 3 h.
KEEPALIVE_INTERVAL = timedelta(minutes=10)
FULL_REFRESH = timedelta(hours=3)

INVOICE_VIEW_URL = "/api/aqua_dumbravita/{entry_id}/invoice/{invoice_id}"
SIGNED_URL_TTL = timedelta(days=30)
SIGNED_URL_RENEW = timedelta(days=7)
EVENT_NEW_INVOICE = "aqua_dumbravita_new_invoice"
EVENT_SESSION_EXPIRED = "aqua_dumbravita_session_expired"
