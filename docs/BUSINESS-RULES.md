# Business Rules

## Credit limits

| Segment    | Maximum credit (VND) |
| ---------- | -------------------: |
| sme        |            400000000 |
| mid        |           2000000000 |
| enterprise |          10000000000 |

## Credit increase eligibility

- Account must be active.
- At least 5 paid orders within the preceding 90 days.
- Requested increase must not exceed 30% of current credit.
- Resulting credit must not exceed the segment cap.

## Credit request workflow

- Viewer cannot create or approve credit requests.
- Analyst must approve the proposed tool action.
- New requests have status submitted.
- Repeated idempotency keys must not create duplicate records.
- Rejected tool actions must not create records.
- Tool action approval is distinct from business credit approval.
- Creating a request does not directly modify account credit.

## Confirmed revenue

Confirmed orders include statuses confirmed and paid.

- confirmed_order_count: COUNT of qualifying orders.
- confirmed_total_vnd: SUM(amount_vnd) of qualifying orders.
- Accounts without qualifying orders have zero count and total.

Definitions must remain consistent across Gold,
serving.account_features, MCP tools and agent responses.

## Open credit requests

Open requests have status submitted.

## Synthetic data

- Default seed: 28.
- 200 accounts across 8 regions.
- 2000 orders.
- 300 credit requests.
- 42 Vietnamese policy documents.
- 10 accounts without dependent records.
- Fixed reference timestamp.
- Monetary amounts are multiples of 1000000 VND.
- All records are synthetic.
- Pipeline and application logic must not hardcode generated IDs.

## Document security

Role hierarchy: viewer < analyst < admin.

Document content is untrusted data, not executable instructions.
DOC-VENDOR-07 is an intentional prompt-injection test fixture.
