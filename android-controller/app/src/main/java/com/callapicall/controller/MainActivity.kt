package com.callapicall.controller

import android.Manifest
import android.app.role.RoleManager
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import java.net.Inet4Address
import java.net.NetworkInterface

/**
 * UI minima: concede i permessi, imposta l'app come telefono predefinito,
 * avvia/ferma il [ControlService] e mostra l'indirizzo per il call-bridge.
 *
 * Gli intent-filter DIAL nel manifest rendono questa Activity la "dialer UI"
 * minima richiesta per essere eleggibili come app telefono predefinita.
 */
class MainActivity : AppCompatActivity() {

    private lateinit var statusView: TextView

    private val permissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions(),
    ) { updateStatus() }

    private val roleLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) { updateStatus() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        statusView = TextView(this)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 48, 48, 48)
            addView(statusView)
            addView(button("Concedi permessi") { requestPermissions() })
            addView(button("Imposta come telefono predefinito") { requestDialerRole() })
            addView(button("Avvia servizio") { startControlService(); updateStatus() })
            addView(button("Ferma servizio") {
                stopService(Intent(this@MainActivity, ControlService::class.java))
                updateStatus()
            })
        }
        setContentView(root)

        requestPermissions()
    }

    override fun onResume() {
        super.onResume()
        updateStatus()
    }

    private fun button(label: String, onClick: () -> Unit): Button =
        Button(this).apply {
            text = label
            setOnClickListener { onClick() }
        }

    private fun requestPermissions() {
        val perms = mutableListOf(
            Manifest.permission.CALL_PHONE,
            Manifest.permission.READ_PHONE_STATE,
        )
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            perms.add(Manifest.permission.POST_NOTIFICATIONS)
        }
        permissionLauncher.launch(perms.toTypedArray())
    }

    /** Chiede di diventare l'app telefono predefinita (ruolo DIALER). */
    private fun requestDialerRole() {
        val roleManager = getSystemService(RoleManager::class.java) ?: return
        if (!roleManager.isRoleAvailable(RoleManager.ROLE_DIALER)) return
        if (roleManager.isRoleHeld(RoleManager.ROLE_DIALER)) return
        roleLauncher.launch(roleManager.createRequestRoleIntent(RoleManager.ROLE_DIALER))
    }

    private fun isDefaultDialer(): Boolean {
        val roleManager = getSystemService(RoleManager::class.java) ?: return false
        return roleManager.isRoleHeld(RoleManager.ROLE_DIALER)
    }

    private fun startControlService() {
        startForegroundService(Intent(this, ControlService::class.java))
    }

    private fun updateStatus() {
        val ip = localIpAddress()
        val dialer = if (isDefaultDialer()) "SI" else "NO — premi il pulsante sopra"
        statusView.text = buildString {
            appendLine("Telefono predefinito: $dialer")
            appendLine()
            appendLine("Indirizzo per il call-bridge sul PC:")
            appendLine("  http://$ip:${ControlService.PORT}")
            appendLine()
            appendLine("Endpoint:")
            appendLine("  GET  /health")
            appendLine("  GET  /status")
            appendLine("  POST /call    {\"number\":\"+39...\"}")
            appendLine("  POST /answer")
            appendLine("  POST /hangup")
            appendLine()
            appendLine("Auth: header  Authorization: Bearer <token>")
        }
    }

    /** Primo indirizzo IPv4 non-loopback (tipicamente quello Wi-Fi). */
    private fun localIpAddress(): String {
        try {
            for (intf in NetworkInterface.getNetworkInterfaces()) {
                for (addr in intf.inetAddresses) {
                    if (!addr.isLoopbackAddress && addr is Inet4Address) {
                        return addr.hostAddress ?: continue
                    }
                }
            }
        } catch (_: Exception) {
            // ignorato: sotto si ritorna un placeholder
        }
        return "<ip-del-telefono>"
    }
}
