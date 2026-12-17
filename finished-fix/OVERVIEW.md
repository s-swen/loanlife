
# LedgerBridge: loan lifecycle and balances

## Background

LedgerBridge is an in-memory loan service with bugs affecting loan retrieval, funding balances, and repayments. Repair the core business logic while preserving the existing public API and maintaining data consistency under concurrent requests.

## Task

Repair the loan service to support **loan creation and retrieval, funding, repayment, balance management, and concurrency safety**. The service must validate amounts and users, enforce loan state transitions from `pending` to `active` to `repaid`, maintain balance conservation during transfers, and prevent concurrent operations from corrupting loan or balance state. Returned data must also remain isolated from the service's internal state.

## What This Problem Tests

- **In-memory data modeling** and loan lifecycle management
- **State transitions** and business-rule validation
- **Balance transfers** and conservation
- **Input validation** and error handling
- **Concurrency control** and thread safety
- **Atomic state updates** under concurrent funding
- **Consistency** when operations fail
- **Snapshot isolation** for returned data
- **State persistence** and instance isolation
- **Core language features and standard library APIs** for data management and service design

---

## Next step

This page is a short overview. The full problem statement — detailed requirements, which files to edit, and how to run the tests — is in [README.md](./README.md). Read it before you start.
