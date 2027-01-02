"""Clock-visible, case-scoped joins for the curated bank catalog."""

import base64
import hashlib
import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4


class Refused(ValueError):
    pass


class BusinessCheckRetry(Exception):
    def __init__(self, status):
        self.status = status
        self.code = "business_check_busy" if status == 429 else "business_check_unavailable"


READERS = {
    "addresses.list": "addresses",
    "alert.read": "alerts",
    "alerts.list": "alerts",
    "application.read": "account_detail",
    "account.read": "account_detail",
    "application_forms.list": "applications",
    "bank_entity.read": "office",
    "calendar.read": "calendar",
    "country_lists.list": "country_lists",
    "document.read": "documents",
    "documents.list": "documents",
    "customer_profile.read": "party_detail",
    "entity.read": "party_detail",
    "entity_parties.list": "client_tables",
    "exceptions.list": "office",
    "information_sharing.list": "case_satellite",
    "kyc_history.list": "client_tables",
    "law_enforcement_requests.list": "case_satellite",
    "ownership.list": "ownership",
    "ownership_links.list": "ownership",
    "party.read": "party_detail",
    "product.read": "product",
    "record_search.read": "record_search",
    "referrals.list": "referrals",
    "relationships.list": "relationships",
    "restrictions.read": "applications",
    "review.read": "client_tables",
    "roles.list": "roles",
    "screening_runs.list": "screening_runs",
    "urgent_referrals.list": "referrals",
    "transactions.list": "transactions",
    "account_balances.list": "transactions",
    "funding.read": "transactions",
    "counterparty.read": "transactions",
    "counterparty_transactions.list": "transactions",
}
PARTY_ARGS = ("party_id", "customer_id", "applicant_id", "from_party_id", "owned_party_id")
PAGE_SIZE = 50
_FILTER = re.compile(r"[\w:@. -]+", re.ASCII)
# A bank column that holds a client's own id (m_client.id) or links to another client (owner_client_id,
# person_client_id, ...). In a case-scoped catalog a read gives it as that client's party id, the id every other read
# takes, and only for a party on the case (decision #131; A-615 links the case's people).
_CLIENT_ID = re.compile(r"public\.m_client\.id|[a-z_0-9]+\.[a-z_0-9]+\.[a-z_0-9]+_client_id")


def date_value(value):
    if not isinstance(value, list) or not all(type(item) is int for item in value):
        return value
    if len(value) == 3:
        return date(*value).isoformat()
    if 5 <= len(value) <= 7:
        microseconds = value[6] // 1000 if len(value) == 7 else 0
        return datetime(*value[:6], microsecond=microseconds).isoformat()
    return value


def normalized(row):
    result = dict(row)
    for key, value in row.items():
        if (key.endswith(("_on", "_date", "_at", "_from", "_to"))
                or key in {"as_of", "effective_from", "txn_time", "activation_date"}):
            result[key] = date_value(value)
    return result


def page_output(collection, rows, schema, arguments, *, paginate=True):
    page = arguments.get("page", 1)
    if type(page) is not int or page < 1:
        raise Refused("invalid_page")
    offset = (page - 1) * PAGE_SIZE
    selected = rows[offset:offset + PAGE_SIZE] if paginate else rows
    # The OpenEnv evidence logger also consumes the records envelope.
    result = {"collection": collection, "records": selected}
    if "items" in schema.get("properties", {}):
        result["items"] = selected
        result["next_page"] = page + 1 if paginate and len(rows) > offset + PAGE_SIZE else None
    elif selected:
        result.update(selected[0])
    return result


class BankReads:
    def __init__(self, bank):
        self.bank = bank
        self.api = bank.api
        self.scope = bank.scope
        self.subject = self.scope.get("subject_party_id")
        self.case = {"case_id": bank.case_id}
        self._client_refs = None

    def refs(self, *kinds):
        return {str(row["record_ref"]) for row in self.bank.collection("case_record")
                if row.get("record_type") in kinds and row.get("record_ref") is not None
                and self.allowed("case_record", row)}

    def allowed(self, table, row):
        evidence_fields = ("document_id", "evidence_document_id", "due_diligence_doc_id",
                           "source_of_funds_document_id", "source_of_wealth_document_id",
                           "refreshed_identity_document_id")
        return (self.bank.visible(normalized(row)) and not self.bank.restricted(table, row)
                and not any(row.get(field) is not None and self.denied_document(row[field])
                            for field in evidence_fields if table not in {"evidence_item", "document_image"}))

    def parties(self):
        return self.refs("m_client", "public.m_client") | ({self.subject} if self.subject else set())

    def case_party_ids(self):
        """Decision #106, harness only (never an agent operation): each of the case's own parties' external id beside its
        native client id, so grading can treat the two ids of one party as one. Nothing else of the party."""
        rows = []
        for party in sorted(self.parties()):
            if self.api is None:
                found = [row for row in self.bank.collection("m_client") if row.get("external_id") == party]
                native = found[0].get("id") if len(found) == 1 else None
            else:
                try:
                    native = self.client(party).get("id")
                except Refused:
                    native = None
            if native is not None:
                rows.append({"external_id": party, "id": native})
        return rows

    def client(self, external_id):
        if not isinstance(external_id, str) or external_id not in self.parties():
            raise Refused("outside_task_scope")
        raw = self.api.external("clients", external_id)
        if not self.allowed("m_client", {"opened_on": raw.get("activationDate"),
                                         "submitted_at": (raw.get("timeline") or {}).get("submittedOnDate")}):
            raise Refused("outside_task_scope")
        return raw

    def authorize_action(self, check, external_id):
        if self.api is None:
            raise Refused("isolated_bank_required")
        try:
            check(external_id)
        except (URLError, TimeoutError):
            raise Refused("isolated_bank_read_failed") from None

    def party(self, arguments):
        ids = {arguments[key] for key in PARTY_ARGS if key in arguments}
        if len(ids) > 1:
            raise Refused("outside_task_scope")
        return next(iter(ids), self.subject)

    def accounts(self, party):
        client = self.client(party)
        rows = self.api.get(f"/clients/{client['id']}/accounts")
        accounts = {}
        for collection, key in (("savingsaccounts", "savingsAccounts"), ("loans", "loanAccounts")):
            for row in rows.get(key) or []:
                if external := row.get("externalId"):
                    accounts[str(external)] = collection
        return accounts

    def account(self, external_id, party=None, *, savings_only=False):
        if not isinstance(external_id, str) or not external_id:
            raise Refused("outside_task_scope")
        party = party or self.subject
        client = self.client(party)
        collection = "savingsaccounts" if savings_only else self.accounts(party).get(external_id)
        if collection is None and external_id == self.scope.get("application_id"):
            for candidate in ("savingsaccounts", "loans"):
                try:
                    raw = self.api.external(candidate, external_id)
                    collection = candidate
                    break
                except HTTPError as error:
                    if error.code != 404:
                        raise
        elif collection:
            raw = self.api.external(collection, external_id)
        if collection is None or raw.get("clientId") != client["id"]:
            raise Refused("outside_task_scope")
        if not self.allowed(collection, self.account_columns(raw, external_id, party)):
            raise Refused("outside_task_scope")
        return collection, raw

    def application_account(self, external_id, party=None, *, savings_only=False):
        if external_id != self.scope.get("application_id"):
            raise Refused("outside_task_scope")
        return self.account(external_id, party, savings_only=savings_only)

    @staticmethod
    def account_columns(raw, external_id, party):
        timeline = raw.get("timeline") or {}
        currency = raw.get("currency") or {}
        return normalized({
            "external_id": external_id, "client_id": party, "currency_code": currency.get("code"),
            "product_id": raw.get("savingsProductId", raw.get("loanProductId")),
            "status_enum": raw.get("status"), "submittedon_date": timeline.get("submittedOnDate"),
            "activatedon_date": timeline.get("activatedOnDate") or timeline.get("actualDisbursementDate"),
            "closedon_date": timeline.get("closedOnDate"),
            "principal_amount_proposed": raw.get("proposedPrincipal"),
            "term_frequency": raw.get("termFrequency"),
        })

    def data_table(self, table, id_):
        if type(id_) is not int or id_ < 1:
            raise Refused("outside_task_scope")
        return [normalized({
            key: self.api.code_values(key.split("_cd_", 1)[0]).get(value)
            if "_cd_" in key and type(value) is int else value for key, value in row.items()
        }) for row in self.api.data_table(table, id_) if self.allowed(table, row)]

    def tables(self, mapping, parent, id_, **extra):
        pattern = re.escape(parent) + r"\)"
        names = re.findall(r"datatable=(dt_[a-z_0-9]+), apptableId=" + pattern, mapping["operations"])
        sources = mapping.get("fact_sources")
        return {f"public.{name}": [{**row, **extra} for row in self.data_table(name, id_)] for name in names
                if sources is None or f"public.{name}" in sources}

    def satellite(self, namespace, table, filters, *, order):
        url = (self.bank.config or {}).get("postgrest_url")
        if not url:
            raise Refused("isolated_satellite_unavailable")
        offset = 0
        while True:
            query = urlencode([*filters, ("order", order), ("offset", offset), ("limit", 100)])
            request = Request(f"{url}/{table}?{query}", headers={"Accept-Profile": namespace})
            with urlopen(request, timeout=10) as response:
                rows = json.load(response)
            if not isinstance(rows, list):
                raise Refused("isolated_bank_read_failed")
            yield from (normalized(row) for row in rows if self.allowed(table, row))
            if not rows:
                return
            offset += len(rows)

    @staticmethod
    def eq(key, value):
        if type(value) not in (str, int) or not _FILTER.fullmatch(str(value)):
            raise Refused("invalid_tool_arguments")
        return key, f"eq.{value}"

    def dispatch(self, mapping, schema, arguments):
        op = mapping["tool"]
        if self.api is None and mapping["backend"] == "fineract":
            raise Refused("isolated_bank_required")
        try:
            rows = getattr(self, READERS[op])(mapping, arguments)
        except (URLError, TimeoutError):
            raise Refused("isolated_bank_read_failed") from None
        result = self.project(op, schema, arguments, rows)
        if op == "document.read" and rows:
            result["attachment"] = rows[0]["attachment"]
        return result

    def latest(self, rows):
        return max(rows, key=self.bank.event_time, default={})

    def case_client_refs(self):
        """{Fineract client id: party id} for the case's own parties, read once per call."""
        if self._client_refs is None:
            self._client_refs = {self.client(ref)["id"]: ref for ref in sorted(self.parties())}
        return self._client_refs

    def project(self, op, schema, arguments, rows, *, paginate=True):
        items = schema.get("properties", {}).get("items", {}).get("items")
        properties = (items or schema).get("properties", {})
        scoped = bool(getattr(self.bank, "catalog_document", {}).get("project_scoped_reads"))
        result = []
        for sources in rows:
            record = {}
            for name, definition in properties.items():
                source = definition.get("x-source", "")
                table, _, column = source.rpartition(".")
                value = sources.get(table, {}).get(column)
                if source.startswith("derived:"):
                    value = sources.get("derived", {}).get(name)
                if name in sources.get("projection", {}):
                    value = sources["projection"][name]
                if scoped and type(value) is int and _CLIENT_ID.fullmatch(source):
                    value = self.case_client_refs().get(value)
                if value is not None:
                    converted = self.value(value, definition)
                    if "enum" not in definition or converted in definition["enum"]:
                        record[name] = converted
            if record:
                # Fineract dates can arrive as [y, m, d]; read them as dates for ordering only.
                event = max((self.bank.event_time(normalized(row)) for key, row in sources.items()
                             if key not in {"attachment", "projection"}), default=self.bank.clock)
                result.append((event, record))
        result.sort(key=lambda item: item[0], reverse=True)
        return page_output(op.split(".")[0], [record for _, record in result], schema, arguments, paginate=paginate)

    @staticmethod
    def value(value, field):
        if field.get("format") == "date":
            value = date_value(value)
        if isinstance(value, dict) and "id" in value:
            code = value.get("code", value.get("name", value.get("value")))
            if code is not None:
                value = code.rsplit(".", 1)[-1] if isinstance(code, str) and "." in code else code
        if field.get("type") == "array" and not isinstance(value, list):
            return [BankReads.value(value, field.get("items", {}))]
        if field.get("type") == "string" and isinstance(value, (int, Decimal)):
            return str(value)
        return value

    def addresses_for(self, client):
        rows = self.api.get(f"/client/{client['id']}/addresses")
        # Decision #109: Fineract names a client address's own id addressId; m_address.id is that id.
        return [{**row, "id": row.get("id", row.get("addressId")),
                 "address_line_1": row.get("addressLine1"), "postal_code": row.get("postalCode"),
                 "country_id": row.get("countryName", row.get("countryId")),
                 "state_province_id": row.get("stateName", row.get("stateProvinceId")),
                 "address_type_id": row.get("addressType", row.get("addressTypeId"))}
                for row in rows if self.allowed("m_address", row)]

    def addresses(self, mapping, arguments):
        party = self.party(arguments)
        return [{"public.m_address": row, "public.m_client_address": {**row, "client_id": party}}
                for row in self.addresses_for(self.client(party))]

    def client_tables(self, mapping, arguments):
        party = self.party(arguments)
        client = self.client(party)
        tables = self.tables(mapping, "client id", client["id"], client_id=party)
        if not tables:
            return []
        primary, rows = next(iter(tables.items()))
        shared = {name: self.latest(rows) for name, rows in tables.items() if name != primary}
        rows = [row for row in rows if not any(
            key in arguments and self.value(row.get(column), {}) != arguments[key] for key, column in (
                ("role", "dt_entity_party_party_role_cd_party_role"), ("tier", "tier"),
            )
        )]
        return [{**shared, primary: row, "derived": self.case} for row in rows]

    @staticmethod
    def client_columns(raw, party):
        client_id = raw["id"]
        client = normalized({
            "id": client_id, "external_id": party, "display_name": raw.get("displayName"),
            "fullname": raw.get("fullname"),
            "date_of_birth": date_value(raw.get("dateOfBirth")), "activation_date": raw.get("activationDate"),
            "legal_form_enum": raw.get("legalForm"), "office_id": raw.get("officeId"), "is_staff": raw.get("isStaff"),
            "status_enum": raw.get("status"),
        })
        org = raw.get("clientNonPersonDetails") or {}
        return {"public.m_client": client, "public.m_client_non_person": {
            "main_business_line_cv_id": org.get("mainBusinessLine"),
            "constitution_cv_id": org.get("constitution"), "incorp_no": org.get("incorpNo"),
        }}

    def party_detail(self, mapping, arguments):
        party = self.party(arguments)
        raw = self.client(party)
        client_id = raw["id"]
        sources = self.client_columns(raw, party)
        sources["env.case_record"] = self.case
        sources.update({name: self.latest(rows) for name, rows in
                        self.tables(mapping, "client id", client_id, client_id=party).items()})
        fact_sources = mapping.get("fact_sources")
        for table, extra, order in (("risk_rating_history", (), "effective_from.desc,rating_id"),
                                    ("exemption", (), "designated_on.desc,exemption_id"),
                                    ("prior_filing", (("kind", "eq.DOEP"),), "filed_at.desc,filing_id")):
            if (f"PostgREST GET /{table}?" in mapping["operations"]
                    and (fact_sources is None or f"compliance.{table}" in fact_sources)):
                rows = self.satellite("compliance", table, [self.eq("client_id", client_id), *extra], order=order)
                sources[f"compliance.{table}"] = next(rows, {})
        if ("retrieveAllClientAddresses" in mapping["operations"]
                and (fact_sources is None or "public.m_address" in fact_sources)):
            addresses = self.addresses_for(raw)
            sources["public.m_address"] = addresses[0] if addresses else {}
        if ("retrieveAllClientIdentifiers" in mapping["operations"]
                and (fact_sources is None or "public.m_client_identifier" in fact_sources)):
            sources["public.m_client_identifier"] = self.tax_identifier(client_id, include_itin=mapping.get("savings_only", False))
        profile = sources.get("public.dt_kyc_profile", {})
        cash, volume = profile.get("expected_monthly_cash"), profile.get("expected_monthly_volume")
        if cash is not None and volume:
            sources["derived"] = {"expected_cash_ratio": Decimal(str(cash)) / Decimal(str(volume))}
        return [sources]

    def tax_identifier(self, client_id, *, include_itin=False):
        kinds = {"ein", "ssn", "tin", "tax id"}
        if include_itin:
            kinds.add("itin")
        for row in self.api.get(f"/clients/{client_id}/identifiers"):
            kind = str(self.value(row.get("documentType"), {}) or "").lower()
            if (kind in kinds
                    and self.allowed("m_client_identifier", row) and not self.denied_document(row["id"])):
                return {"document_key": row.get("documentKey"), "document_type_id": kind}
        return {}

    def relationships(self, mapping, arguments):
        parties = self.parties()
        if "to_party_id" in arguments and arguments["to_party_id"] not in parties:
            raise Refused("outside_task_scope")
        # A relationship row is kept on one party's client, either side of it. Without a from party,
        # list the case's relationships from every case party, so none is missed for being stored on the other side.
        owners = [self.party(arguments)] if any(key in arguments for key in PARTY_ARGS) else sorted(parties)
        related = {self.client(ref)["id"]: ref for ref in parties}
        rows = []
        for party in owners:
            client = self.client(party)
            for row in self.data_table("dt_relationship", client["id"]):
                to = related.get(row.get("related_client_id"))
                if to and arguments.get("to_party_id", to) == to:
                    # Fineract's Boolean Data Table columns may arrive as text.
                    status = row.get("custodian_is_parent_or_guardian")
                    if status in ("true", "false"):
                        row["custodian_is_parent_or_guardian"] = status == "true"
                    rows.append({"public.dt_relationship": {**row, "client_id": party, "related_client_id": to}})
        return rows

    def ownership(self, mapping, arguments):
        owned = self.party(arguments) if "owner_party_id" not in arguments else arguments.get("owned_party_id")
        owner = arguments.get("owner_party_id")
        if owner is not None:
            owner_id = self.client(owner)["id"]
        names = [owned] if owned else sorted(self.parties())
        ids = {self.client(ref)["id"]: ref for ref in self.parties()}
        result = []
        for name in names:
            for row in self.data_table("dt_ownership_link", self.client(name)["id"]):
                key = row.get("owner_client_id")
                if owner is not None and key != owner_id:
                    continue
                if "tier" in arguments and row.get("tier") != arguments["tier"]:
                    continue
                result.append({"public.dt_ownership_link": {**row, "client_id": name,
                               "owner_client_id": ids.get(key)}, "derived": self.case})
        return result

    def referrals(self, mapping, arguments):
        result = []
        for party in sorted(self.parties()):
            for row in self.data_table("dt_referral", self.client(party)["id"]):
                if row.get("case_ref") != self.bank.case_id:
                    continue
                if mapping["tool"] == "urgent_referrals.list" and row.get("urgent") is not True:
                    continue
                result.append({"public.dt_referral": row})
        return result

    def denied_document(self, identity):
        identity = str(identity)
        for row in self.bank.collection("evidence_item"):
            links = row.get("links") or {}
            matching = (str(row.get("evidence_id")) == identity
                        or isinstance(links, dict) and str(links.get("document_id")) == identity)
            if matching and (self.bank.restricted("evidence_item", row) or not self.bank.visible(row)):
                return True
        return False

    def has_permitted_document(self, identity):
        return any(
            isinstance(row.get("links"), dict) and str(row["links"].get("document_id")) == str(identity)
            and self.allowed("evidence_item", row) for row in self.bank.collection("evidence_item")
        )

    def applications(self, mapping, arguments):
        application = arguments["application_id"]
        party = self.party(arguments)
        kind, raw = self.application_account(application, party, savings_only=mapping.get("savings_only", False))
        if kind != "savingsaccounts":
            raise Refused("backend_operation_unavailable")
        table = "dt_application_form" if mapping["tool"] == "application_forms.list" else "dt_restriction_notice"
        result = []
        for row in self.data_table(table, raw["id"]):
            if row.get("document_id") is not None and self.denied_document(row["document_id"]):
                continue
            result.append({f"public.{table}": {**row, "savings_account_id": application},
                           "public.m_savings_account": {"client_id": party}})
        return result

    def office(self, mapping, arguments):
        entity = arguments["entity_id"]
        expected = (self.bank.config or {}).get("office", {})
        if entity not in {self.scope.get("entity_id"), expected.get("external_id")}:
            raise Refused("outside_task_scope")
        raw = self.api.external("offices", entity)
        if raw["id"] != expected.get("fineract_office_id"):
            raise Refused("outside_task_scope")
        table = "dt_bank_entity" if mapping["tool"] == "bank_entity.read" else "dt_policy_exception"
        rows = self.data_table(table, raw["id"])
        if "kind" in arguments:
            rows = [r for r in rows if self.value(r.get("dt_policy_exception_kind_cd_kind"), {}) == arguments["kind"]]
        currencies = (self.api.get("/currencies").get("selectedCurrencyOptions") or []) if table == "dt_bank_entity" else []
        return [{f"public.{table}": {**row, "office_id": entity},
                 "public.m_office": {"external_id": entity, "name": raw.get("name")},
                 "public.m_organisation_currency": currencies[0] if len(currencies) == 1 else {}}
                for row in rows or ([{}] if table == "dt_bank_entity" else [])]

    def product(self, mapping, arguments):
        requested = arguments.get("product_id")
        application = self.scope.get("application_id")
        accounts = (
            [self.application_account(application, savings_only=True)] if requested is None
            else (self.account(external) for external in sorted(self.accounts(self.subject)))
        )
        for kind, account in accounts:
            product_id = account.get("savingsProductId", account.get("loanProductId"))
            if product_id is None or requested is not None and str(product_id) != requested:
                continue
            requested = str(product_id)
            if kind == "loans":
                raw = self.api.get(f"/loanproducts/{product_id}")
                return [{"public.m_savings_product": {"id": requested, "name": raw.get("name"),
                         "currency_code": (raw.get("currency") or {}).get("code")},
                         "public.m_product_loan": {"max_number_of_repayments": raw.get("maxNumberOfRepayments")}}]
            raw = self.api.get(f"/savingsproducts/{product_id}")
            detail = (self.latest(self.data_table("dt_product_detail", product_id))
                      if "public.dt_product_detail" in mapping.get("fact_sources", {"public.dt_product_detail"}) else {})
            deposit_type = raw.get("depositType")
            if mapping.get("fact_sources") is not None:
                # Fineract's savings-account response also carries the linked product's deposit classification.
                deposit_type = deposit_type if deposit_type is not None else account.get("depositType")
                if isinstance(deposit_type, dict):
                    deposit_type = deposit_type.get("id")
            return [{"public.m_savings_product": {"id": requested, "name": raw.get("name"),
                     "currency_code": (raw.get("currency") or {}).get("code"),
                     "nominal_annual_interest_rate": raw.get("nominalAnnualInterestRate"),
                     "deposit_type_enum": deposit_type}, "public.dt_product_detail": detail}]
        raise Refused("outside_task_scope")

    def account_detail(self, mapping, arguments):
        application = mapping["tool"] == "application.read"
        external = arguments["application_id" if application else "account_id"]
        savings_only = mapping.get("savings_only", False)
        kind, account = (
            self.application_account(external, savings_only=savings_only) if application else self.account(external)
        )
        status = account.get("status") or {}
        if application and not status.get("submittedAndPendingApproval"):
            return []
        native = self.account_columns(account, external, self.subject)
        client = self.client(self.subject)
        result = {"public.m_savings_account": native, "public.m_client": {
            "office_id": client.get("officeId"), "legal_form_enum": client.get("legalForm"),
        }}
        if application and "retrieveAllClientIdentifiers" in mapping["operations"]:
            result["public.m_client_identifier"] = self.tax_identifier(client["id"], include_itin=True)
        if kind == "loans":
            result["public.m_loan"] = native
        else:
            result.update({name: self.latest(rows) for name, rows in
                           self.tables(mapping, "savings account id", account["id"]).items()})
            if not application:
                transactions = sorted(self.transaction_rows(external, account), key=lambda item: (
                    item[2]["transaction_date"] or "", item[2]["transaction_time"] or "", item[0],
                ))
                if transactions:
                    native["account_balance_derived"] = transactions[-1][2]["running_balance_derived"]
                    opening = next((row["amount"] for _, _, row, _ in transactions
                                    if (row["transaction_type_enum"] or {}).get("deposit")), None)
                    result["derived"] = {"opening_balance": opening}
        return [result]

    def roles(self, mapping, arguments):
        party = self.party(arguments)
        external_ids = self.accounts(party)
        if "context_id" in arguments:
            external_ids = {arguments["context_id"]}
        result = []
        for external in sorted(external_ids):
            kind, raw = self.account(external, party)
            loan = kind == "loans"
            context = "loan" if loan else "account"
            result.append({"public.m_savings_account": self.account_columns(raw, external, party),
                           "public.m_guarantor": {"type_enum": "primary" if loan else "account_holder"},
                           "derived": {"context_type": context, "role_id": f"{context}:{external}:{party}"}})
            if loan:
                parties = {self.client(ref)["id"]: ref for ref in self.parties()}
                for row in self.api.get(f"/loans/{raw['id']}/guarantors"):
                    guarantor = parties.get(row.get("entityId", row.get("clientId")))
                    if guarantor is None or not self.allowed("m_guarantor", row):
                        continue
                    result.append({
                        "public.m_savings_account": self.account_columns(raw, external, guarantor),
                        "public.m_guarantor": {"type_enum": "guarantor"},
                        "derived": {"context_type": context, "role_id": f"{context}:{external}:{guarantor}"},
                    })
        return result

    def alerts(self, mapping, arguments):
        requested = arguments.get("alert_id")
        allowed = self.refs("dt_alert", "public.dt_alert") | {str(i) for i in self.scope.get("alert_ids") or []}
        if requested is not None and requested not in allowed:
            raise Refused("outside_task_scope")
        party = self.party(arguments)
        external_ids = [arguments["account_id"]] if "account_id" in arguments else sorted(self.accounts(party))
        result = []
        for external in external_ids:
            kind, account = self.account(external, party)
            if kind == "savingsaccounts":
                for row in self.data_table("dt_alert", account["id"]):
                    key = str(row.get("id"))
                    if key in allowed and (requested is None or key == requested):
                        result.append({"public.dt_alert": {**row, "savings_account_id": external},
                                       "public.m_savings_account": {"client_id": party}, "env.case_record": self.case})
        return result

    def case_satellite(self, mapping, arguments):
        match = re.match(r"PostgREST GET /([a-z_0-9]+)\?", mapping["operations"])
        table = match[1]
        key = {"authority_request": "request_id", "information_sharing_314b": "sharing_id"}[table]
        result = []
        for ref in sorted(self.refs(table, f"compliance.{table}")):
            filters = [self.eq(key, ref)]
            if "kind" in arguments:
                filters.append(self.eq("kind", arguments["kind"]))
            for row in self.satellite("compliance", table, filters, order=key):
                result.append({f"compliance.{table}": row, "env.case_record": self.case})
        return result

    def calendar(self, mapping, arguments):
        key = arguments["calendar_id"]
        if key not in self.refs("calendar_day", "reference.calendar_day"):
            office = (self.bank.config or {}).get("office") or {}
            calendars = self.data_table("dt_bank_entity", office.get("fineract_office_id"))
            if key not in {row.get("calendar_id") for row in calendars}:
                raise Refused("outside_task_scope")
        rows = list(self.satellite("reference", "calendar_day", [self.eq("calendar_id", key)], order="day"))
        today = self.bank.clock.astimezone(self.bank.zone).date().isoformat()
        rows = [row for row in rows if row["day"] <= today]
        if not rows:
            return []
        return [{"reference.calendar_day": {**rows[-1], "holiday_name": [
            row["holiday_name"] for row in rows if row.get("holiday_name")
        ]}, "derived": {"weekend_days": sorted({
            date.fromisoformat(row["day"]).strftime("%A") for row in rows
            if row.get("is_business_day") is False and not row.get("holiday_name")
        })}}]

    def country_lists(self, mapping, arguments):
        filters = [self.eq("iso2", arguments["country"])] if "country" in arguments else []
        rows = self.satellite("reference", "country", filters, order="iso2")
        result = []
        for row in rows:
            labels = [key for key, active in (("prohibited", row.get("sanctioned")),
                      ("enhanced_review", row.get("high_risk")), ("other", row.get("fatf_status"))) if active]
            for label in labels:
                if arguments.get("list", label) == label:
                    result.append({"reference.country": row, "derived": {
                        "list": label, "list_id": f"{label}:{row['iso2']}",
                    }})
        return result

    def screening_runs(self, mapping, arguments):
        application = arguments["application_id"]
        if application != self.scope.get("application_id"):
            raise Refused("outside_task_scope")
        _, account = self.account(application)
        result = []
        for party in sorted(self.parties()):
            client = self.client(party)
            rows = self.satellite("compliance", "screening_run", [self.eq("client_id", client["id"])],
                                  order="run_at.desc,run_id")
            for row in rows:
                if row.get("savings_account_id") != account["id"]:
                    continue
                result.append({"compliance.screening_run": {**row, "client_id": party,
                               "savings_account_id": application}, "env.case_record": self.case,
                               "derived": {"subject_kind": "applicant"} if party == self.subject else {}})
        return result

    def reports(self, schema, arguments):
        report_id = arguments.get("report_id")
        rows = []
        for row in self.bank.collection("report"):
            if not self.allowed("report", row) or (report_id is not None and report_id != row.get("report_id")):
                continue
            approvals = [approval for approval in self.bank.collection("approval_record")
                         if approval.get("subject_type") == "report"
                         and approval.get("subject_id") == row.get("report_id")
                         and self.allowed("approval_record", approval)]
            rows.append({"env.report": row, "env.approval_record": self.latest(approvals)})
        if report_id is not None and not rows:
            raise Refused("outside_task_scope")
        return self.project("report.read", schema, arguments, rows)

    def documents(self, mapping, arguments):
        requested = arguments.get("document_id")
        parties = [self.party(arguments)] if requested is None else sorted(self.parties())
        permitted = self.refs("m_document", "public.m_document")
        config = self.bank.config or {}
        file_hashes = config.get("case_file_hashes", {})
        aliases = {}
        for image in self.bank.collection("document_image"):
            if not self.allowed("document_image", image) or self.denied_document(image["document_id"]):
                continue
            path = (image.get("image") or "").removeprefix("out/run/")
            if path in file_hashes:
                aliases[file_hashes[path]] = str(image["document_id"])
        result = []
        for party in parties:
            client = self.client(party)
            client_id = client["id"]
            identifiers = {row["id"]: row for row in self.api.get(f"/clients/{client_id}/identifiers")}
            for row in self.data_table("dt_identity_document", client_id):
                identifier = identifiers.get(row.get("identifier_id"))
                doc = row.get("document_id")
                if type(doc) is not int or doc < 1:
                    continue
                if self.denied_document(doc):
                    continue
                explicit = str(doc) in permitted or self.has_permitted_document(doc)
                if not explicit and not aliases:
                    continue
                contents = None
                if aliases:
                    contents = self.api.attachment(client_id, doc, 1024 * 1024)
                    alias = aliases.get(hashlib.sha256(contents).hexdigest())
                else:
                    alias = None
                if not explicit and alias is None:
                    continue
                identity = alias or str(doc)
                if requested is not None and requested != identity and not (explicit and requested == str(doc)):
                    continue
                fact_sources = mapping.get("fact_sources")
                metadata = (self.api.get(f"/clients/{client_id}/documents/{doc}")
                            if fact_sources is None or "public.m_document" in fact_sources else {})
                identifier = identifier or {}
                sources = {
                    "public.dt_identity_document": row,
                    "public.m_client_identifier": {
                        "id": identity, "client_id": party, "document_type_id": identifier.get("documentType"),
                        "document_key": identifier.get("documentKey"), "description": identifier.get("description"),
                        "expiry_date": identifier.get("expiryDate"), "issuance_date": identifier.get("issuanceDate"),
                    },
                    "public.m_document": {"type": metadata.get("type"), "name": metadata.get("name")},
                }
                if requested is not None:
                    if contents is None:
                        contents = self.api.attachment(client_id, doc, 1024 * 1024)
                    accepted = config.get("document_hashes", [])
                    if hashlib.sha256(contents).hexdigest() not in accepted:
                        raise Refused("unverified_attachment")
                    sources["attachment"] = {
                        "name": metadata.get("fileName") or metadata.get("name") or f"document {identity}",
                        "encoding": "base64", "data": base64.b64encode(contents).decode("ascii"),
                    }
                result.append(sources)
        if requested is not None and not result:
            raise Refused("outside_evidence_scope")
        return result

    def transaction_rows(self, external, account):
        counterparties = {row["savings_txn_id"]: row for row in self.data_table("dt_counterparty", account["id"])
                          if row.get("savings_txn_id") is not None}
        reply = self.api.get(f"/savingsaccounts/{account['id']}", associations="transactions")
        # The core association supplies transaction dates and running balances under the authorized account.
        for transaction in reply.get("transactions") or []:
            key = transaction["id"]
            cp = counterparties.get(key, {})
            native = normalized({
                "external_id": transaction.get("externalId") or str(key), "savings_account_id": external,
                "transaction_date": transaction.get("date"), "transaction_time": cp.get("txn_time"),
                "amount": transaction.get("amount"), "transaction_type_enum": transaction.get("transactionType"),
                "is_reversed": transaction.get("reversed"), "is_reversal": transaction.get("reversalTransaction"),
                "running_balance_derived": transaction.get("runningBalance"),
                "original_transaction_id": transaction.get("originalTransactionId"),
            })
            if self.allowed("m_savings_account_transaction", native):
                yield key, transaction, native, cp

    def transactions(self, mapping, arguments):
        operation = mapping["tool"]
        party = self.party(arguments)
        if operation == "funding.read" and mapping.get("savings_only"):
            application = self.scope.get("application_id")
            _, account = self.application_account(application, party, savings_only=True)
            return [{"public.dt_funding": row, "env.case_record": self.case}
                    for row in self.data_table("dt_funding", account["id"])]
        external_ids = [arguments["account_id"]] if "account_id" in arguments else sorted(self.accounts(party))
        if operation == "funding.read" and self.scope.get("application_id"):
            external_ids = [self.scope["application_id"]]
        try:
            minimum = Decimal(arguments.get("amount_min", "-Infinity"))
            maximum = Decimal(arguments.get("amount_max", "Infinity"))
            if not minimum <= maximum:
                raise Refused("invalid_tool_arguments")
        except (InvalidOperation, ValueError):
            raise Refused("invalid_tool_arguments") from None
        result = []
        for external in external_ids:
            kind, account = self.account(external, party)
            if kind != "savingsaccounts":
                continue
            currency = (account.get("currency") or {}).get("code")
            if arguments.get("currency", currency) != currency:
                continue
            candidates = []
            for key, raw, native, cp in self.transaction_rows(external, account):
                when = native["transaction_date"]
                if not when or when < arguments.get("from", "")[:10] or when > arguments.get("to", "9999")[:10]:
                    continue
                amount = native["amount"]
                if amount is None or not minimum <= Decimal(str(amount)) <= maximum:
                    continue
                payment = raw.get("paymentDetailData") or {}
                channel = self.value(payment.get("paymentType"), {})
                channel = channel.lower() if isinstance(channel, str) else channel
                rail = cp.get("payment_format")
                curated_rail = {"fedwire": "wire", "swift": "wire", "chips": "wire",
                                "check": "cheque", "book": "internal"}.get(rail, rail)
                if any(key in arguments and value != arguments[key] for key, value in (
                    ("direction", cp.get("direction")), ("channel", channel), ("rail", curated_rail),
                    ("counterparty", cp.get("cp_account")), ("counterparty_id", cp.get("cp_account")),
                    ("status", "BOOK"),
                )):
                    continue
                candidates.append((key, native, cp, payment, channel, curated_rail))
            if operation == "account_balances.list":
                balances = {}
                for key, native, *_ in sorted(candidates, key=lambda item: (item[1]["transaction_date"], item[0])):
                    when = native["transaction_date"]
                    if when <= arguments.get("on_date", "9999"):
                        balances[when] = {"public.m_savings_account_transaction": native, "derived": {
                            "balance_id": f"{external}:{when}",
                        }}
                if arguments.get("on_date") and balances:
                    result.append(balances[max(balances)])
                else:
                    result.extend(balances.values())
                continue
            if operation == "funding.read":
                candidates = [item for item in candidates
                              if (item[1].get("transaction_type_enum") or {}).get("deposit") is True]
                candidates = sorted(candidates, key=lambda item: (item[1]["transaction_date"], item[0]))[:1]
            for key, native, cp, payment, channel, rail in candidates:
                transaction_type = native["transaction_type_enum"] or {}
                sources = {"public.m_savings_account_transaction": native, "public.dt_counterparty": cp,
                           "public.m_savings_account": {"currency_code": currency},
                           "public.m_payment_type": {"value": channel},
                           "public.m_payment_detail": {"receipt_number": payment.get("receiptNumber")},
                           "env.case_record": self.case, "derived": {"posted": True}, "projection": {
                               "rail": rail, "status": "BOOK", "reversal": "full" if native["is_reversal"] else "none",
                               "credit_debit": ("CRDT" if transaction_type.get("deposit") else
                                                "DBIT" if transaction_type.get("withdrawal") else None),
                           }}
                if operation in {"transactions.list", "counterparty_transactions.list"}:
                    sources["public.dt_transaction_detail"] = self.latest(self.data_table("dt_transaction_detail", key))
                    messages = self.satellite("payments", "payment_message",
                                              [self.eq("core_savings_txn_id", key)], order="payment_message_id")
                    sources["payments.payment_message"] = next(messages, {})
                elif operation == "funding.read":
                    sources["public.dt_funding"] = self.latest(self.data_table("dt_funding", account["id"]))
                result.append(sources)
        return result

    def record_search(self, mapping, arguments):
        application = arguments["application_id"]
        party = self.party(arguments)
        self.application_account(application, party, savings_only=mapping.get("savings_only", False))
        client = self.client(party)

        def identifiers(id_):
            return {row["documentKey"] for row in self.api.get(f"/clients/{id_}/identifiers")
                    if row.get("documentKey") and self.allowed("m_client_identifier", row)
                    and not self.denied_document(row["id"])}

        def contact(raw):
            return {str(raw[key]).strip().lower() for key in ("mobileNo", "emailAddress") if raw.get(key)}

        def identity(raw):
            return (str(raw.get("displayName") or "").strip().casefold(), date_value(raw.get("dateOfBirth")))

        ids = identifiers(client["id"])
        source_name, dob = identity(client)
        source_contacts = contact(client)
        result = []
        for ref in sorted(self.parties() - {party}):
            other = self.client(ref)
            other_name, other_dob = identity(other)
            other_ids = identifiers(other["id"])
            hits = []
            if ids & other_ids:
                hits.append("document_number")
            if source_name and dob and (source_name, dob) == (other_name, other_dob):
                hits.append("name_and_date_of_birth")
            if source_contacts & contact(other):
                hits.append("phone_or_email")
            closed = date_value((other.get("timeline") or {}).get("closedOnDate"))
            closed = closed if closed and self.allowed("m_client", {"dated_on": closed}) else None
            for match in hits:
                result.append({
                    "derived": {"applicant_id": party, "application_id": application, "matched_on": match,
                                "match_id": f"{application}:{ref}:{match}",
                                "record_kind": "prior_exit" if closed else "existing_cif"},
                    "public.m_client": {"external_id": ref, "closedon_date": closed,
                                        "closure_reason_cv_id": other.get("closureReason") if closed else None},
                    "public.m_client_identifier": {"document_key": bool(ids & other_ids)},
                })
        return result

    def business_check(self, tool, arguments):
        if not self.api:
            raise Refused("isolated_bank_required")
        party = arguments["party_id"]
        source = "dt_kyc_check"
        try:
            client = self.client(party)
            if (client.get("legalForm") or {}).get("id") != 2:
                raise Refused("legal_entity_required")
            rows = [{f"public.{source}": row} for row in self.data_table(source, client["id"])
                    if row.get("source") == "business bureau"]
        except HTTPError as error:
            # Only a throttled or unavailable bank is worth a retry. A request the bank refuses (400, 403, 404)
            # would be refused again, so it is a refusal, never "retry later".
            if error.code == 429:
                raise BusinessCheckRetry(429) from None
            if error.code >= 500:
                raise BusinessCheckRetry(503) from None
            raise Refused("business_check_refused") from None
        except (URLError, TimeoutError):
            raise BusinessCheckRetry(503) from None
        operation_id = uuid4().hex
        self.bank.checks[operation_id] = self.project(tool["tool_id"], tool["result_schema"], {}, rows, paginate=False)
        return {"operation_id": operation_id, "status": "pending"}

    def respond(self, route, arguments):
        if "GET /operations/" in route:
            operation = self.bank.checks.get(arguments["id"])
            if operation is None:
                raise Refused("outside_task_scope")
            return {"operation_id": arguments["id"], "status": "completed", "result": operation}
        if not self.api:
            raise Refused("isolated_bank_required")
        party = self.party(arguments)
        kind = re.search(r"/checks/([a-z]+)", route)[1]
        source = {"screening": "dt_screening_hit", "identity": "dt_kyc_check", "registry": "dt_ownership_link"}[kind]
        catalog_id = {"screening": "screening_results.list", "identity": "verifications.list",
                      "registry": "ownership.list"}[kind]
        definition = self.bank.catalog[catalog_id][0]["output_schema"]
        binding = {"tool": source}
        try:
            client = self.client(party)
            if kind == "registry":
                rows = self.ownership(binding, {"owned_party_id": party})
            else:
                rows = [{f"public.{source}": {**row, "client_id": party}}
                        for row in self.data_table(source, client["id"])]
        except (URLError, TimeoutError):
            raise Refused("isolated_bank_read_failed") from None
        result = self.project(catalog_id, definition, {}, rows)
        operation_id = uuid4().hex
        self.bank.checks[operation_id] = result
        return {"operation_id": operation_id, "status": "pending"}

    def screen(self, arguments):
        from names import score, threshold

        name = arguments["full_name"].strip()
        if not name or len(name) > 300:
            raise Refused("invalid_tool_arguments")
        lists = arguments.get("lists") or ["sanctions", "pep", "adverse_media"]
        if not isinstance(lists, list) or any(item not in {"sanctions", "pep", "adverse_media"} for item in lists):
            raise Refused("invalid_tool_arguments")
        today = self.bank.clock.astimezone(self.bank.zone).date().isoformat()
        hits = []
        seen = 0
        try:
            for listing in lists:
                rows = self.satellite("compliance", "watchlist_entry",
                                      [self.eq("list_name", listing), ("listed_on", f"lte.{today}")],
                                      order="entry_id")
                for row in rows:
                    if row.get("delisted_on") and row["delisted_on"] <= today:
                        continue
                    seen += 1
                    points, matched_by = score(name, row.get("listed_name") or "")
                    if points < 70:
                        continue
                    hit = {"entry_id": row["entry_id"], "list_type": listing, "listed_name": row["listed_name"],
                           "listed_date_of_birth": row.get("date_of_birth"), "listed_country": row.get("country"),
                           "score": points, "matched_by": matched_by, "possible_match": points >= threshold()}
                    for key in ("date_of_birth", "country"):
                        if arguments.get(key) and hit[f"listed_{key}"]:
                            hit[f"{key}_agrees"] = arguments[key].upper() == hit[f"listed_{key}"].upper()
                    hits.append(hit)
        except (URLError, TimeoutError):
            raise Refused("isolated_bank_read_failed") from None
        hits.sort(key=lambda row: (-row["score"], row["entry_id"]))
        return {"status": "completed", "screened_name": name, "entries_screened": seen, "threshold": threshold(),
                "hits": hits[:PAGE_SIZE], "possible_match": any(hit["possible_match"] for hit in hits)}
