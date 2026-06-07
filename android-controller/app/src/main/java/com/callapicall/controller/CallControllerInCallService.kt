package com.callapicall.controller

import android.telecom.Call
import android.telecom.InCallService
import android.util.Log

/**
 * InCallService: il sistema vi associa le chiamate quando l'app e' il dialer
 * predefinito. Inoltra le chiamate al [CallRegistry] e non mostra alcuna UI
 * (il telefono e' un gateway headless: l'audio va in Bluetooth al PC, il
 * controllo arriva via HTTP).
 */
class CallControllerInCallService : InCallService() {

    override fun onCallAdded(call: Call) {
        super.onCallAdded(call)
        Log.i(TAG, "onCallAdded")
        CallRegistry.onCallAdded(call)
    }

    override fun onCallRemoved(call: Call) {
        super.onCallRemoved(call)
        Log.i(TAG, "onCallRemoved")
        CallRegistry.onCallRemoved(call)
    }

    companion object {
        private const val TAG = "InCallService"
    }
}
