"""Fineract requests originate inside a disposable bank's private network."""

import base64
import json
import time
from decimal import Decimal
from functools import cached_property
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


class Fineract:
    def __init__(self, url, tenant, username, password):
        self.url = url
        self.headers = {
            "Authorization": "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode(),
            "Fineract-Platform-TenantId": tenant,
            "Accept": "application/json",
        }

    def get(self, path, **query):
        parameters = "?" + urlencode(query) if query else ""
        with urlopen(Request(self.url + path + parameters, headers=self.headers), timeout=10) as reply:
            return json.load(reply, parse_float=Decimal)

    def pages(self, path, **query):
        offset = 0
        while True:
            page = self.get(path, offset=offset, limit=100, **query)
            rows = page["pageItems"]
            yield from rows
            offset += len(rows)
            if not rows or offset >= page["totalFilteredRecords"]:
                return

    def external(self, collection, identity):
        if not isinstance(identity, str) or identity in ("", ".", ".."):
            raise ValueError("Invalid bank record identifier")
        return self.get(f"/{collection}/external-id/{quote(identity, safe='')}")

    def data_table(self, name, parent_id):
        rows = self.get(f"/datatables/{name}/{parent_id}", genericResultSet="false")
        if isinstance(rows, dict):
            rows = [rows]
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("Unexpected Fineract Data Tables response")
        return rows

    @cached_property
    def codes(self):
        return {row["name"]: row["id"] for row in self.get("/codes")}

    def code_values(self, code):
        values = self.__dict__.setdefault("_code_values", {})
        if code not in values:
            id_ = self.codes.get(code)
            values[code] = {row["id"]: row["name"] for row in self.get(f"/codes/{id_}/codevalues")} if id_ else {}
        return values[code]

    def attachment(self, client_id, document_id, max_bytes):
        path = f"/clients/{client_id}/documents/{document_id}/attachment"
        headers = {**self.headers, "Accept": "*/*"}
        with urlopen(Request(self.url + path, headers=headers), timeout=10) as reply:
            data = reply.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError("Attachment exceeds the response limit")
        return data

    def wait(self):
        deadline = time.monotonic() + 150
        while time.monotonic() < deadline:
            try:
                self.get("/offices")
                return
            except HTTPError as error:
                if error.code in (401, 403):
                    raise ValueError("The isolated Fineract account was refused") from None
            except (URLError, TimeoutError):
                pass
            time.sleep(0.5)
        raise ValueError("The isolated Fineract API did not become ready")


def check_gl(api, manifest):
    """Read fresh balances and journal entries using only the Fineract API."""
    expected = manifest["gl_check"]
    if expected["result"] != "pass" or Decimal(str(expected["difference"])) != 0:
        raise ValueError("The snapshot did not pass its source GL check")
    office = manifest["office"]["fineract_office_id"]
    if not any(row["id"] == office for row in api.get("/offices")):
        raise ValueError("The snapshot office is missing from the restored tenant")
    balance, net, count = Decimal(0), Decimal(0), 0
    controls = set()
    products = {row["id"] for row in api.get("/savingsproducts")}
    for product_id in products:
        product = api.get(f"/savingsproducts/{product_id}")
        mapping = product.get("accountingMappings") or {}
        if control := (mapping.get("savingsControlAccount") or {}).get("id"):
            controls.add(control)
    for client in api.pages("/clients", officeId=office):
        accounts = api.get(f"/clients/{client['id']}/accounts")
        for entry in accounts.get("savingsAccounts", []):
            account = api.get(f"/savingsaccounts/{entry['id']}")
            balance += Decimal(str((account.get("summary") or {}).get("accountBalance") or 0))
    for account_id in controls:
        for line in api.pages("/journalentries", officeId=office, glAccountId=account_id):
            direction = line["entryType"]["value"].upper()
            if direction not in ("CREDIT", "DEBIT"):
                raise ValueError("The restored journal contained an unknown entry type")
            amount = Decimal(str(line["amount"]))
            net += amount if direction == "CREDIT" else -amount
            count += 1
    amounts = {
        "sum_of_account_balances": balance,
        "gl_savings_control_credits_minus_debits": net,
        "difference": balance - net,
        "journal_entries": Decimal(count),
    }
    if amounts["difference"] != 0 or any(amount != Decimal(str(expected[key])) for key, amount in amounts.items()):
        raise ValueError("The restored tenant differs from the pinned GL check")
    return {key: str(amount) for key, amount in amounts.items()}
