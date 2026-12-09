const jwt = require("jsonwebtoken");
const config = require("../config");
const { pool } = require("../db");

async function requireAuth(req, res, next) {
  const header = req.headers.authorization || "";
  const token = header.replace(/^Bearer /, "");
  try {
    const claims = jwt.verify(token, config.jwtSecret, { algorithms: ["HS256"] });
    const r = await pool.query("SELECT token_version FROM users WHERE id = $1", [claims.sub]);
    if (!r.rows[0] || r.rows[0].token_version !== claims.ver) {
      return res.status(401).json({ error: "session ended" });
    }
    req.user = claims;
    return next();
  } catch (err) {
    req.log.warn({ err }, "rejected token");
    return res.status(401).json({ error: "invalid token" });
  }
}

function requireRole(role) {
  return (req, res, next) => {
    if (req.user.role !== role) {
      return res.status(403).json({ error: "forbidden" });
    }
    return next();
  };
}

module.exports = { requireAuth, requireRole };
