// BIMS: copied into expo-location by scripts/patch-headless-tasks.js. Edit it there.
package expo.modules.location.services

import android.annotation.TargetApi
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.Color
import android.location.LocationManager
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import org.json.JSONObject
import java.io.File

/**
 * While a shift is recorded: notes Location and the internet going off and on,
 * and turns the recording notification into a warning while Location is off.
 *
 * It lives in the service because with Location off no positions arrive, so the
 * app's JavaScript is never woken to see it. Changes are appended to a file
 * that the app reads into its upload queue (src/tracking/events.ts).
 */
@TargetApi(26)
class BimsShiftWatch(
  private val service: Service,
  private val serviceId: Int,
  private val channelId: String
) {
  private val handler = Handler(Looper.getMainLooper())
  private val state = service.getSharedPreferences("bims_shift_watch", Context.MODE_PRIVATE)
  private val events = File(service.filesDir, "bims-shift-events.jsonl")
  private val notifications = service.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
  private val connectivity = service.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
  private var normal: Notification? = null
  private var watching = false
  /** When the network last changed; the event is stamped with this, not with the later check. */
  private var networkChangedAt = 0L

  private val receiver = object : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
      if (intent.action == Intent.ACTION_AIRPLANE_MODE_CHANGED) networkMayHaveChanged()
      else checkLocation()
    }
  }

  private val networkCallback = object : ConnectivityManager.NetworkCallback() {
    override fun onAvailable(network: Network) = networkMayHaveChanged()
    override fun onLost(network: Network) = networkMayHaveChanged()
  }

  /** Moving from Wi-Fi to mobile data loses one network just before the next: wait and look. */
  private val networkCheck = Runnable {
    val at = if (networkChangedAt > 0) networkChangedAt else System.currentTimeMillis()
    networkChangedAt = 0L
    note("net", offline(), at)
  }

  /** Called each time recording is (re)registered, with its usual notification. */
  fun start(usual: Notification) {
    normal = usual
    if (!watching) {
      watching = true
      val filter = IntentFilter().apply {
        addAction(LocationManager.PROVIDERS_CHANGED_ACTION)
        addAction(LocationManager.MODE_CHANGED_ACTION)
        addAction(Intent.ACTION_AIRPLANE_MODE_CHANGED)
      }
      if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
        service.registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED)
      } else {
        service.registerReceiver(receiver, filter)
      }
      runCatching { connectivity.registerDefaultNetworkCallback(networkCallback) }
    }
    checkLocation()
    // The usual notification has just replaced any warning.
    if (state.getBoolean("gps_off", false)) warn()
    handler.postDelayed(networkCheck, SETTLE_MS)
  }

  /** Recording has ended. */
  fun stop() {
    handler.removeCallbacks(networkCheck)
    if (watching) {
      watching = false
      runCatching { service.unregisterReceiver(receiver) }
      runCatching { connectivity.unregisterNetworkCallback(networkCallback) }
    }
    state.edit().clear().apply()
  }

  private fun checkLocation() {
    val manager = service.getSystemService(Context.LOCATION_SERVICE) as LocationManager
    val on = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) manager.isLocationEnabled
    else manager.isProviderEnabled(LocationManager.GPS_PROVIDER) ||
      manager.isProviderEnabled(LocationManager.NETWORK_PROVIDER)
    if (note("gps", !on, System.currentTimeMillis())) {
      if (on) normal?.let { notifications.notify(serviceId, it) } else warn()
    }
  }

  private fun networkMayHaveChanged() {
    if (networkChangedAt == 0L) networkChangedAt = System.currentTimeMillis()
    handler.removeCallbacks(networkCheck)
    handler.postDelayed(networkCheck, SETTLE_MS)
  }

  private fun offline(): Boolean {
    val network = connectivity.activeNetwork ?: return true
    val capabilities = connectivity.getNetworkCapabilities(network) ?: return true
    return !capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
  }

  /** Writes the change down. False when nothing has changed. */
  private fun note(channel: String, off: Boolean, at: Long): Boolean {
    val key = "${channel}_off"
    if (state.getBoolean(key, false) == off) return false
    state.edit().putBoolean(key, off).apply()
    val airplane = Settings.Global.getInt(service.contentResolver, Settings.Global.AIRPLANE_MODE_ON, 0) == 1
    val line = JSONObject()
      .put("event", "${channel}_${if (off) "off" else "on"}")
      .put("at", at)
      .put("airplane", airplane)
    runCatching { events.appendText(line.toString() + "\n") }
    return true
  }

  /** The recording notification becomes a warning that sounds and drops down. */
  private fun warn() {
    val id = "$channelId:location-off"
    if (notifications.getNotificationChannel(id) == null) {
      notifications.createNotificationChannel(
        NotificationChannel(id, "Location off during a shift", NotificationManager.IMPORTANCE_HIGH)
      )
    }
    val builder = Notification.Builder(service, id)
      .setContentTitle("Location is off")
      .setContentText("Turn Location on. Your shift is running and your route is not recorded.")
      .setStyle(Notification.BigTextStyle()
        .bigText("Turn Location on. Your shift is running and your route is not recorded."))
      .setSmallIcon(service.applicationInfo.icon)
      .setColor(Color.parseColor("#b91c1c"))
      .setColorized(true)
      .setOnlyAlertOnce(true)
      .setOngoing(true)
    service.packageManager.getLaunchIntentForPackage(service.packageName)?.let {
      it.flags = Intent.FLAG_ACTIVITY_SINGLE_TOP
      val flags = PendingIntent.FLAG_UPDATE_CURRENT or
        (if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) PendingIntent.FLAG_IMMUTABLE else 0)
      builder.setContentIntent(PendingIntent.getActivity(service, 1, it, flags))
    }
    // Updating the running service's own notification: startForeground may not be
    // called again from the background.
    notifications.notify(serviceId, builder.build())
  }

  private companion object {
    const val SETTLE_MS = 4000L
  }
}
