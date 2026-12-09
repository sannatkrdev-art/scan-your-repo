const express = require("express");
const { pool } = require("../db");
const { requireAuth, requireRole } = require("../middleware/auth");

const router = express.Router();

router.get("/users", requireAuth, requireRole("admin"), async (req, res, next) => {
  try {
    const limit = Math.min(Number(req.query.limit) || 50, 100);
    const offset = Number(req.query.offset) || 0;
    const users = await pool.query("SELECT id, email, role FROM users ORDER BY id LIMIT $1 OFFSET $2", [limit, offset]);
    const ids = users.rows.map((u) => u.id);
    // One query for all users' orders instead of one per user.
    const orders = await pool.query("SELECT user_id, total_cents FROM orders WHERE user_id = ANY($1)", [ids]);
    const byUser = new Map();
    for (const o of orders.rows) {
      if (!byUser.has(o.user_id)) byUser.set(o.user_id, []);
      byUser.get(o.user_id).push(o);
    }
    res.json(users.rows.map((u) => ({ ...u, orders: byUser.get(u.id) || [] })));
  } catch (err) {
    next(err);
  }
});

module.exports = router;
