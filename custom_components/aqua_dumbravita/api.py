"""Read-only client for the Aqua Dumbrăvița customer portal (emsys "self_utilities").

LOGIN IS NOT AUTOMATED, ON PURPOSE. The portal's login form requires a Cloudflare Turnstile
token, i.e. a human. This client never logs in and never tries to: it reuses the session of a
login the user did in their own browser (the JSESSIONID cookie, pasted into the config flow).
When the portal ends that session, the integration asks the user to log in again.

Endpoints (the portal's own OpenUI5 frontend, base /self_utilities/rest/self/):
  POST infoSession                               -> {userName, idUser, language} (session check)
  GET  admcl/getListaContracte                   -> [{codClient, nrContract, denClient, adrClient, stareContract, ...}]
  GET  facturi/getSoldClient?codClient&nrContract   -> balance (negative = credit)
  GET  facturi/getFactScadente?codClient&nrContract -> amount of due invoices
  GET  facturi/platiInProcesare?codClient&nrContract -> payments in progress
  POST facturi/Facturis  ($action=LOAD_RECORDS; headers codClient, nrContract, startDate, endDate, unpaid)
  POST plati/Platis      ($action=LOAD_RECORDS; headers codClient, nrContract, startDate, endDate)
  POST consum/Consums    ($action=LOAD_RECORDS; headers codClient, nrContract, locatie, contor, startDate, endDate)
  POST transmitere/Transmiteres ($action=LOAD_RECORDS; header puncteConsum) -> meter + last index
  GET  transmitere/puncteConsums?codClient&nrContract -> [{idLocatie, adresa}]
  GET  consum/getContoare?idLocatie&startDate       -> ["<meter serial>"]
  GET  transmitere/verificaPerioada?codClient       -> {start, end, response}
  GET  facturi/download?tgf=<idFactura>             -> "<one-time URL>" -> the PDF
Dates come as "/Date(<ms>)/"; date headers are JavaScript Date.toString() strings.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import json
import logging
import re
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp
from yarl import URL

_LOGGER = logging.getLogger(__name__)

HOST = "https://aquadumbravita-portal.emsys.ro"
BASE = f"{HOST}/self_utilities/rest/self/"
TZ = ZoneInfo("Europe/Bucharest")
_MS_DATE = re.compile(r"/Date\((-?\d+)\)/")
_HEADERS = {
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "OUI_REQ": "true",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": f"{HOST}/self_utilities/oui/cl/index.html",
    "User-Agent": "HomeAssistant-AquaDumbravita/0.2 (+https://www.home-assistant.io)",
}
_FORM = {"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"}
_LOAD = "%24action=LOAD_RECORDS&%24locale=en"
HISTORY_START = date(2020, 1, 1)


class AquaError(Exception):
    """Network or unexpected payload."""


class AquaSessionExpired(AquaError):
    """The portal session ended: the user has to log in again in the browser."""


def ms_date(value: Any) -> date | None:
    if not value:
        return None
    m = _MS_DATE.search(str(value))
    if not m:
        return None
    return datetime.fromtimestamp(int(m.group(1)) / 1000, TZ).date()


def js_date(d: date) -> str:
    """JavaScript Date.toString() of local midnight, which the portal expects in headers."""
    dt = datetime(d.year, d.month, d.day, tzinfo=TZ)
    off = dt.strftime("%z")
    name = "Eastern European Summer Time" if dt.dst() else "Eastern European Standard Time"
    return dt.strftime("%a %b %d %Y %H:%M:%S ") + f"GMT{off} ({name})"


def _num(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


@dataclass
class Invoice:
    id: Any
    number: str
    issued: date | None
    due: date | None
    amount: float
    remaining: float
    has_pdf: bool

    @property
    def unpaid(self) -> bool:
        return self.remaining > 0.005

    def as_dict(self) -> dict[str, Any]:
        return {"number": self.number, "date": _iso(self.issued), "due_date": _iso(self.due),
                "amount": self.amount, "remaining": self.remaining, "unpaid": self.unpaid}


@dataclass
class Payment:
    date: date | None
    document: str
    amount: float
    channel: str
    status: str

    def as_dict(self) -> dict[str, Any]:
        return {"date": _iso(self.date), "document": self.document, "amount": self.amount,
                "channel": self.channel, "status": self.status}


@dataclass
class Reading:
    date: date | None
    old: float
    new: float
    consumption: float
    kind: str
    invoice: str

    def as_dict(self) -> dict[str, Any]:
        return {"date": _iso(self.date), "index_old": self.old, "index_new": self.new,
                "consumption": self.consumption, "type": self.kind, "invoice": self.invoice or None}


@dataclass
class AquaData:
    balance: float = 0.0
    due: float = 0.0
    in_progress: float = 0.0
    contract: dict[str, Any] = field(default_factory=dict)
    invoices: list[Invoice] = field(default_factory=list)
    payments: list[Payment] = field(default_factory=list)
    readings: list[Reading] = field(default_factory=list)
    meter: str | None = None
    meter_index: float | None = None
    last_reading: date | None = None
    window: dict[str, Any] = field(default_factory=dict)

    @property
    def credit(self) -> float:
        return round(-self.balance, 2) if self.balance < 0 else 0.0

    @property
    def overdue(self) -> float:
        """What the portal calls "facturi scadente": the part already past its due date."""
        return round(max(self.due, 0.0), 2)

    @property
    def amount_due(self) -> float:
        """Amount to pay now: the open balance of unpaid invoices (also before their due date),
        never more than the account balance (a credit pays part of an invoice), minus payments
        still being processed. getFactScadente alone stays 0 until the due date has passed."""
        owed = sum(i.remaining for i in self.invoices if i.unpaid)
        positive = max(self.balance, 0.0)
        open_now = min(positive, owed) if owed > 0 else positive
        return round(max(max(self.due, 0.0), open_now - max(self.in_progress, 0.0), 0.0), 2)

    @property
    def sorted_invoices(self) -> list[Invoice]:
        return sorted(self.invoices, key=lambda i: i.issued or date.min, reverse=True)

    @property
    def latest(self) -> Invoice | None:
        inv = self.sorted_invoices
        return inv[0] if inv else None

    @property
    def unpaid(self) -> list[Invoice]:
        return [i for i in self.invoices if i.unpaid]

    @property
    def next_due(self) -> date | None:
        dues = [i.due for i in self.unpaid if i.due]
        return min(dues) if dues else None

    @property
    def last_payment(self) -> Payment | None:
        dated = [p for p in self.payments if p.date]
        return max(dated, key=lambda p: p.date) if dated else None

    @property
    def sorted_readings(self) -> list[Reading]:
        return sorted(self.readings, key=lambda r: r.date or date.min, reverse=True)

    def consumption_in_year(self, year: int) -> float:
        return round(sum(r.consumption for r in self.readings if r.date and r.date.year == year), 2)

    def paid_in_year(self, year: int) -> float:
        return round(sum(p.amount for p in self.payments if p.date and p.date.year == year), 2)


def parse_cookies(text: str) -> dict[str, str]:
    text = text.strip()
    if text.lower().startswith("cookie:"):
        text = text[7:]
    cookies: dict[str, str] = {}
    for part in text.replace("\n", ";").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip():
                cookies[k.strip()] = v.strip()
        elif part.strip() and not cookies:
            cookies["JSESSIONID"] = part.strip()
    return cookies


class AquaClient:
    """Uses an existing browser session (JSESSIONID). Never logs in."""

    def __init__(self, session: aiohttp.ClientSession, session_id: str, client_code: str) -> None:
        self._session = session
        self.client_code = str(client_code)
        self.contract_no = str(client_code)
        self.set_session_id(session_id)

    def set_session_id(self, session_id: str) -> None:
        """Accepts the browser's whole Cookie header ("JSESSIONID=..; sl-session=..") or a bare JSESSIONID.

        The portal needs BOTH JSESSIONID and the HttpOnly `sl-session` cookie: with JSESSIONID
        alone it answers 403 "No valid auth request".
        """
        self._session.cookie_jar.update_cookies(parse_cookies(session_id), URL(f"{HOST}/self_utilities/"))

    # ---- transport ----------------------------------------------------------------------
    async def _call(self, method: str, path: str, *, headers: dict | None = None, data: str | None = None,
                    raw: bool = False) -> Any:
        url = path if path.startswith("http") else BASE + path
        try:
            async with self._session.request(
                method, url, headers={**_HEADERS, **(headers or {})}, data=data, allow_redirects=False,
            ) as resp:
                if resp.status in (301, 302, 303, 307, 401, 403) or "login" in str(resp.headers.get("Location", "")):
                    raise AquaSessionExpired(f"{path}: HTTP {resp.status}")
                if resp.status >= 400:
                    raise AquaError(f"{path}: HTTP {resp.status}")
                if raw:
                    return await resp.read()
                text = await resp.text()
        except AquaError:
            raise
        except (aiohttp.ClientError, TimeoutError) as err:
            raise AquaError(f"{path}: {err}") from err
        if text.lstrip().startswith("<"):
            raise AquaSessionExpired(f"{path}: got an HTML page (login)")
        try:
            return json.loads(text) if text.strip() else None
        except ValueError:
            return text.strip()  # a few endpoints answer with a bare string (e.g. the PDF link)

    async def _get(self, path: str) -> Any:
        return await self._call("GET", path)

    async def _records(self, path: str, headers: dict[str, str]) -> list[dict[str, Any]]:
        body = await self._call("POST", path, headers={**_FORM, **headers}, data=_LOAD)
        if not isinstance(body, dict):
            raise AquaError(f"{path}: unexpected payload")
        return [r.get("row") or {} for r in body.get("records") or [] if isinstance(r, dict)]

    # ---- API ----------------------------------------------------------------------------
    async def check(self) -> dict[str, Any]:
        """Session alive? Also keeps it alive. Returns {userName, idUser, language}."""
        info = await self._call("POST", "infoSession")
        if not isinstance(info, dict) or not info.get("idUser"):
            raise AquaSessionExpired("infoSession: no user")
        return info

    async def contracts(self) -> list[dict[str, Any]]:
        rows = await self._get("admcl/getListaContracte")
        return rows if isinstance(rows, list) else []

    async def fetch(self) -> AquaData:
        await self.check()
        data = AquaData()
        contracts = await self.contracts()
        mine = next((c for c in contracts if str(c.get("codClient")) == self.client_code), None)
        if mine is None and contracts:
            raise AquaError(f"client code {self.client_code} is not on this portal account")
        if mine:
            self.contract_no = str(mine.get("nrContract") or self.client_code)
            data.contract = {
                "client_code": mine.get("codClient"), "contract": mine.get("nrContract"),
                "name": mine.get("denClient"), "address": (mine.get("adrClient") or "").strip(" ,"),
                "status": mine.get("stareContract"), "since": _iso(ms_date(mine.get("dataIncContract"))),
            }
        q = f"codClient={self.client_code}&nrContract={self.contract_no}"
        data.balance = _num(await self._get(f"facturi/getSoldClient?{q}"))
        data.due = _num(await self._get(f"facturi/getFactScadente?{q}"))
        data.in_progress = _num(await self._get(f"facturi/platiInProcesare?{q}"))

        span = {"codClient": self.client_code, "nrContract": self.contract_no,
                "startDate": js_date(HISTORY_START), "endDate": js_date(datetime.now(TZ).date() + timedelta(days=1))}
        for r in await self._records("facturi/Facturis", {**span, "unpaid": "false"}):
            data.invoices.append(Invoice(
                id=r.get("idFactura"), number=str(r.get("factura") or "").strip(),
                issued=ms_date(r.get("dataEmitere")), due=ms_date(r.get("dataScadenta")),
                amount=_num(r.get("valoareFactura")), remaining=_num(r.get("restDePlata")),
                has_pdf=bool(r.get("denFisier")),
            ))
        for r in await self._records("plati/Platis", span):
            data.payments.append(Payment(
                date=ms_date(r.get("dataPlata")), document=str(r.get("documentPlata") or ""),
                amount=_num(r.get("valoarePlata")), channel=str(r.get("canalIncasare") or ""),
                status=str(r.get("stare") or ""),
            ))

        points = await self._get(f"transmitere/puncteConsums?{q}")
        location = points[0].get("idLocatie") if isinstance(points, list) and points else None
        if location is not None:
            for r in await self._records("transmitere/Transmiteres", {"puncteConsum": str(location)}):
                data.meter = r.get("contor") or data.meter
                data.meter_index = _num(r.get("indexVechi")) if r.get("indexVechi") is not None else None
                data.last_reading = ms_date(r.get("dataUltima"))
                break
            if not data.meter:
                meters = await self._get(f"consum/getContoare?idLocatie={location}")
                data.meter = meters[0] if isinstance(meters, list) and meters else None
            if data.meter:
                for r in await self._records("consum/Consums", {**span, "locatie": str(location),
                                                                 "contor": str(data.meter)}):
                    data.readings.append(Reading(
                        date=ms_date(r.get("dataConsum")), old=_num(r.get("indexVechi")),
                        new=_num(r.get("indexNou")), consumption=_num(r.get("diferenta")),
                        kind=str(r.get("tipConsum") or "").strip(), invoice=str(r.get("factura") or "").strip(),
                    ))
        try:
            win = await self._get(f"transmitere/verificaPerioada?codClient={self.client_code}")
            if isinstance(win, dict):
                data.window = {"start": win.get("start"), "end": win.get("end"),
                               "open": win.get("response") == "SUCCESS", "message": win.get("response")}
        except AquaSessionExpired:
            raise
        except AquaError as err:
            _LOGGER.debug("verificaPerioada failed: %s", err)
        return data

    async def download_invoice(self, invoice_id: Any) -> bytes:
        link = await self._get(f"facturi/download?tgf={invoice_id}")
        if not isinstance(link, str) or not link.startswith(HOST):
            raise AquaError("invoice download link not offered")
        pdf = await self._call("GET", link, raw=True)
        if not pdf.startswith(b"%PDF"):
            raise AquaError("invoice download is not a PDF")
        return pdf


# ---- cache (so Home Assistant shows the last read without the portal) ------------------
def data_to_dict(d: AquaData) -> dict[str, Any]:
    return {
        "balance": d.balance, "due": d.due, "in_progress": d.in_progress, "contract": d.contract,
        "meter": d.meter, "meter_index": d.meter_index, "last_reading": _iso(d.last_reading), "window": d.window,
        "invoices": [{"id": i.id, "number": i.number, "issued": _iso(i.issued), "due": _iso(i.due),
                      "amount": i.amount, "remaining": i.remaining, "has_pdf": i.has_pdf} for i in d.invoices],
        "payments": [p.as_dict() for p in d.payments],
        "readings": [{"date": _iso(r.date), "old": r.old, "new": r.new, "consumption": r.consumption,
                      "kind": r.kind, "invoice": r.invoice} for r in d.readings],
    }


def data_from_dict(raw: dict[str, Any]) -> AquaData:
    def day(v):
        return date.fromisoformat(v) if v else None

    return AquaData(
        balance=raw.get("balance", 0.0), due=raw.get("due", 0.0), in_progress=raw.get("in_progress", 0.0),
        contract=raw.get("contract", {}), meter=raw.get("meter"), meter_index=raw.get("meter_index"),
        last_reading=day(raw.get("last_reading")), window=raw.get("window", {}),
        invoices=[Invoice(id=i["id"], number=i["number"], issued=day(i["issued"]), due=day(i["due"]),
                          amount=i["amount"], remaining=i["remaining"], has_pdf=i["has_pdf"])
                  for i in raw.get("invoices", [])],
        payments=[Payment(date=day(p["date"]), document=p["document"], amount=p["amount"],
                          channel=p["channel"], status=p["status"]) for p in raw.get("payments", [])],
        readings=[Reading(date=day(r["date"]), old=r["old"], new=r["new"], consumption=r["consumption"],
                          kind=r["kind"], invoice=r["invoice"]) for r in raw.get("readings", [])],
    )
