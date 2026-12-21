/**
 * Fixes two faults in Expo's background tasks that stop route recording.
 * Runs after every npm install.
 *
 * 1. If a location update arrives while the app is still starting, Expo counts
 *    the app as started in the background. Two seconds after that update is
 *    handled it "closes" the background app. When the screen is open nothing is
 *    really closed, but Expo still forgets the only link to the JavaScript side,
 *    so no later update arrives until the app is killed.
 *    Fix: only report the app as closed when it really is being closed.
 *
 * 2. The task service keeps only a weak hold on whatever Android object it was
 *    first built with. Once Android clears that object away, recording cannot be
 *    started or restarted ("SharedPreferences.getAll() on a null object").
 *    Fix: hold the application's own object, which lasts as long as the app.
 *    package.json builds expo-task-manager from source so that this is used.
 *
 * And it gives route recording three settings Expo does not offer. They apply
 * only to a task given deferredUpdatesTimeout (an iOS option Android ignores),
 * which BIMS sends as the Unix second its 16-hour shift limit ends:
 *
 * 3. At most one point every 20 s, and Android may hold points for 90 s and
 *    hand them over together.
 *
 * 4. The request ends by itself at the limit, and the service and its
 *    notification are stopped. A phone that is not moving is sent no points, so
 *    the JavaScript check alone would never run.
 *    package.json builds expo-location from source so that 3 and 4 are used.
 *
 * 5. A saved task is read back with its interval missing: storage returns a
 *    whole number of another type, so the cast fails and the default for the
 *    accuracy is used, every 2 seconds for High. It stays so until the app is
 *    opened, with the location icon on all the time.
 *    Fix: accept any number.
 *
 * 6. BimsShiftWatch.kt (beside this script) is added to expo-location, and the
 *    service of the route task runs it: Location and internet going off and on
 *    are noted, and the notification warns while Location is off.
 *
 * 7. BimsMotion.kt is added too: while the phone is still the route request
 *    drops to battery-saving location, and it returns to GPS when it moves.
 *
 * 8. BimsFlush.kt is added too: while a shift is recorded, the network becoming
 *    available and an idle-safe alarm about every five minutes wake the route
 *    task with an empty batch, so points waiting on the phone are sent even if
 *    the phone is still and no new position comes. It stops with recording.
 *
 * 9. The shift notification is marked ongoing. Android 13 and later let the user swipe
 *    away the notification of a foreground service unless it is ongoing, and the
 *    shift notice must stay while the shift runs. Only its flag changes; wording,
 *    number and channel are untouched.
 */
const fs = require("fs");
const path = require("path");

const CONSUMER = "expo-location/android/src/main/java/expo/modules/location/taskConsumers/LocationTaskConsumer.kt";

const SERVICES = "expo-location/android/src/main/java/expo/modules/location/services/";
const SERVICE = SERVICES + "LocationTaskService.kt";

const PATCHES = [
  {
    file: SERVICE,
    mark: "// BIMS: shift watch field",
    before: "  private val mServiceId = sServiceId++\n",
    after: "  private val mServiceId = sServiceId++\n"
      + "  // BIMS: shift watch field, see scripts/BimsShiftWatch.kt.\n"
      + "  private var mBimsWatch: BimsShiftWatch? = null\n",
  },
  {
    file: SERVICE,
    mark: "// BIMS: watch this shift",
    before: "    val notification = buildServiceNotification(serviceOptions)\n"
      + "    startForeground(mServiceId, notification)\n",
    after: "    val notification = buildServiceNotification(serviceOptions)\n"
      + "    startForeground(mServiceId, notification)\n"
      + "    // BIMS: watch this shift. Only the route task's service does.\n"
      + "    val channel = mChannelId\n"
      + "    if (channel != null && channel.endsWith(\":bims-route-recording\")) {\n"
      + "      (mBimsWatch ?: BimsShiftWatch(this, mServiceId, channel).also { mBimsWatch = it })\n"
      + "        .start(notification)\n"
      + "    }\n",
  },
  {
    file: SERVICE,
    mark: "// BIMS: recording has ended",
    before: "  fun stop() {\n",
    after: "  fun stop() {\n"
      + "    // BIMS: recording has ended.\n"
      + "    mBimsWatch?.stop()\n"
      + "    mBimsWatch = null\n",
  },
  {
    file: "expo-location/android/src/main/java/expo/modules/location/records/LocationArguments.kt",
    mark: "// BIMS: a saved task",
    before: "    distanceInterval = map[\"distanceInterval\"] as? Int?,\n"
      + "    mayShowUserSettingsDialog = map[\"mayShowUserSettingsDialog\"] as? Boolean? ?: true,\n"
      + "    timeInterval = map[\"timeInterval\"] as? Long\n",
    after: "    // BIMS: a saved task gives these back as other number types.\n"
      + "    distanceInterval = (map[\"distanceInterval\"] as? Number)?.toInt(),\n"
      + "    mayShowUserSettingsDialog = map[\"mayShowUserSettingsDialog\"] as? Boolean? ?: true,\n"
      + "    timeInterval = (map[\"timeInterval\"] as? Number)?.toLong()\n",
  },
  {
    file: "expo-modules-core/android/src/main/java/expo/modules/adapters/react/apploader/RNHeadlessAppLoader.kt",
    mark: "// BIMS: an open screen owns this instance",
    before: "throw IllegalStateException(\"Your application does not have a valid reactHost\")\n"
      + "        android.os.Handler(reactContext.mainLooper).post {\n",
    after: "throw IllegalStateException(\"Your application does not have a valid reactHost\")\n"
      + "        // BIMS: an open screen owns this instance, so it is not closing.\n"
      + "        if (reactHost.lifecycleState != LifecycleState.BEFORE_CREATE) {\n"
      + "          appRecords.remove(appScopeKey)\n"
      + "          return false\n"
      + "        }\n"
      + "        android.os.Handler(reactContext.mainLooper).post {\n",
  },
  {
    file: "expo-task-manager/android/src/main/java/expo/modules/taskManager/TaskService.java",
    mark: "// BIMS: hold the application context",
    before: "    mContextRef = new WeakReference<>(context);\n",
    after: "    // BIMS: hold the application context, which lives as long as the app does.\n"
      + "    mContextRef = new WeakReference<>(context.getApplicationContext());\n",
  },
  {
    file: CONSUMER,
    mark: "// BIMS: route request settings",
    before: "    mLocationRequest = LocationHelpers.prepareLocationRequest(LocationOptions(task.options))\n",
    after: "    // BIMS: route request settings, see scripts/patch-headless-tasks.js.\n"
      + "    mBimsShiftEnd = (task.options[\"deferredUpdatesTimeout\"] as? Number)?.toLong()?.times(1000)\n"
      + "    mLocationRequest = LocationHelpers.prepareLocationRequest(LocationOptions(task.options)).let { asked ->\n"
      + "      val end = mBimsShiftEnd\n"
      + "      if (end == null) asked else LocationRequest.Builder(asked)\n"
      + "        .setMinUpdateIntervalMillis(20_000L)\n"
      + "        .setMaxUpdateDelayMillis(90_000L)\n"
      + "        .setDurationMillis(maxOf(1_000L, end - System.currentTimeMillis()))\n"
      + "        .build()\n"
      + "    }\n",
  },
  {
    file: CONSUMER,
    mark: "// BIMS: start watching for the shift limit",
    before: "      mLocationClient.requestLocationUpdates(locationRequest, intent)\n",
    after: "      mLocationClient.requestLocationUpdates(locationRequest, intent)\n"
      + "      // BIMS: start watching for the shift limit.\n"
      + "      mBimsHandler.postDelayed(mBimsWatch, 5_000L)\n",
  },
  {
    file: CONSUMER,
    mark: "// BIMS: takes the notification down",
    before: "  private fun stopLocationUpdates() {\n",
    after: "  // BIMS: takes the notification down at the shift limit, moving or not.\n"
      + "  private var mBimsShiftEnd: Long? = null\n"
      + "  private val mBimsHandler = android.os.Handler(android.os.Looper.getMainLooper())\n"
      + "  private val mBimsWatch: Runnable = object : Runnable {\n"
      + "    override fun run() {\n"
      + "      val end = mBimsShiftEnd ?: return\n"
      + "      if (System.currentTimeMillis() < end) {\n"
      + "        mBimsHandler.postDelayed(this, 60_000L)\n"
      + "      } else {\n"
      + "        stopLocationUpdates()\n"
      + "        stopForegroundService()\n"
      + "      }\n"
      + "    }\n"
      + "  }\n"
      + "\n"
      + "  private fun stopLocationUpdates() {\n"
      + "    mBimsHandler.removeCallbacks(mBimsWatch)\n",
  },
];

// These come after the patches above, and build on what they put in.
PATCHES.push(
  {
    file: CONSUMER,
    mark: "// BIMS: GPS only while moving",
    before: "      mLocationClient.requestLocationUpdates(locationRequest, intent)\n"
      + "      // BIMS: start watching for the shift limit.\n",
    after: "      // BIMS: GPS only while moving, see scripts/BimsMotion.kt.\n"
      + "      mLocationClient.requestLocationUpdates(bimsRequest(locationRequest), intent)\n"
      + "      if (mBimsShiftEnd != null) {\n"
      + "        (mBimsMotion ?: BimsMotion(context.applicationContext) { bimsApply() }\n"
      + "          .also { mBimsMotion = it }).start()\n"
      + "      }\n"
      + "      // BIMS: start watching for the shift limit.\n",
  },
  {
    file: CONSUMER,
    mark: "// BIMS: the request for how the phone is",
    before: "  private fun stopLocationUpdates() {\n",
    after: "  // BIMS: the request for how the phone is now.\n"
      + "  private var mBimsMotion: BimsMotion? = null\n"
      + "\n"
      + "  private fun bimsRequest(asked: LocationRequest): LocationRequest {\n"
      + "    val end = mBimsShiftEnd ?: return asked\n"
      + "    val builder = LocationRequest.Builder(asked)\n"
      + "      .setDurationMillis(maxOf(1_000L, end - System.currentTimeMillis()))\n"
      + "    if (mBimsMotion?.still == true) {\n"
      + "      builder.setPriority(com.google.android.gms.location.Priority.PRIORITY_BALANCED_POWER_ACCURACY)\n"
      + "    }\n"
      + "    return builder.build()\n"
      + "  }\n"
      + "\n"
      + "  private fun bimsApply() {\n"
      + "    val asked = mLocationRequest ?: return\n"
      + "    val intent = mPendingIntent ?: return\n"
      + "    try {\n"
      + "      mLocationClient.requestLocationUpdates(bimsRequest(asked), intent)\n"
      + "    } catch (e: SecurityException) {\n"
      + "      Log.w(TAG, \"Location request has been rejected.\", e)\n"
      + "    }\n"
      + "  }\n"
      + "\n"
      + "  private fun stopLocationUpdates() {\n",
  },
  {
    file: CONSUMER,
    mark: "// BIMS: movement backstop",
    before: "      val locations = result.locations\n",
    after: "      val locations = result.locations\n"
      + "      // BIMS: movement backstop.\n"
      + "      mBimsMotion?.seen(locations)\n",
  },
  {
    file: CONSUMER,
    mark: "// BIMS: stop watching movement",
    before: "  override fun didUnregister() {\n",
    after: "  override fun didUnregister() {\n"
      + "    // BIMS: stop watching movement.\n"
      + "    mBimsMotion?.stop()\n"
      + "    mBimsMotion = null\n",
  },
  {
    file: CONSUMER,
    mark: "// BIMS: and at the shift limit",
    before: "        stopLocationUpdates()\n"
      + "        stopForegroundService()\n",
    after: "        // BIMS: and at the shift limit.\n"
      + "        mBimsMotion?.stop()\n"
      + "        stopLocationUpdates()\n"
      + "        stopForegroundService()\n",
  },
  {
    file: "expo-location/android/src/main/AndroidManifest.xml",
    mark: "BIMS: movement",
    before: "  <uses-permission android:name=\"android.permission.ACCESS_FINE_LOCATION\" />\n",
    after: "  <uses-permission android:name=\"android.permission.ACCESS_FINE_LOCATION\" />\n"
      + "  <!-- BIMS: movement, see scripts/BimsMotion.kt. -->\n"
      + "  <uses-permission android:name=\"android.permission.ACTIVITY_RECOGNITION\" />\n"
      + "  <uses-permission android:name=\"com.google.android.gms.permission.ACTIVITY_RECOGNITION\" />\n",
  },
);

// Sending what is waiting. They build on the patches above.
PATCHES.push(
  {
    file: CONSUMER,
    mark: "// BIMS: a nudge that sends what is waiting",
    before: "  // BIMS: the request for how the phone is now.\n"
      + "  private var mBimsMotion: BimsMotion? = null\n",
    after: "  // BIMS: a nudge that sends what is waiting, see scripts/BimsFlush.kt.\n"
      + "  private var mBimsFlush: BimsFlush? = null\n"
      + "\n"
      + "  /** The route task, run with a batch that has no positions in it. */\n"
      + "  private fun bimsFlush(done: () -> Unit) {\n"
      + "    val task = mTask ?: run { done(); return }\n"
      + "    val data = Bundle()\n"
      + "    data.putParcelableArrayList(\"locations\", ArrayList<Bundle>())\n"
      + "    task.execute(data, null, TaskExecutionCallback { done() })\n"
      + "  }\n"
      + "\n"
      + "  // BIMS: the request for how the phone is now.\n"
      + "  private var mBimsMotion: BimsMotion? = null\n",
  },
  {
    file: CONSUMER,
    mark: "// BIMS: send what is waiting",
    before: "          .also { mBimsMotion = it }).start()\n"
      + "      }\n",
    after: "          .also { mBimsMotion = it }).start()\n"
      + "        // BIMS: send what is waiting, even if the phone stays still.\n"
      + "        (mBimsFlush ?: BimsFlush(context.applicationContext) { done -> bimsFlush(done) }\n"
      + "          .also { mBimsFlush = it }).start()\n"
      + "      }\n",
  },
  {
    file: CONSUMER,
    mark: "// BIMS: stop nudging",
    before: "    mBimsMotion?.stop()\n"
      + "    mBimsMotion = null\n",
    after: "    mBimsMotion?.stop()\n"
      + "    mBimsMotion = null\n"
      + "    // BIMS: stop nudging.\n"
      + "    mBimsFlush?.stop()\n"
      + "    mBimsFlush = null\n",
  },
  {
    file: CONSUMER,
    mark: "// BIMS: and nudging at the shift limit",
    before: "        // BIMS: and at the shift limit.\n"
      + "        mBimsMotion?.stop()\n",
    after: "        // BIMS: and at the shift limit.\n"
      + "        mBimsMotion?.stop()\n"
      + "        // BIMS: and nudging at the shift limit.\n"
      + "        mBimsFlush?.stop()\n",
  },
);

// The shift notification cannot be swiped away while the shift runs.
PATCHES.push(
  {
    file: SERVICE,
    mark: "// BIMS: an ongoing shift notice",
    before: "    return builder.setCategory(Notification.CATEGORY_SERVICE)\n",
    after: "    // BIMS: an ongoing shift notice. Android 13 and later let the user swipe a\n"
      + "    // foreground service notification away unless it is ongoing.\n"
      + "    return builder.setOngoing(true).setCategory(Notification.CATEGORY_SERVICE)\n",
  },
);

// Rewritten every time, so an edit here reaches the next build.
fs.copyFileSync(path.join(__dirname, "BimsShiftWatch.kt"),
  path.join(__dirname, "..", "node_modules", SERVICES, "BimsShiftWatch.kt"));
fs.copyFileSync(path.join(__dirname, "BimsMotion.kt"),
  path.join(__dirname, "..", "node_modules", path.dirname(CONSUMER), "BimsMotion.kt"));
fs.copyFileSync(path.join(__dirname, "BimsFlush.kt"),
  path.join(__dirname, "..", "node_modules", path.dirname(CONSUMER), "BimsFlush.kt"));

for (const { file, mark, before, after } of PATCHES) {
  const target = path.join(__dirname, "..", "node_modules", file);
  const text = fs.readFileSync(target, "utf8").replace(/\r\n/g, "\n");
  if (text.includes(mark)) continue;
  if (text.split(before).length !== 2) {
    console.error(`patch-headless-tasks: ${path.basename(file)} has changed. Check whether it still `
      + "needs this fix before building, or route recording may stop.");
    process.exit(1);
  }
  fs.writeFileSync(target, text.replace(before, after));
  console.log(`patch-headless-tasks: patched ${path.basename(file)}`);
}
