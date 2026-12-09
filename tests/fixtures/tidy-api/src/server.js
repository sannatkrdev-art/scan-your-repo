const express = require("express");
const cors = require("cors");
const helmet = require("helmet");
const Sentry = require("@sentry/node");
const pinoHttp = require("pino-http");
const config = require("./config");
const logger = require("./logger");
const authRoutes = require("./routes/auth");
const adminRoutes = require("./routes/admin");

Sentry.init({ dsn: config.sentryDsn });

const app = express();
app.use(helmet());
app.use(cors({ origin: config.corsOrigin, credentials: true }));
app.use(express.json({ limit: "100kb" }));
app.use(pinoHttp({ logger }));

app.use("/auth", authRoutes);
app.use("/admin", adminRoutes);

app.post("/sync", async (req, res, next) => {
  try {
    await fetch("https://example.com/hook", { method: "POST", signal: AbortSignal.timeout(5000) });
    res.json({ ok: true });
  } catch (err) {
    next(err);
  }
});

// Central error handler: log everything, return a safe message.
app.use((err, req, res, next) => {
  Sentry.captureException(err);
  req.log.error({ err }, "request failed");
  res.status(err.status || 500).json({ error: "Something went wrong", requestId: req.id });
});

process.on("unhandledRejection", (reason) => {
  logger.fatal({ reason }, "unhandled rejection");
  process.exit(1);
});

app.listen(config.port, () => logger.info({ port: config.port }, "listening"));

module.exports = app;
