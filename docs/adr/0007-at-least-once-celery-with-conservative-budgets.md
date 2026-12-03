# At-least-once Celery with conservative budgets

d0 treats Celery execution as at-least-once, using dedicated durable Redis, idempotent tasks, one optional Beat scheduler, selective retries, and coordinated visibility/task/shutdown budgets. Flower is restricted and read-only, and monitoring state is not confused with durable business history. We chose explicit loss and duplicate boundaries over an exactly-once illusion so Compose and Helm share one understandable reliability contract and inconsistent production settings can fail validation before handoff.
