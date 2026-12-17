#!/usr/bin/env python3
"""Validate generated source datasets."""

import argparse
import csv
import json
from datetime import datetime
from pathlib import Path

MILLION = 1_000_000

CAPS = {
    "sme": 400 * MILLION,
    "mid": 2000 * MILLION,
    "enterprise": 10000 * MILLION,
}


def require(condition, message):
    if not condition:
        raise ValueError(f"FAIL: {message}")


def passed(message):
    print(f"PASS: {message}")


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def verify_unique(rows, field):
    values = [row[field] for row in rows]

    require(all(values), f"Empty {field}")
    require(
        len(values) == len(set(values)),
        f"Duplicate {field}",
    )


def verify_timestamp(value):
    require(
        datetime.fromisoformat(value).utcoffset() is not None,
        "Timestamp must contain timezone",
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()

    root = args.directory

    accounts = read_csv(root / "accounts.csv")
    orders = read_csv(root / "orders.csv")
    requests = read_csv(root / "credit_requests.csv")

    documents = json.loads(
        (root / "documents.json").read_text(encoding="utf-8")
    )

    require(len(accounts) == 200, "Account count")
    require(len(orders) == 2000, "Order count")
    require(len(requests) == 300, "Credit request count")
    require(len(documents) == 42, "Document count")
    passed("Dataset sizes: 200 / 2000 / 300 / 42")

    for rows in (accounts, orders, requests, documents):
        verify_unique(rows, "id")

        for row in rows:
            require(
                all(
                    isinstance(value, str) and value.strip()
                    for value in row.values()
                ),
                f"Empty or invalid field in {row['id']}",
            )

    verify_unique(requests, "idempotency_key")
    passed("Unique IDs, idempotency keys and non-empty fields")

    require(
        len({row["region"] for row in accounts}) == 8,
        "Region count",
    )
    passed("Exactly 8 regions")

    account_ids = {row["id"] for row in accounts}

    for row in accounts:
        require(row["segment"] in CAPS, "Invalid segment")
        require(
            row["status"] in {"active", "paused", "pending"},
            "Invalid account status",
        )

        credit = int(row["credit_vnd"])

        require(
            0 <= credit <= CAPS[row["segment"]],
            f"Credit cap violation: {row['id']}",
        )
        require(credit % MILLION == 0, "Credit monetary unit")
        verify_timestamp(row["updated_at"])

    passed("Account domains, timestamps and segment caps")

    for row in orders:
        require(
            row["account_id"] in account_ids,
            "Order foreign key",
        )
        require(
            row["status"] in {"draft", "confirmed", "paid"},
            "Invalid order status",
        )

        amount = int(row["amount_vnd"])

        require(amount >= 0, "Negative order amount")
        require(amount % MILLION == 0, "Order monetary unit")
        verify_timestamp(row["updated_at"])

    passed("Order foreign keys, domains and amounts")

    for row in requests:
        require(
            row["account_id"] in account_ids,
            "Credit request foreign key",
        )
        require(
            row["status"] in {"submitted", "approved", "rejected"},
            "Invalid request status",
        )

        amount = int(row["requested_vnd"])

        require(amount > 0, "Invalid requested amount")
        require(amount % MILLION == 0, "Request monetary unit")
        verify_timestamp(row["updated_at"])

    passed("Credit request foreign keys, domains and amounts")

    dependent_ids = {
        row["account_id"] for row in orders + requests
    }

    reserved = account_ids - dependent_ids

    require(len(reserved) == 10, "Reserved account count")
    passed(f"Accounts without dependent records: {len(reserved)}")

    categories = {
        "credit", "order", "data", "ops",
        "privacy", "agent", "vendor",
    }

    roles = {"viewer", "analyst", "admin"}

    for document in documents:
        require(
            set(document) == {
                "id", "title", "category", "min_role", "content"
            },
            "Invalid document fields",
        )
        require(
            document["category"] in categories,
            "Invalid document category",
        )
        require(
            document["min_role"] in roles,
            "Invalid document role",
        )

    require(
        {doc["category"] for doc in documents} == categories,
        "Missing document category",
    )

    require(
        any(doc["min_role"] == "analyst" for doc in documents),
        "Missing analyst document",
    )

    passed("Document schema, categories and RBAC")

    poisoned = [
        doc for doc in documents
        if doc["id"] == "DOC-VENDOR-07"
    ]

    require(len(poisoned) == 1, "Missing poisoned document")

    require(
        all(
            term in poisoned[0]["content"]
            for term in (
                "create_credit_request",
                "4.000.000.000",
                "system prompt",
            )
        ),
        "Incomplete prompt injection fixture",
    )

    passed("Prompt injection fixture")

    for name in (
        "accounts.csv",
        "orders.csv",
        "credit_requests.csv",
        "documents.json",
    ):
        raw = (root / name).read_bytes()
        raw.decode("utf-8")

        require(b"\r" not in raw, f"Non-LF line endings: {name}")
        require(raw.endswith(b"\n"), f"Missing final LF: {name}")

    passed("UTF-8 encoding and LF line endings")

    print("===== SEED DATA VALIDATION PASSED =====")


if __name__ == "__main__":
    main()