import assert from "node:assert/strict";
import { test } from "node:test";
import { isSmallMac } from "./aiHelper.ts";

const mac = (chrome: string, deviceMemory?: number) => ({ userAgent: `Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) ${chrome} Safari/537.36`, deviceMemory });

test("a new Chrome tells a Mac with less than 16 GB from others", () => {
  assert.equal(isSmallMac(mac("Chrome/159.0.0.0", 8)), true);
  assert.equal(isSmallMac(mac("Chrome/159.0.0.0", 16)), false);
  assert.equal(isSmallMac(mac("Chrome/200.0.0.0", 32)), false);
});

test("nothing is claimed when the browser can't tell", () => {
  // Older versions of Chrome say 8 for every larger computer too.
  assert.equal(isSmallMac(mac("Chrome/145.0.0.0", 8)), false);
  assert.equal(isSmallMac(mac("Version/27.2")), false);
  // Brave makes the number up.
  assert.equal(isSmallMac({ ...mac("Chrome/159.0.0.0", 4), brave: {} }), false);
  assert.equal(isSmallMac({ userAgent: "Mozilla/5.0 (X11; Linux x86_64) Chrome/159.0.0.0", deviceMemory: 8 }), false);
});
