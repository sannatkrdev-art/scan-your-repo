const { Pool } = require("pg");
const config = require("./config");

// One pool for the whole process.
const pool = new Pool({ connectionString: config.databaseUrl, max: 10, idleTimeoutMillis: 30000 });

module.exports = { pool };
