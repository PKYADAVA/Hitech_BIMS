// BIMS: copied into expo-location by scripts/patch-headless-tasks.js. Edit it there.
package expo.modules.location.taskConsumers

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.ConnectivityManager
import android.net.Network
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.util.Log

/**
 * While a shift is recorded: wakes the app's route task with an empty batch, so
 * that points waiting on the phone are sent without waiting for a new position.
 *
 * A phone that stays put is sent almost no positions, and nothing else runs
 * once the screen is gone, so a queue built up without signal could wait for
 * hours. Two nudges, both only while this is started (a shift is being recorded):
 *   - the network becoming available, a few seconds after (so it can settle);
 *   - an idle-safe alarm about every five minutes.
 * The task itself does nothing when there is nothing waiting (see
 * src/tracking/routeRecording.ts), so a nudge costs no request on an empty queue.
 * One nudge at a time, and at most one in half a minute.
 */
class BimsFlush(private val context: Context, private val wake: (done: () -> Unit) -> Unit) {
  private val handler = Handler(Looper.getMainLooper())
  private val alarms = context.getSystemService(Context.ALARM_SERVICE) as AlarmManager
  private val connectivity = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
  private val power = context.getSystemService(Context.POWER_SERVICE) as PowerManager
  private val action = context.packageName + ".BIMS_FLUSH"
  private var watching = false
  /** A nudge is out and has not finished: no second one meanwhile. */
  private var running = false
  private var lastRun = 0L
  private var hold: PowerManager.WakeLock? = null

  private val beat by lazy {
    PendingIntent.getBroadcast(context, 2, Intent(action).setPackage(context.packageName),
      PendingIntent.FLAG_UPDATE_CURRENT or
        (if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) PendingIntent.FLAG_IMMUTABLE else 0))
  }

  private val receiver = object : BroadcastReceiver() {
    override fun onReceive(from: Context, intent: Intent) {
      if (!watching) return
      arm() // the next one first, so that a failure below never ends the beat
      run("heartbeat")
    }
  }

  private val network = object : ConnectivityManager.NetworkCallback() {
    override fun onAvailable(network: Network) {
      // Several networks can come and go at once: one look, a little later.
      handler.removeCallbacks(afterNetwork)
      handler.postDelayed(afterNetwork, SETTLE_MS)
    }
  }

  private val afterNetwork = Runnable { run("network") }

  /** Safe to call each time recording is registered. */
  fun start() {
    if (watching) return
    watching = true
    val filter = IntentFilter(action)
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
      context.registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED)
    } else {
      context.registerReceiver(receiver, filter)
    }
    runCatching { connectivity.registerDefaultNetworkCallback(network) }
    arm()
  }

  /** Recording has ended: no alarm, no callback, nothing left running. */
  fun stop() {
    if (!watching) return
    watching = false
    alarms.cancel(beat)
    handler.removeCallbacksAndMessages(null)
    runCatching { connectivity.unregisterNetworkCallback(network) }
    runCatching { context.unregisterReceiver(receiver) }
    finish()
  }

  private fun arm() {
    // Inexact, so it needs no permission; a deeply sleeping phone may be later.
    alarms.setAndAllowWhileIdle(
      AlarmManager.ELAPSED_REALTIME_WAKEUP, SystemClock.elapsedRealtime() + EVERY_MS, beat)
  }

  private fun run(why: String) {
    if (!watching || running) return
    val now = SystemClock.elapsedRealtime()
    if (lastRun != 0L && now - lastRun < MIN_GAP_MS) return
    lastRun = now
    running = true
    // The phone may go back to sleep while the request is out.
    hold = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "bims:flush").apply {
      setReferenceCounted(false)
      acquire(LIMIT_MS)
    }
    handler.postDelayed(giveUp, LIMIT_MS)
    Log.i(TAG, "Sending what is waiting: $why")
    try {
      wake { handler.post { finish() } }
    } catch (e: Exception) {
      Log.w(TAG, "Could not wake the route task: " + e.message)
      finish()
    }
  }

  private val giveUp = Runnable { finish() }

  private fun finish() {
    handler.removeCallbacks(giveUp)
    running = false
    hold?.let { if (it.isHeld) it.release() }
    hold = null
  }

  private companion object {
    const val TAG = "BimsFlush"
    const val EVERY_MS = 5 * 60_000L
    const val SETTLE_MS = 3_000L
    const val MIN_GAP_MS = 30_000L
    const val LIMIT_MS = 2 * 60_000L
  }
}
