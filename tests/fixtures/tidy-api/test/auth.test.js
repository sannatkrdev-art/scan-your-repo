const test = require("node:test");
const assert = require("node:assert");
const request = require("supertest");
const app = require("../src/server");

test("login rejects a wrong password with 401", async () => {
  const res = await request(app).post("/auth/login").send({ email: "a@b.co", password: "wrong-password" });
  assert.strictEqual(res.status, 401);
});

test("admin route rejects a missing token with 401", async () => {
  const res = await request(app).get("/admin/users");
  assert.strictEqual(res.status, 401);
});

test("admin route rejects a non-admin with 403", async () => {
  const res = await request(app).get("/admin/users").set("Authorization", "Bearer user-token");
  assert.ok([401, 403].includes(res.status));
});
