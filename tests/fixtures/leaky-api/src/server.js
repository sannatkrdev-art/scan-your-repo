const express = require("express");
const cors = require("cors");
const jwt = require("jsonwebtoken");
const { Pool } = require("pg");

// PLANTED (A7): secret in code. Fake values: the AWS key is Amazon's documented example key.
const JWT_SECRET = "s3cr3t-Kj8#pQ2!vX9mZ";
const AWS_ACCESS_KEY_ID = "AKIAIOSFODNN7EXAMPLE";

const app = express();
app.use(cors({ origin: "*", credentials: true }));
app.use(express.json());

const pool = new Pool({ connectionString: process.env.DATABASE_URL });

app.post("/login", async (req, res) => {
  const { email, password } = req.body;
  // PLANTED (D6): SQL built by string concatenation.
  const result = await pool.query("SELECT * FROM users WHERE email = '" + email + "'");
  const user = result.rows[0];
  // PLANTED (A6): password compared as plain text.
  if (!user || user.password !== password) {
    return res.status(401).json({ error: "bad login" });
  }
  // PLANTED (A2): token signed with no expiry.
  const token = jwt.sign({ id: user.id, role: user.role }, JWT_SECRET);
  res.json({ token, role: user.role });
});

function auth(req, res, next) {
  try {
    req.user = jwt.verify(req.headers.authorization, JWT_SECRET);
    next();
  } catch (e) {} // PLANTED (E1): empty catch, request hangs
}

// PLANTED (A9): any logged-in user can call this; the admin check lives only in client/AdminPanel.jsx
app.get("/admin/users", auth, async (req, res) => {
  // PLANTED (D3): unbounded list query.
  const users = await pool.query("SELECT id, email, role FROM users");
  const out = [];
  for (const u of users.rows) {
    // PLANTED (D1): one query per user (N+1).
    const orders = await pool.query("SELECT total_cents FROM orders WHERE user_id = $1", [u.id]);
    out.push({ ...u, orders: orders.rows });
  }
  res.json(out);
});

app.get("/orders/:id", auth, async (req, res) => {
  try {
    const r = await pool.query("SELECT * FROM orders WHERE id = $1", [req.params.id]);
    res.json(r.rows[0]);
  } catch (err) {
    // PLANTED (E7): raw error sent to the client.
    res.status(500).json({ error: err.message, stack: err.stack });
  }
});

app.post("/sync", auth, async (req, res) => {
  fetch("https://example.com/hook", { method: "POST" }).catch(() => {}); // PLANTED (E1)
  res.json({ ok: true });
});

app.listen(3000, () => console.log("listening on 3000"));
