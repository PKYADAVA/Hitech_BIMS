/**
 * The local test app must never be able to replace, update or leak into the
 * production app. These tests pin the promises app.config.js makes.
 */
// eslint-disable-next-line @typescript-eslint/no-var-requires
const appConfig = require("../../app.config.js");
// eslint-disable-next-line @typescript-eslint/no-var-requires
const base = require("../../app.json").expo;

const build = (variant?: string) => {
  const prev = process.env.APP_VARIANT;
  if (variant === undefined) delete process.env.APP_VARIANT;
  else process.env.APP_VARIANT = variant;
  try {
    return appConfig({ config: base });
  } finally {
    if (prev === undefined) delete process.env.APP_VARIANT;
    else process.env.APP_VARIANT = prev;
  }
};

describe("app.config.js", () => {
  it("returns app.json untouched when no variant is asked for", () => {
    expect(build()).toBe(base);
  });

  it("returns app.json untouched for an unknown variant", () => {
    expect(build("anything-else")).toBe(base);
  });

  describe("local variant", () => {
    const local = build("local");

    it("has its own application id, different from production", () => {
      expect(local.android.package).toBe("com.hitechfarms.bims.local");
      expect(local.android.package).not.toBe(base.android.package);
    });

    it("has a different name, so the two icons can be told apart", () => {
      expect(local.name).not.toBe(base.name);
    });

    it("never takes over-the-air updates", () => {
      expect(local.updates).toEqual({ enabled: false });
    });

    it("drops the Firebase file registered to the production id", () => {
      expect(local.android.googleServicesFile).toBeUndefined();
    });

    it("adds the plain-http plugin, which production must never have", () => {
      const names = local.plugins.map((p: unknown) => (Array.isArray(p) ? p[0] : p));
      expect(names).toContain("./plugins/withCleartextTraffic");
      const prodNames = base.plugins.map((p: unknown) => (Array.isArray(p) ? p[0] : p));
      expect(prodNames).not.toContain("./plugins/withCleartextTraffic");
    });

    it("keeps the shrinker off unless APP_MINIFY=1 asks for it", () => {
      const sizeOptions = (cfg: { plugins: unknown[] }) =>
        (cfg.plugins.find(
          (p) => Array.isArray(p) && p[0] === "./plugins/withSizeOptimisation"
        ) as [string, { minify: boolean }])[1];

      expect(sizeOptions(local).minify).toBe(false);

      const prev = process.env.APP_MINIFY;
      process.env.APP_MINIFY = "1";
      try {
        expect(sizeOptions(build("local")).minify).toBe(true);
      } finally {
        if (prev === undefined) delete process.env.APP_MINIFY;
        else process.env.APP_MINIFY = prev;
      }
    });

    it("does not change the production config object", () => {
      expect(base.android.package).toBe("com.hitechfarms.bims");
      expect(base.updates.enabled).toBe(true);
    });
  });
});
