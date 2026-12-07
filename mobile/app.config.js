/**
 * Dynamic wrapper around app.json.
 *
 * Without APP_VARIANT this returns app.json untouched, so every production
 * build, OTA update and `expo start` behaves exactly as before.
 *
 * APP_VARIANT=local produces a SEPARATE app for testing against a local
 * server, designed to be installed beside the production app, never over it:
 *
 *  - its own application id (com.hitechfarms.bims.local) and name, so Android
 *    keeps it, and its data, apart from the production app;
 *  - over-the-air updates switched off, so it can never pull a production
 *    JavaScript bundle;
 *  - no Firebase file (the production google-services.json is registered to
 *    the production id only), so push notifications are off;
 *  - plain-http traffic allowed, because the local server has no certificate.
 *    This lives ONLY in this variant, never in the production config;
 *  - ARM64 only and no code shrinking, which makes the build quicker. Use it
 *    on a 64-bit phone.
 *
 * The server address comes from the EXPO_PUBLIC_API_BASE_URL environment
 * variable at build time (see mobile/LOCAL_TEST_APP.md).
 */
const LOCAL_ID = "com.hitechfarms.bims.local";

function localVariant(config) {
  const android = { ...config.android, package: LOCAL_ID };
  delete android.googleServicesFile;

  const plugins = (config.plugins || [])
    .filter((p) => (Array.isArray(p) ? p[0] : p) !== "./plugins/withSizeOptimisation")
    .concat([
      // Shrinking is off for speed. APP_MINIFY=1 turns it on, to test the R8 build
      // (the same shrinker the release build would use) without touching production.
      ["./plugins/withSizeOptimisation", {
        minify: process.env.APP_MINIFY === "1",
        architectures: "arm64-v8a",
      }],
      "./plugins/withCleartextTraffic",
    ]);

  return {
    ...config,
    name: "BIMS Local",
    scheme: "hitechbimslocal",
    android,
    ios: { ...config.ios, bundleIdentifier: LOCAL_ID },
    updates: { enabled: false },
    plugins,
  };
}

module.exports = ({ config }) =>
  process.env.APP_VARIANT === "local" ? localVariant(config) : config;
module.exports.localVariant = localVariant;
