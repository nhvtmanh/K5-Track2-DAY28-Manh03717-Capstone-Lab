"""Live demo on synthetic lab data. Run with make demo."""
import base64
import runpy
import time
from pathlib import Path
from urllib.parse import urlencode

from live_client import bearer, request

checks = runpy.run_path(str(Path(__file__).with_name("verify-cp5.py")))
client = checks["Verify"]()
account = client.account
original = client.credit
changed = original - 1000000 if original > 1000000 else original + 1000000
reason = f"Demo CP7 {client.run_id}"
env = client.env


def facts():
    return request(28116, "/facts/" + account, headers=bearer(env["PIPELINE_TOKEN"]))[0]


def wait_gold(amount, version):
    start = time.monotonic()
    while time.monotonic() - start < 180:
        row = facts()
        if row["credit_vnd"] == amount and row["gold_version"] > version:
            print(f"Gold v{row['gold_version']} credit_vnd={amount} after {time.monotonic()-start:.1f}s")
            return row["gold_version"]
        time.sleep(3)
    raise TimeoutError("Gold publication")


def change(old, new):
    updated = client.sql(f"""UPDATE crm.accounts SET credit_vnd={new}, updated_at=now()
        WHERE id='{account}' AND credit_vnd={old} RETURNING id""")
    assert updated == account, "CRM changed concurrently"


def find_trace(thread):
    credentials = env["LANGFUSE_INIT_PROJECT_PUBLIC_KEY"] + ":" + env["LANGFUSE_INIT_PROJECT_SECRET_KEY"]
    auth = {"Authorization": "Basic " + base64.b64encode(credentials.encode()).decode()}
    params = urlencode({"sessionId": "analyst:" + thread, "name": "agent-chat"})
    for _ in range(30):
        traces = request(28109, "/api/public/traces?" + params, headers=auth)[0]["data"]
        for trace in traces:
            detail = request(28109, "/api/public/traces/" + trace["id"], headers=auth)[0]
            spans = sorted(item["name"] for item in detail["observations"])
            if "create_credit_request" in spans and (detail.get("metadata") or {}).get("outcome") == "done":
                print("Langfuse agent-chat", trace["id"], "spans", spans)
                return
        time.sleep(2)
    raise TimeoutError("Langfuse write span")


before = facts()
assert before["credit_vnd"] == original
version = before["gold_version"]
print(client.start.isoformat(), account, f"Gold v{version}", f"CRM {original} -> {changed}")
change(original, changed)
try:
    version = wait_gold(changed, version)
    result = client.chat(f"Hạn mức tín dụng hiện tại của {account} là bao nhiêu?")
    answer = client.answer(result, ["read_crm"])
    assert checks["mentions_money"](answer, changed)
    print("read_crm", answer)
    amount = changed + 1000000
    proposal = client.chat(f"Tạo yêu cầu nâng hạn mức {amount} VND cho {account}, lý do: {reason}.")
    assert proposal["status"] == "approval_required"
    args = proposal["interrupt"]
    assert (args["account_id"], args["requested_vnd"], args["reason"]) == (account, amount, reason)
    assert client.count_reason(reason) == 0
    print("approval_required", account, amount, reason, "ERP rows=0")
    try:
        approved = input("Approve this synthetic request? [yes/no] ").strip() == "yes"
    except EOFError:
        approved = False
    thread = proposal["thread_id"]
    resumed = client.agent("/chat/resume", {"thread_id": thread, "approve": approved})
    if approved:
        row = client.sql(f"SELECT id, status FROM erp.credit_requests WHERE reason='{reason}'")
        assert client.count_reason(reason) == 1 and row.endswith("|submitted")
        assert row.split("|")[0] in client.answer(resumed, ["create_credit_request"])
        print("Approved by analyst, ERP rows=1", row)
        find_trace(thread)
    else:
        assert client.count_reason(reason) == 0
        print("Rejected, ERP rows=0")
finally:
    change(changed, original)
    print("CRM restored", account)
    wait_gold(original, version)
