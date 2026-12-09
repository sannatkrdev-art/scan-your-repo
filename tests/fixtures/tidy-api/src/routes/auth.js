const express = require("express");
const bcrypt = require("bcrypt");
const crypto = require("crypto");
const jwt = require("jsonwebtoken");
const rateLimit = require("express-rate-limit");
const { z } = require("zod");
const config = require("../config");
const { pool } = require("../db");
const { requireAuth } = require("../middleware/auth");

const router = express.Router();
const loginLimiter = rateLimit({ windowMs: 15 * 60 * 1000, limit: 10 });
const LoginBody = z.object({ email: z.string().email(), password: z.string().min(8) });

function signAccess(user) {
  return jwt.sign({ sub: user.id, role: user.role, ver: user.token_version }, config.jwtSecret, {
    algorithm: "HS256",
    expiresIn: config.accessTokenTtl,
  });
}

router.post("/login", loginLimiter, async (req, res, next) => {
  try {
    const { email, password } = LoginBody.parse(req.body);
    const r = await pool.query("SELECT id, role, password_hash, token_version FROM users WHERE email = $1", [email]);
    const user = r.rows[0];
    if (!user || !(await bcrypt.compare(password, user.password_hash))) {
      return res.status(401).json({ error: "bad login" });
    }
    const refreshToken = crypto.randomBytes(32).toString("hex");
    const hash = crypto.createHash("sha256").update(refreshToken).digest("hex");
    await pool.query(
      "INSERT INTO refresh_tokens (user_id, token_hash, expires_at) VALUES ($1, $2, now() + interval '30 days')",
      [user.id, hash],
    );
    return res.json({ accessToken: signAccess(user), refreshToken });
  } catch (err) {
    return next(err);
  }
});

router.post("/logout", requireAuth, async (req, res, next) => {
  try {
    // Bumping token_version revokes every access token for this user.
    await pool.query("UPDATE users SET token_version = token_version + 1 WHERE id = $1", [req.user.sub]);
    await pool.query("DELETE FROM refresh_tokens WHERE user_id = $1", [req.user.sub]);
    return res.status(204).end();
  } catch (err) {
    return next(err);
  }
});

module.exports = router;
