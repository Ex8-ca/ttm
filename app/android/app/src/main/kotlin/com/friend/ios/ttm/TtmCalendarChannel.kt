package com.friend.ios.ttm

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Handler
import android.os.Looper
import android.provider.CalendarContract
import androidx.core.content.ContextCompat
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.util.concurrent.Executors

/**
 * Reads the phone's own calendar (every account the phone already syncs) so the TTM app can tell YOUR server which
 * appointments exist. Read-only; the events go to the server the user configured and nowhere else.
 *
 * Channel "com.ttm/calendar":
 *   hasPermission()                      -> Boolean
 *   events(startMs: Long, endMs: Long)   -> List<Map> (one per event instance, recurring events expanded)
 */
object TtmCalendarChannel {
    private val worker = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    fun register(context: Context, engine: FlutterEngine) {
        MethodChannel(engine.dartExecutor.binaryMessenger, "com.ttm/calendar").setMethodCallHandler { call, result ->
            when (call.method) {
                "hasPermission" -> result.success(granted(context))
                "events" -> {
                    if (!granted(context)) {
                        result.error("permission", "Calendar permission not granted", null)
                        return@setMethodCallHandler
                    }
                    val start = (call.argument<Number>("startMs") ?: 0).toLong()
                    val end = (call.argument<Number>("endMs") ?: 0).toLong()
                    worker.execute {
                        try {
                            val events = read(context, start, end)
                            main.post { result.success(events) }
                        } catch (e: Exception) {
                            main.post { result.error("read_failed", e.message, null) }
                        }
                    }
                }
                else -> result.notImplemented()
            }
        }
    }

    private fun granted(context: Context) =
        ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CALENDAR) == PackageManager.PERMISSION_GRANTED

    private fun read(context: Context, startMs: Long, endMs: Long): List<Map<String, Any?>> {
        val out = ArrayList<Map<String, Any?>>()
        val projection = arrayOf(
            CalendarContract.Instances.EVENT_ID,        // 0
            CalendarContract.Instances.TITLE,           // 1
            CalendarContract.Instances.BEGIN,           // 2
            CalendarContract.Instances.END,             // 3
            CalendarContract.Instances.ALL_DAY,         // 4
            CalendarContract.Instances.EVENT_LOCATION,  // 5
            CalendarContract.Instances.STATUS,          // 6
            CalendarContract.Instances.SELF_ATTENDEE_STATUS, // 7
            CalendarContract.Instances.CALENDAR_DISPLAY_NAME, // 8
        )
        val cursor = CalendarContract.Instances.query(context.contentResolver, projection, startMs, endMs) ?: return out
        cursor.use { c ->
            while (c.moveToNext() && out.size < 2000) {
                val eventId = c.getLong(0)
                val begin = c.getLong(2)
                val status = when {
                    c.getInt(6) == CalendarContract.Events.STATUS_CANCELED -> "canceled"
                    c.getInt(7) == CalendarContract.Attendees.ATTENDEE_STATUS_DECLINED -> "declined"
                    else -> ""
                }
                out.add(mapOf(
                    "event_id" to "$eventId:$begin",   // a recurring event has one id; each occurrence needs its own
                    "title" to (c.getString(1) ?: ""),
                    "start_ms" to begin,
                    "end_ms" to c.getLong(3),
                    "all_day" to (c.getInt(4) == 1),
                    "location" to (c.getString(5) ?: ""),
                    "status" to status,
                    "calendar" to (c.getString(8) ?: ""),
                    "attendees" to attendees(context, eventId),
                ))
            }
        }
        return out
    }

    private fun attendees(context: Context, eventId: Long): List<Map<String, String>> {
        val res = ArrayList<Map<String, String>>()
        val c = context.contentResolver.query(
            CalendarContract.Attendees.CONTENT_URI,
            arrayOf(CalendarContract.Attendees.ATTENDEE_NAME, CalendarContract.Attendees.ATTENDEE_EMAIL),
            "${CalendarContract.Attendees.EVENT_ID} = ?", arrayOf(eventId.toString()), null,
        ) ?: return res
        c.use {
            while (it.moveToNext() && res.size < 20) {
                res.add(mapOf("name" to (it.getString(0) ?: ""), "email" to (it.getString(1) ?: "")))
            }
        }
        return res
    }
}
