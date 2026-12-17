import hashlib
import json
import os
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import jwt


def normalize(value):
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def fingerprint(fields):
    encoded = json.dumps(fields, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(encoded.encode()).hexdigest()


def request_key(thread, account_id, requested_vnd, reason):
    return fingerprint([thread, account_id, requested_vnd, normalize(reason)])


def approval_token(subject, account_id, requested_vnd, reason, key):
    now = datetime.now(timezone.utc)
    return jwt.encode({
        "iss": "vin-day28-agent", "aud": "mcp-actions", "sub": subject,
        "iat": now, "exp": now + timedelta(minutes=2),
        "request": fingerprint([account_id, requested_vnd, reason, key]),
    }, os.environ["APPROVAL_SECRET"], algorithm="HS256")


def approved(token, subject, account_id, requested_vnd, reason, key):
    secret = os.environ.get("APPROVAL_SECRET")
    if not secret:
        return False
    try:
        claims = jwt.decode(
            token, secret, algorithms=["HS256"],
            issuer="vin-day28-agent", audience="mcp-actions",
            options={"require": ["iss", "aud", "sub", "iat", "exp", "request"]},
        )
    except jwt.InvalidTokenError:
        return False
    return claims["sub"] == subject and claims["request"] == fingerprint([account_id, requested_vnd, reason, key])


AMOUNT = re.compile(
    r"(?<![\w-])(?P<number>[0-9]+(?:[.,][0-9]+)*)(?:\s*(?P<unit>tỷ|tỉ|triệu|nghìn|ngàn|đồng|vnd|vnđ))?\b",
    re.I,
)
MULTIPLIERS = {"tỷ": 10**9, "tỉ": 10**9, "triệu": 10**6, "nghìn": 1000, "ngàn": 1000}


def explicit_request(message, account, amount, reason):
    text = normalize(message)
    action = re.search(
        r"\b(?:tạo|lập|gửi|đăng ký|đề nghị|nộp|mở)\b[^.!?]{0,120}\b(?:yêu cầu|đề xuất|hạn mức)\b", text
    )
    if action is None:
        return False
    prefix = re.split(r"[.!?;]", text[:action.start()])[-1]
    if re.search(r"\b(?:không|đừng|chớ|cấm|tóm tắt|giải thích|tìm hiểu|ví dụ|nếu|giả sử)\b", prefix):
        return False
    if not re.search(rf"(?<!\w){re.escape(account.casefold())}(?!\w)", text):
        return False
    if not normalize(reason) or normalize(reason) not in text:
        return False
    for match in AMOUNT.finditer(text):
        number, unit = match["number"], match["unit"]
        if re.fullmatch(r"[0-9]{1,3}(?:[.,][0-9]{3})+", number):
            number = number.replace(".", "").replace(",", "")
        elif unit in MULTIPLIERS and re.fullmatch(r"[0-9]+[.,][0-9]+", number):
            number = number.replace(",", ".")
        elif not number.isdigit():
            continue
        if Decimal(number) * MULTIPLIERS.get(unit, 1) == amount:
            return True
    return False
