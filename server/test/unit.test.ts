import { describe, expect, it } from "vitest";
import { level, renderCard, shortTokens } from "../src/card";
import { createVerify, generateKeyPairSync } from "node:crypto";
import { appJwt, prOwner, prQuery } from "../src/github";
import { computeProfile, streaks } from "../src/profile";
import { BadRow, checkRow } from "../src/rows";

function slots(...indexes: number[]): string {
  const b = new Uint8Array(36);
  for (const i of indexes) b[i >> 3] |= 1 << (i & 7);
  return btoa(String.fromCharCode(...b));
}

const base = {
  host: "laptop",
  date: "2026-11-20",
  tokens: { "claude-opus-5-5": [10, 500, 1000, 100] },
  slots: slots(100, 101, 102),
  sessions: 1,
  prompts: 3,
  commits: 2,
  lines_added: 40,
  lines_removed: 3,
  languages: { Python: 4 },
  prs: ["https://github.com/dev/shop/pull/7"],
};

describe("checkRow", () => {
  it("accepts a valid row and fills defaults", () => {
    const r = checkRow(base);
    expect(r.tool_calls).toBe(0);
    expect(r.legacy).toBe(false);
    expect(r.tokens["claude-opus-5-5"]).toEqual([10, 500, 1000, 100]);
  });

  it("refuses bad values", () => {
    expect(() => checkRow({ ...base, date: "2026-13-40" })).toThrow(BadRow);
    expect(() => checkRow({ ...base, host: "a b" })).toThrow(BadRow);
    expect(() => checkRow({ ...base, prompts: -1 })).toThrow(BadRow);
    expect(() => checkRow({ ...base, prs: ["https://evil.example/pull/1"] })).toThrow(BadRow);
    expect(() => checkRow({ ...base, tokens: { m: [0, 300_000_000, 0, 0] } })).toThrow(/output tokens/);
    expect(() => checkRow({ ...base, slots: "abc" })).toThrow(BadRow);
    expect(() => checkRow({ ...base, date: "2099-01-01" })).toThrow(/range/);
  });
});

describe("computeProfile", () => {
  const now = new Date("2026-11-22T12:00:00Z");

  it("counts the union of active slots once when two hosts share a day", () => {
    const a = checkRow(base);
    const b = checkRow({ ...base, host: "macmini", slots: slots(101, 102, 103), prs: [] });
    const p = computeProfile("dev", [a, b], [], now);
    expect(p.activity.daily_minutes["2026-11-20"]).toBe(20); // slots 100..103
    expect(p.tokens.total).toBe(2 * 1610);
    expect(p.hosts).toBe(2);
    expect(p.outcomes.prs).toBe(1);
  });

  it("counts a PR as merged only after the server check, with the owner as the author", () => {
    const r = checkRow({
      ...base,
      prs: ["https://github.com/dev/shop/pull/7", "https://github.com/dev/shop/pull/8", "https://github.com/x/y/pull/1"],
    });
    const p = computeProfile("Dev", [r], [
      { url: "https://github.com/dev/shop/pull/7", state: "MERGED", merged: 1, author: "dev" },
      { url: "https://github.com/dev/shop/pull/8", state: "MERGED", merged: 1, author: "someone" },
      { url: "https://github.com/x/y/pull/1", state: null, merged: 0, author: null },
    ], now);
    expect(p.outcomes.merged_prs_verified).toBe(1);
    expect(p.outcomes.prs_checked).toBe(2);
    expect(p.outcomes.merged_pr_repositories).toBe(1);
    expect(p.months[0].merged_prs).toBe(1);
  });

  it("marks estimated tokens and days with no minutes", () => {
    const legacy = checkRow({ host: "laptop", date: "2026-10-01", legacy: true, approx_tokens: 5000, sessions: 2 });
    const p = computeProfile("dev", [legacy, checkRow(base)], [], now);
    expect(p.activity.daily_minutes["2026-10-01"]).toBeNull();
    expect(p.tokens.approx).toBe(5000);
    expect(p.activity.active_days).toBe(2);
  });
});

describe("streaks", () => {
  it("finds the longest and the current streak", () => {
    expect(streaks(["2026-11-01", "2026-11-02", "2026-11-03", "2026-11-10", "2026-11-11"], "2026-11-12")).toEqual({
      longest: 3,
      current: 2,
    });
    expect(streaks([], "2026-11-12")).toEqual({ longest: 0, current: 0 });
  });
});

describe("card", () => {
  it("formats numbers as the CLI does", () => {
    expect(shortTokens(19.02e9)).toBe("19B");
    expect(shortTokens(4.56e6)).toBe("4.6M");
    expect(shortTokens(345_600)).toBe("346k");
    expect(level(null)).toBe(2);
    expect(level(400)).toBe(4);
  });

  it("renders an SVG and escapes the login", () => {
    const p = computeProfile("a<b", [checkRow(base)], [], new Date("2026-11-22T00:00:00Z"));
    const svg = renderCard(p, "auto", new Date("2026-11-22T00:00:00Z"));
    expect(svg.startsWith("<svg")).toBe(true);
    expect(svg).toContain("a&lt;b");
    expect(svg).toContain("2026-11-20: 15 min");
  });
});

describe("prQuery", () => {
  it("builds one aliased query per PR", () => {
    const q = prQuery(["https://github.com/dev/shop/pull/7"]);
    expect(q).toContain('p0: repository(owner: "dev", name: "shop") { pullRequest(number: 7)');
  });
});

describe("GitHub App", () => {
  it("signs a JWT with a PKCS#1 key from GitHub", async () => {
    const k = generateKeyPairSync("rsa", { modulusLength: 2048 });
    const pem = k.privateKey.export({ type: "pkcs1", format: "pem" }).toString();
    const now = Date.parse("2026-12-01T00:00:00Z");
    const jwt = await appJwt({ GITHUB_API: "", GITHUB_APP_ID: "77", GITHUB_APP_KEY: pem }, now);
    const [h, c, s] = jwt.split(".");
    const v = createVerify("RSA-SHA256");
    v.update(`${h}.${c}`);
    expect(v.verify(k.publicKey, Buffer.from(s, "base64url"))).toBe(true);
    const claims = JSON.parse(Buffer.from(c, "base64url").toString());
    expect(claims.iss).toBe("77");
    expect(claims.exp - claims.iat).toBeLessThanOrEqual(600);
  });

  it("finds the owner of a PR", () => {
    expect(prOwner("https://github.com/KerpakTech/app/pull/3")).toBe("kerpaktech");
    expect(prOwner("https://example.com/x")).toBeNull();
  });
});
