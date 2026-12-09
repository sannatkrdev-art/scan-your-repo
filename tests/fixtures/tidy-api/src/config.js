const required = ["DATABASE_URL", "JWT_SECRET", "CORS_ORIGIN"];
for (const name of required) {
  if (!process.env[name]) throw new Error(`Missing env var ${name}`);
}

module.exports = {
  databaseUrl: process.env.DATABASE_URL,
  jwtSecret: process.env.JWT_SECRET,
  corsOrigin: process.env.CORS_ORIGIN,
  sentryDsn: process.env.SENTRY_DSN,
  accessTokenTtl: "15m",
  refreshTokenDays: 30,
  port: Number(process.env.PORT || 3000),
};
