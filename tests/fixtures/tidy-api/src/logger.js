const pino = require("pino");

module.exports = pino({ level: "info", redact: ["req.headers.authorization", "password"] });
