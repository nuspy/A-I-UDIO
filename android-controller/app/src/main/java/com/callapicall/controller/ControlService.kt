package com.callapicall.controller

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.IBinder
import android.util.Log
import fi.iki.elonen.NanoHTTPD

/**
 * Foreground Service che ospita il server HTTP di controllo.
 *
 * Lo stato delle chiamate e' gestito separatamente dal [CallRegistry], che
 * viene alimentato dall'InCallService di sistema; questo servizio si limita
 * a tenere vivo il server HTTP.
 */
class ControlService : Service() {

    private var server: HttpServer? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startForeground(NOTIF_ID, buildNotification())

        if (server == null) {
            val controller = CallController(this)
            val srv = HttpServer(PORT, AUTH_TOKEN, controller)
            try {
                srv.start(NanoHTTPD.SOCKET_READ_TIMEOUT, false)
                server = srv
                Log.i(TAG, "Server HTTP avviato sulla porta $PORT")
            } catch (e: Exception) {
                Log.e(TAG, "Avvio del server HTTP fallito", e)
                stopSelf()
            }
        }
        // START_STICKY: il sistema riavvia il servizio se viene terminato.
        return START_STICKY
    }

    override fun onDestroy() {
        server?.stop()
        server = null
        Log.i(TAG, "ControlService terminato")
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun buildNotification(): Notification {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val channel = NotificationChannel(
            CHANNEL_ID,
            "Call API Controller",
            NotificationManager.IMPORTANCE_LOW,
        )
        nm.createNotificationChannel(channel)

        return Notification.Builder(this, CHANNEL_ID)
            .setContentTitle("Call API Controller attivo")
            .setContentText("In ascolto sulla porta $PORT")
            .setSmallIcon(android.R.drawable.ic_menu_call)
            .setOngoing(true)
            .build()
    }

    companion object {
        private const val TAG = "ControlService"
        private const val CHANNEL_ID = "control_service"
        private const val NOTIF_ID = 1

        /** Porta del server HTTP di controllo. */
        const val PORT = 8080

        /**
         * Token condiviso col call-bridge. DA CAMBIARE prima dell'uso reale
         * (in futuro andra' spostato in una schermata di configurazione).
         */
        const val AUTH_TOKEN = "change-me-shared-token"
    }
}
