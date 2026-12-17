# CP1 — Core Infrastructure

Date: 2026-12-17
Status: PASS WITH DOCUMENTED DEVIATIONS

## Acceptance Results

- PostgreSQL: PASS
- MinIO: PASS
- Qdrant: PASS
- Local vLLM embedding: PASS
- LiteLLM Gateway: PASS
- Gemini chat completion: PASS
- Gemini function calling: PASS
- Embedding dimensions: 384
- Local embedding cost: 0
- Spend accounting: PASS
- Prometheus metric names exported: 69
- Makefile targets: 6/6 executed successfully
- Make up idempotency: PASS
- Stop/start lifecycle: PASS
- Persistent volumes retained: 3/3
- Previous inference records retained: 3/3
- MinIO buckets retained: 3/3
- Core services healthy: 5/5
- Final verification exit code: 0
- Evidence write exit code: 0

## Implementation Decisions

1. Docker has 6 CPUs and approximately 9.71 GiB RAM.
   This is below the recommended 12 GiB.
   Use staged service deployment and Compose profiles
   in subsequent checkpoints.

2. MinIO is built from pinned upstream source releases.

3. Secret files are stored outside the repository on
   the WSL ext4 filesystem with permission 600.

4. The embedding model uses a maximum sequence length
   of 128 instead of 512, matching its configured limit.

5. Gemini 3.5 Flash Lite is used through Gemini Free Tier.

6. The unsupported temperature parameter was removed
   from Gemini requests.

7. Docker uses runc. Sandbox hardening will be
   implemented in the relevant subsequent checkpoint.

## Incident and Recovery

The initial final acceptance run was interrupted by
SIGINT while waiting for LiteLLM startup.

All five services subsequently became healthy.
Acceptance resumed without repeating the stop operation.

Persistent state and functional regression tests passed.

## Remaining Limitations

- Full-stack resource capacity has not been verified.
- Provider fallback is not implemented.
- Embedding model revision is not pinned by commit SHA.
- Budget exhaustion enforcement has not been tested.
- Fresh installation on another machine is unverified.
- Table-level database permissions are deferred to CP2.
- Free Tier budget deviation requires instructor confirmation.

## Evidence

Raw execution logs: evidence/cp1-core.txt

Final acceptance marker:
===== CP1 FINAL ACCEPTANCE PASSED =====
