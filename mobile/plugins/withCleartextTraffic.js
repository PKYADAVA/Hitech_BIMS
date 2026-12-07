const { withAndroidManifest } = require('@expo/config-plugins');

/**
 * Lets the app talk plain http:// (a local dev server has no certificate).
 *
 * Android 9+ blocks that by default. This is applied ONLY to the local test
 * variant (see app.config.js); a production build must never include it.
 */
module.exports = function withCleartextTraffic(config) {
  return withAndroidManifest(config, (cfg) => {
    const app = cfg.modResults.manifest.application[0];
    app.$['android:usesCleartextTraffic'] = 'true';
    return cfg;
  });
};
