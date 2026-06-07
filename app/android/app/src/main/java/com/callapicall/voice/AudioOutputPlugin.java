package com.callapicall.voice;

import android.content.Context;
import android.media.AudioDeviceInfo;
import android.media.AudioManager;
import android.os.Build;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * Routing dell'uscita audio: auricolare (earpiece), altoparlante (viva voce),
 * o Bluetooth. Su Android 12+ usa setCommunicationDevice; sotto, le API legacy.
 *
 * - speaker   -> MODE_NORMAL, altoparlante (riproduzione media)
 * - earpiece  -> MODE_IN_COMMUNICATION, capsula auricolare (full-duplex + AEC)
 * - bluetooth -> MODE_IN_COMMUNICATION, cuffia/auto Bluetooth (SCO)
 */
@CapacitorPlugin(name = "AudioOutput")
public class AudioOutputPlugin extends Plugin {

    @PluginMethod
    public void setOutput(PluginCall call) {
        String mode = call.getString("mode", "speaker");
        AudioManager am = (AudioManager) getContext().getSystemService(Context.AUDIO_SERVICE);
        if (am == null) { call.reject("AudioManager non disponibile"); return; }
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                setOutputModern(am, mode);
            } else {
                setOutputLegacy(am, mode);
            }
            JSObject ret = new JSObject();
            ret.put("ok", true);
            ret.put("mode", mode);
            call.resolve(ret);
        } catch (Exception e) {
            call.reject("setOutput fallito: " + e.getMessage());
        }
    }

    /** Ripristina la modalita' audio normale (a fine sessione). */
    @PluginMethod
    public void clear(PluginCall call) {
        AudioManager am = (AudioManager) getContext().getSystemService(Context.AUDIO_SERVICE);
        if (am != null) {
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    am.clearCommunicationDevice();
                } else {
                    am.stopBluetoothSco();
                    am.setBluetoothScoOn(false);
                    am.setSpeakerphoneOn(false);
                }
                am.setMode(AudioManager.MODE_NORMAL);
            } catch (Exception ignored) {}
        }
        call.resolve();
    }

    private void setOutputModern(AudioManager am, String mode) {
        int type;
        switch (mode) {
            case "earpiece":  type = AudioDeviceInfo.TYPE_BUILTIN_EARPIECE; break;
            case "bluetooth": type = AudioDeviceInfo.TYPE_BLUETOOTH_SCO;    break;
            default:          type = AudioDeviceInfo.TYPE_BUILTIN_SPEAKER;  break;
        }
        am.setMode("speaker".equals(mode) ? AudioManager.MODE_NORMAL
                                          : AudioManager.MODE_IN_COMMUNICATION);
        AudioDeviceInfo target = null;
        for (AudioDeviceInfo d : am.getAvailableCommunicationDevices()) {
            if (d.getType() == type) { target = d; break; }
        }
        if (target != null) {
            am.setCommunicationDevice(target);
        } else {
            am.clearCommunicationDevice();
        }
    }

    @SuppressWarnings("deprecation")
    private void setOutputLegacy(AudioManager am, String mode) {
        if ("speaker".equals(mode)) {
            am.setMode(AudioManager.MODE_NORMAL);
            am.stopBluetoothSco();
            am.setBluetoothScoOn(false);
            am.setSpeakerphoneOn(true);
        } else if ("bluetooth".equals(mode)) {
            am.setMode(AudioManager.MODE_IN_COMMUNICATION);
            am.setSpeakerphoneOn(false);
            am.startBluetoothSco();
            am.setBluetoothScoOn(true);
        } else { // earpiece
            am.setMode(AudioManager.MODE_IN_COMMUNICATION);
            am.stopBluetoothSco();
            am.setBluetoothScoOn(false);
            am.setSpeakerphoneOn(false);
        }
    }
}
