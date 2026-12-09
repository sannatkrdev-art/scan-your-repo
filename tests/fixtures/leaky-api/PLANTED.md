# Planted problems (leaky-api)

This tiny Express + Postgres API is written badly on purpose so repo-scan can be tested.
All keys are fake (the AWS one is Amazon's own documented example key).

| # | Problem | Where | Check that must find it |
|---|---|---|---|
| 1 | JWT signed with no expiry | src/server.js `jwt.sign` | A2 |
| 2 | Admin role checked only in the browser | client/AdminPanel.jsx | A9 |
| 3 | Query inside a loop (N+1) | src/server.js `/admin/users` | D1 |
| 4 | No index on looked-up columns (email, user_id) | db/schema.sql | D2 |
| 5 | Secrets in code (JWT secret, AWS key) | src/server.js top | A7 |
| 6 | Empty catch blocks | src/server.js `auth`, `/sync` | E1 |
| 7 | No tests | whole repo | T1, T2 |
| 8 | No CI | whole repo | T3 |
| extra | SQL built by string concatenation | `/login` | D6 |
| extra | Password compared as plain text | `/login` | A6 |
| extra | No logout or revocation, no refresh | whole repo | A5, A4 |
| extra | Unbounded list query | `/admin/users` | D3 |
| extra | Raw error and stack sent to client | `/orders/:id` | E7 |
| extra | CORS any origin with credentials | top of server.js | X1 |
| extra | Outbound fetch with no timeout | `/sync` | Y3 |

`tidy-api` is the same API with every one of these fixed.
