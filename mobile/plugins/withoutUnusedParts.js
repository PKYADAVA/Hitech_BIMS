const { withAppBuildGradle } = require('@expo/config-plugins');

/**
 * Leaves out of the APK what the app never runs. See mobile/APK_SIZE.md.
 *
 * - The barcode reader that comes with expo-camera (about 9 MB). The camera is
 *   used for the selfie only, and expo-camera checks for the reader before
 *   using it. A screen that scans codes would need this line removed.
 * - BouncyCastle's post-quantum signature tables (about 1 MB).
 */
const MARK = '// withoutUnusedParts';
const BLOCK = `
${MARK}
configurations.all { exclude group: "com.google.mlkit", module: "barcode-scanning" }
android.packagingOptions.resources.excludes.add("org/bouncycastle/pqc/**")
`;

module.exports = function withoutUnusedParts(config) {
  return withAppBuildGradle(config, (cfg) => {
    if (!cfg.modResults.contents.includes(MARK)) cfg.modResults.contents += BLOCK;
    return cfg;
  });
};
module.exports.BLOCK = BLOCK;
