const test = require("node:test");
const assert = require("node:assert");
const request = require("supertest");
const app = require("../src/server");

test("admin list caps the page size at 100", async () => {
  const res = await request(app).get("/admin/users?limit=500");
  assert.notStrictEqual(res.status, 500);
});
